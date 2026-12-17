"""Single-request, standard-user broker for the local Windows music adapter."""

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path
from threading import Event, Thread
from typing import BinaryIO

from .music import (
    MAX_HORIZON_MS,
    MAX_LINE_BYTES,
    MusicStatus,
    decode_request,
    decode_status,
    encode_message,
    now_ms,
    windows_process_environment,
)

def _windows_powershell() -> Path:
    directory = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory))
    if not 0 < length < len(directory):
        raise OSError("Could not resolve the Windows system directory")
    return Path(directory.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def _receipt_directory() -> Path:
    base = Path(os.environ["LOCALAPPDATA"])
    if not base.is_absolute():
        raise ValueError("Invalid Local AppData directory")
    return base / "LocalJarvis" / "music" / "receipts"


def _invoke_adapter(
    payload: bytes, request_id: str, deadline_ms: int, cancelled: Event
) -> MusicStatus:
    try:
        powershell = _windows_powershell()
        script = Path(__file__).resolve().parent / "defaults" / "yandex_music.ps1"
        if not script.is_file() or cancelled.is_set() or now_ms() >= deadline_ms:
            return MusicStatus.UNAVAILABLE
        adapter = subprocess.Popen(
            [
                str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
                "-File", str(script),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=windows_process_environment(),
        )
    except OSError:
        return MusicStatus.UNAVAILABLE

    pending_input: bytes | None = payload
    limit = time.monotonic() + max(0, deadline_ms - now_ms()) / 1000
    try:
        while not cancelled.is_set():
            remaining = min(limit - time.monotonic(), (deadline_ms - now_ms()) / 1000)
            if remaining <= 0:
                break
            try:
                response, _ = adapter.communicate(pending_input, timeout=min(0.05, remaining))
            except subprocess.TimeoutExpired:
                pending_input = None
                continue
            if adapter.returncode != 0 or cancelled.is_set() or now_ms() >= deadline_ms:
                break
            return decode_status(response, request_id)
    except (OSError, ValueError, TypeError):
        pass
    finally:
        if adapter.poll() is None:
            try:
                adapter.kill()
            except ProcessLookupError:
                pass
            adapter.communicate()
    return MusicStatus.UNCONFIRMED


def handle_request(
    payload: bytes, request_id: str, deadline_ms: int, cancelled: Event
) -> MusicStatus:
    if sys.platform != "win32" or cancelled.is_set():
        return MusicStatus.UNAVAILABLE
    if not 0 < deadline_ms - now_ms() <= MAX_HORIZON_MS:
        return MusicStatus.UNAVAILABLE
    try:
        directory = _receipt_directory()
        directory.mkdir(parents=True, exist_ok=True)
        # Retain the empty receipt even after a crash or uncertain dispatch.
        (directory / request_id).touch(exist_ok=False)
    except FileExistsError:
        return MusicStatus.UNCONFIRMED
    except (KeyError, OSError, ValueError):
        return MusicStatus.UNAVAILABLE
    return _invoke_adapter(payload, request_id, deadline_ms, cancelled)


def _watch_input(stdin: BinaryIO, cancelled: Event) -> None:
    # EOF permits one-shot use. Additional bytes revoke the pending request.
    try:
        if stdin.read(1):
            cancelled.set()
    except OSError:
        cancelled.set()


def main() -> int:
    if len(sys.argv) != 1:
        return 2
    # Use the raw stream so the watcher does not hold a buffered I/O lock on exit.
    stdin = sys.stdin.buffer.raw
    payload = stdin.readline(MAX_LINE_BYTES + 1)
    try:
        request_id, _, deadline = decode_request(payload)
    except (ValueError, TypeError):
        return 2
    cancelled = Event()
    Thread(target=_watch_input, args=(stdin, cancelled), daemon=True).start()
    status = handle_request(payload, request_id, deadline, cancelled)
    sys.stdout.buffer.write(encode_message({"request_id": request_id, "status": status}))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
