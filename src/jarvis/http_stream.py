"""Cancellable HTTPS transport shared by the text providers."""

from __future__ import annotations

import asyncio
import http.client
import json
import socket
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Sequence, Callable

from .interfaces import ChatMessage, ReplyUnavailable

MAX_ERROR_BYTES = 64 * 1024


@dataclass(frozen=True)
class Deadlines:
    """Two bounds: response headers/first event and the complete stream."""

    response_seconds: float = 10.0
    stream_seconds: float = 30.0

    def __post_init__(self) -> None:
        if self.response_seconds <= 0 or self.stream_seconds <= 0:
            raise ValueError("Streaming deadlines must be positive")


class _RequestHandle:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._closer: Callable[[], None] | None = None
        self._closed = False

    def set_closer(self, closer: Callable[[], None]) -> None:
        with self._lock:
            self._closer = closer
            closed = self._closed
        if closed:
            try:
                closer()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            closer = self._closer
        if closer is not None:
            try:
                closer()
            except Exception:
                pass


@contextmanager
def https_chat_stream(host, path, body, headers, timeout, handle):
    """Fixed HTTPS destination, verified TLS, no redirects and no retries."""
    connection = http.client.HTTPSConnection(host, timeout=timeout)
    handle.set_closer(connection.close)
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        try:
            yield response
        finally:
            response.close()
    finally:
        connection.close()


def _status_error(status: int) -> ReplyUnavailable:
    if status == 401:
        code = "authorization"
    elif status == 402:
        code = "balance"
    elif status == 408:
        code = "timeout"
    elif status == 429:
        code = "rate_limit"
    elif status >= 500:
        code = "server"
    else:
        code = "request"
    return ReplyUnavailable(code, status)


class StreamingHttpProvider:
    _status_error = staticmethod(_status_error)

    def __init__(self, *, deadlines, transport, on_usage, clock=time.monotonic):
        self._deadlines = deadlines or Deadlines()
        self._transport = transport
        self._on_usage = on_usage
        self._clock = clock

    def _work(self, body: bytes, headers: dict[str, str], queue: asyncio.Queue,
              loop: asyncio.AbstractEventLoop, stop: threading.Event,
              handle: _RequestHandle, request_id: int) -> None:
        def post(item) -> None:
            if stop.is_set():
                return
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:
                pass

        def emit_text(text: str) -> None:
            post(("text", request_id, text))

        def emit_usage(usage: dict[str, int]) -> None:
            post(("usage", request_id, usage))

        try:
            headers = {"Authorization": f"Bearer {self._authorization()}"} | headers
            if stop.is_set():
                return
            with self._transport(self.host, self.path, body, headers,
                                 self._deadlines.response_seconds, handle) as response:
                status = getattr(response, "status", None)
                if not isinstance(status, int):
                    raise ReplyUnavailable("protocol")
                if not 200 <= status < 300:
                    try:
                        response.read(MAX_ERROR_BYTES)
                    except Exception:
                        pass
                    raise self._status_error(status)
                headers_object = getattr(response, "headers", None)
                media_type = (
                    headers_object.get_content_type()
                    if hasattr(headers_object, "get_content_type") else None
                )
                if media_type == "application/json":
                    raise ReplyUnavailable("protocol")
                post(("open", request_id, None))
                self._parse_sse(response, emit_text, emit_usage, stop)
        except ReplyUnavailable as exc:
            post(("error", request_id, exc))
        except (socket.timeout, TimeoutError):
            post(("error", request_id, ReplyUnavailable("timeout")))
        except (OSError, http.client.HTTPException):
            post(("error", request_id, ReplyUnavailable("offline")))
        except Exception:
            post(("error", request_id, ReplyUnavailable("protocol")))
        finally:
            post(("end", request_id, None))

    async def _next_item(self, queue: asyncio.Queue, deadline: float,
                         cancel: asyncio.Event):
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise ReplyUnavailable("timeout")
        getter = asyncio.create_task(queue.get())
        waiter = asyncio.create_task(cancel.wait())
        try:
            done, _ = await asyncio.wait(
                {getter, waiter}, timeout=remaining,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                raise ReplyUnavailable("timeout")
            if waiter in done and waiter.result():
                return None, True
            if getter in done:
                return getter.result(), False
            return None, True
        finally:
            for task in (getter, waiter):
                if not task.done():
                    task.cancel()
            await asyncio.gather(getter, waiter, return_exceptions=True)

    async def stream(self, messages: Sequence[ChatMessage],
                     cancel: asyncio.Event):
        payload = self._build_payload(messages)
        if cancel.is_set():
            return
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        handle = _RequestHandle()
        request_id = id(payload)
        started = self._clock()
        response_deadline = started + self._deadlines.response_seconds
        stream_deadline = started + self._deadlines.stream_seconds
        thread = threading.Thread(
            target=self._work,
            args=(body, headers, queue, loop, stop, handle, request_id),
            daemon=True,
        )
        thread.start()
        opened = False
        try:
            while True:
                deadline = response_deadline if not opened else stream_deadline
                item, cancelled = await self._next_item(queue, deadline, cancel)
                if cancelled:
                    return
                kind, item_id, value = item
                if item_id != request_id:
                    continue
                if kind == "open":
                    opened = True
                    continue
                if kind == "text":
                    yield value
                    continue
                if kind == "usage":
                    if self._on_usage is not None:
                        self._on_usage(value)
                    continue
                if kind == "error":
                    raise value
                if kind == "end":
                    if not opened:
                        raise ReplyUnavailable("protocol")
                    return
                raise ReplyUnavailable("protocol")
        finally:
            stop.set()
            handle.close()
            await asyncio.to_thread(thread.join, 0.5)

    async def close(self) -> None:
        return None
