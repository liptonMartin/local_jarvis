"""Typed client and shared wire format for the local music executor."""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from uuid import uuid4


class MusicAction(StrEnum):
    DEFAULT = "default"
    WAVE = "wave"
    RESUME = "resume"
    LIKED = "liked"
    NEXT = "next"


class MusicStatus(StrEnum):
    PLAYING = "playing"
    ALREADY_PLAYING = "already_playing"
    UNAVAILABLE = "unavailable"
    UNCONFIRMED = "unconfirmed"


# Pass operating-system paths to children without inheriting provider credentials.
WINDOWS_PROCESS_ENV = frozenset({
    "ALLUSERSPROFILE", "APPDATA", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
    "COMMONPROGRAMW6432", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "OS",
    "PATH", "PATHEXT", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "PROGRAMW6432", "PUBLIC", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP",
    "USERDOMAIN", "USERNAME", "USERPROFILE", "WINDIR",
})

BROKER_DIAGNOSTICS = frozenset({
    "request_ineligible", "receipt_unavailable", "duplicate_request",
    "adapter_precondition", "adapter_spawn", "adapter_protocol", "player_unavailable",
})
MAX_LINE_BYTES = 256
REQUEST_TIMEOUT_MS = 20_000
MAX_HORIZON_MS = 30_000
_CLEANUP_SECONDS = 2
_PENDING: set[asyncio.Task[MusicStatus]] = set()


def windows_process_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key.upper() in WINDOWS_PROCESS_ENV}


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def encode_message(fields: dict) -> bytes:
    return (json.dumps(fields, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def decode_message(payload: bytes, fields: set[str], *, optional: tuple[str, ...] = ()) -> dict:
    if (
        len(payload) > MAX_LINE_BYTES
        or not payload.endswith(b"\n")
        or b"\n" in payload[:-1]
    ):
        raise ValueError("Expected one bounded JSON line")

    def unique_object(pairs: list[tuple[str, object]]) -> dict:
        message = dict(pairs)
        if len(message) != len(pairs):
            raise ValueError("Duplicate JSON field")
        return message

    message = json.loads(payload.decode("ascii"), object_pairs_hook=unique_object)
    if type(message) is not dict or not fields <= message.keys() <= fields.union(optional):
        raise ValueError("Unexpected message fields")
    return message


def decode_request(payload: bytes) -> tuple[str, MusicAction, int]:
    message = decode_message(payload, {"request_id", "action", "deadline_ms"})
    request_id = message["request_id"]
    deadline = message["deadline_ms"]
    if type(request_id) is not str or not re.fullmatch("[0-9a-f]{32}", request_id):
        raise ValueError("Invalid request ID")
    if type(deadline) is not int:
        raise ValueError("Invalid deadline")
    return request_id, MusicAction(message["action"]), deadline


def decode_status(payload: bytes, request_id: str,
                  *, report: Callable[[str], None] | None = None) -> MusicStatus:
    message = decode_message(payload, {"request_id", "status"},
                             optional=("reason",) if report is not None else ())
    if message["request_id"] != request_id:
        raise ValueError("Unexpected response ID")
    status = MusicStatus(message["status"])
    if "reason" in message:
        reason = message["reason"]
        if type(reason) is not str or reason not in BROKER_DIAGNOSTICS:
            raise ValueError("Unknown broker diagnostic")
        report(reason)
    return status


async def _exchange(
    process: asyncio.subprocess.Process, request: bytes, request_id: str, timeout: float,
    report: Callable[[str], None],
) -> MusicStatus:
    assert process.stdin is not None and process.stdout is not None
    try:
        async with asyncio.timeout(timeout):
            process.stdin.write(request)
            await process.stdin.drain()
            response = await process.stdout.readuntil(b"\n")
            if await process.stdout.read(1) or await process.wait() != 0:
                report("broker_protocol")
                return MusicStatus.UNCONFIRMED
            return decode_status(response, request_id, report=report)
    except (TimeoutError, OSError, EOFError, asyncio.LimitOverrunError, ValueError, TypeError):
        report("broker_protocol")
        return MusicStatus.UNCONFIRMED
    finally:
        process.stdin.close()
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            # The read buffer can be paused after a malformed oversized reply.
            await process.stdout.read()
            await process.wait()


async def execute_music(action: MusicAction, *, receipt_dir: Path | None = None,
                        report: Callable[[str], None] = lambda _: None) -> MusicStatus:
    """Submit one request. Cancellation never submits a second request."""
    if sys.platform != "win32" or not isinstance(action, MusicAction):
        return MusicStatus.UNAVAILABLE

    request_id = uuid4().hex
    deadline = now_ms() + REQUEST_TIMEOUT_MS
    request = encode_message({"request_id": request_id, "action": action, "deadline_ms": deadline})
    broker_args = ("--diagnostics",)
    if receipt_dir is not None:
        broker_args += ("--receipt-dir", str(receipt_dir.resolve()))
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "jarvis.music_executor",
            *broker_args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=windows_process_environment() | {"PYTHONPATH": str(Path(__file__).resolve().parents[1])},
            limit=MAX_LINE_BYTES,
        )
    except OSError:
        report("broker_spawn")
        return MusicStatus.UNAVAILABLE

    timeout = max(0, deadline - now_ms()) / 1000 + _CLEANUP_SECONDS
    exchange = asyncio.create_task(_exchange(process, request, request_id, timeout, report))
    _PENDING.add(exchange)
    exchange.add_done_callback(_PENDING.discard)
    try:
        return await asyncio.shield(exchange)
    except asyncio.CancelledError:
        assert process.stdin is not None
        try:
            process.stdin.write(b"!")
            await asyncio.wait_for(asyncio.shield(exchange), timeout=1)
        except (OSError, TimeoutError):
            pass
        raise
