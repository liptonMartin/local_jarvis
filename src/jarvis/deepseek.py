"""Direct DeepSeek Chat Completions streaming over HTTPS/SSE."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Sequence

from .http_stream import Deadlines, StreamingHttpProvider, https_chat_stream
from .interfaces import ChatMessage, ReplyUnavailable

API_HOST = "api.deepseek.com"
API_PATH = "/chat/completions"
SUPPORTED_MODELS = frozenset({"deepseek-flash", "deepseek-v4-pro"})
THINKING_MODES = frozenset({"disabled", "enabled"})
MAX_LINE_BYTES = 256 * 1024
MAX_STREAM_BYTES = 1024 * 1024


def _sanitize_usage(usage: dict[str, Any]) -> dict[str, int]:
    fields = (
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens",
    )
    return {
        key: usage[key]
        for key in fields
        if isinstance(usage.get(key), int) and not isinstance(usage.get(key), bool)
    }


def _parse_event(data: bytes, emit_text, emit_usage, text_seen: bool) -> bool:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ReplyUnavailable("protocol") from None
    if not isinstance(payload, dict):
        raise ReplyUnavailable("protocol")
    if "error" in payload:
        raise ReplyUnavailable("server")
    choices = payload.get("choices")
    if choices is not None:
        if not isinstance(choices, list):
            raise ReplyUnavailable("protocol")
        for choice in choices:
            if not isinstance(choice, dict):
                raise ReplyUnavailable("protocol")
            delta = choice.get("delta")
            if delta is not None:
                if not isinstance(delta, dict):
                    raise ReplyUnavailable("protocol")
                if delta.get("tool_calls"):
                    # No tools are sent in the MVP; never execute or forward them.
                    raise ReplyUnavailable("protocol")
                content = delta.get("content")
                if content is not None:
                    if not isinstance(content, str):
                        raise ReplyUnavailable("protocol")
                    if content:
                        emit_text(content)
                        text_seen = True
                # delta.reasoning_content is intentionally ignored for TTS.
            finish = choice.get("finish_reason")
            if finish is not None:
                if finish == "stop":
                    continue
                if finish in {"length", "content_filter",
                              "insufficient_system_resource", "aborted"}:
                    raise ReplyUnavailable("server")
                raise ReplyUnavailable("protocol")
    usage = payload.get("usage")
    if isinstance(usage, dict):
        sanitized = _sanitize_usage(usage)
        if sanitized:
            emit_usage(sanitized)
    return text_seen


def _parse_sse(response, emit_text, emit_usage, stop: threading.Event) -> None:
    data_lines: list[bytes] = []
    total = 0
    done = False
    text_seen = False
    while not stop.is_set():
        raw = response.readline(MAX_LINE_BYTES + 1)
        if not raw:
            break
        total += len(raw)
        if len(raw) > MAX_LINE_BYTES or total > MAX_STREAM_BYTES:
            raise ReplyUnavailable("protocol")
        line = raw.rstrip(b"\r\n")
        if not line:
            if data_lines:
                data = b"\n".join(data_lines)
                data_lines.clear()
                if data == b"[DONE]":
                    done = True
                    break
                text_seen = _parse_event(data, emit_text, emit_usage, text_seen)
            continue
        if line.startswith(b":"):
            continue
        if line.startswith(b"data:"):
            data_lines.append(line[5:].lstrip(b" "))
            continue
        if line.startswith((b"event:", b"id:", b"retry:")):
            continue
        raise ReplyUnavailable("protocol")
    if stop.is_set():
        return
    if data_lines:
        data = b"\n".join(data_lines)
        if data == b"[DONE]":
            done = True
        else:
            text_seen = _parse_event(data, emit_text, emit_usage, text_seen)
    if not done:
        raise ReplyUnavailable("offline")
    if not text_seen:
        raise ReplyUnavailable("protocol")


class DeepSeekProvider(StreamingHttpProvider):
    """Stateless Chat Completions client with a single request per stream."""

    host = API_HOST
    path = API_PATH
    _parse_sse = staticmethod(_parse_sse)

    def __init__(
        self,
        api_key: str,
        model: str = "deepseek-flash",
        *,
        thinking: str = "disabled",
        deadlines: Deadlines | None = None,
        transport: Callable[..., Any] | None = None,
        on_usage: Callable[[dict[str, int]], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        key = api_key.strip() if isinstance(api_key, str) else ""
        if not key or any(character.isspace() for character in key):
            raise ReplyUnavailable("credentials")
        if model not in SUPPORTED_MODELS:
            raise ValueError("Unsupported DeepSeek model")
        if thinking not in THINKING_MODES:
            raise ValueError("Unsupported DeepSeek thinking mode")
        self._api_key = key
        self._model = model
        self._thinking = thinking
        super().__init__(deadlines=deadlines, transport=transport or https_chat_stream,
                         on_usage=on_usage, clock=clock)

    def _authorization(self) -> str:
        return self._api_key

    def _build_payload(self, messages: Sequence[ChatMessage]) -> dict[str, Any]:
        if isinstance(messages, (str, bytes)):
            raise ReplyUnavailable("request")
        try:
            items = list(messages)
        except TypeError:
            raise ReplyUnavailable("request") from None
        if not items:
            raise ReplyUnavailable("request")
        serialized: list[dict[str, str]] = []
        for index, message in enumerate(items):
            if not isinstance(message, ChatMessage):
                raise ReplyUnavailable("request")
            if message.role not in {"system", "user", "assistant"}:
                raise ReplyUnavailable("request")
            if message.role == "system" and index != 0:
                raise ReplyUnavailable("request")
            if not isinstance(message.content, str) or not message.content.strip():
                raise ReplyUnavailable("request")
            serialized.append({"role": message.role, "content": message.content})
        if serialized[0]["role"] != "system":
            raise ReplyUnavailable("request")
        if not any(message["role"] == "user" for message in serialized):
            raise ReplyUnavailable("request")
        return {
            "model": self._model,
            "messages": serialized,
            "stream": True,
            "thinking": {"type": self._thinking},
        }
