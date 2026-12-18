"""Typed client and shared wire format for the local music executor."""

import asyncio
import json
import os
import re
import sys
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from threading import Event
from uuid import uuid4


class MusicAction(StrEnum):
    DEFAULT = "default"
    WAVE = "wave"
    RESUME = "resume"
    LIKED = "liked"
    NEXT = "next"
    PAUSE = "pause"


class MusicStatus(StrEnum):
    PLAYING = "playing"
    PAUSED = "paused"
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

COLD_START_MARKERS = frozenset({
    "cold_launch_requested", "cold_process_started", "cold_window_stable",
    "cold_renderer_ready", "cold_play_invoked", "cold_process_exited", "cold_state_unavailable",
})

BROKER_DIAGNOSTICS = COLD_START_MARKERS | frozenset({
    "request_ineligible", "receipt_unavailable", "duplicate_request",
    "adapter_precondition", "adapter_spawn", "adapter_protocol", "player_unavailable",
})
MAX_LINE_BYTES = 256
REQUEST_TIMEOUT_MS = 20_000
MAX_HORIZON_MS = 30_000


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


async def execute_music(action: MusicAction, *, receipt_dir: Path | None = None,
                        report: Callable[[str], None] = lambda _: None) -> MusicStatus:
    """Run one bounded request off the voice loop and revoke it on cancellation."""
    if sys.platform != "win32" or not isinstance(action, MusicAction):
        return MusicStatus.UNAVAILABLE

    from .music_executor import handle_request

    request_id = uuid4().hex
    timeout_ms = REQUEST_TIMEOUT_MS
    if action in {MusicAction.DEFAULT, MusicAction.WAVE, MusicAction.LIKED}:
        timeout_ms = MAX_HORIZON_MS
    deadline = now_ms() + timeout_ms
    request = encode_message({"request_id": request_id, "action": action, "deadline_ms": deadline})
    cancelled = Event()
    diagnostics: list[str] = []
    task = asyncio.create_task(asyncio.to_thread(
        handle_request, request, request_id, deadline, cancelled,
        receipt_dir=receipt_dir, report=diagnostics.append,
    ))
    try:
        status = await asyncio.shield(task)
    except asyncio.CancelledError:
        cancelled.set()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=1)
        except TimeoutError:
            pass
        raise
    for reason in diagnostics:
        report(reason)
    return status
