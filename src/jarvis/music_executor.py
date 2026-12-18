"""Single-request, standard-user broker for the local Windows music adapter."""

import argparse
import ctypes
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from threading import Event, Thread
from typing import BinaryIO, Callable

from .music import (
    COLD_START_MARKERS,
    MAX_HORIZON_MS,
    MAX_LINE_BYTES,
    MusicStatus,
    decode_request,
    decode_status,
    encode_message,
    now_ms,
    windows_process_environment,
)

COLD_START_DETAIL = re.compile(
    r"cold_exit elapsed_ms=[0-9]{1,5} exit_code=0x[0-9A-F]{8}"
    r"|cold_state elapsed_ms=[0-9]{1,5} processes=[0-9]{1,4} windows=[0-9]{1,4}"
    r" sessions=[0-9]{1,4} document=[01] play_ready=[01]"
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
    payload: bytes, request_id: str, deadline_ms: int, cancelled: Event,
    report: Callable[[str], None], *, scratch: Path, progress: BinaryIO,
) -> MusicStatus:
    try:
        powershell = _windows_powershell()
        script = Path(__file__).resolve().parent / "defaults" / "yandex_music.ps1"
        if not script.is_file() or cancelled.is_set() or now_ms() >= deadline_ms:
            report("adapter_precondition")
            return MusicStatus.UNAVAILABLE
        adapter = subprocess.Popen(
            [
                str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
                "-File", str(script),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=progress,
            env=windows_process_environment() | {"JARVIS_ADAPTER_SCRATCH": str(scratch)},
        )
    except OSError:
        report("adapter_spawn")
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
            status = decode_status(response, request_id)
            if status == MusicStatus.UNAVAILABLE:
                report("player_unavailable")
            return status
    except (OSError, ValueError, TypeError):
        pass
    finally:
        if adapter.poll() is None:
            try:
                adapter.kill()
            except ProcessLookupError:
                pass
            adapter.communicate()
    report("adapter_protocol")
    return MusicStatus.UNCONFIRMED


def handle_request(
    payload: bytes, request_id: str, deadline_ms: int, cancelled: Event,
    *, receipt_dir: Path | None = None, report: Callable[[str], None] = lambda _: None,
) -> MusicStatus:
    if (sys.platform != "win32" or cancelled.is_set()
            or not 0 < deadline_ms - now_ms() <= MAX_HORIZON_MS):
        report("request_ineligible")
        return MusicStatus.UNAVAILABLE
    try:
        directory = _receipt_directory() if receipt_dir is None else receipt_dir
        if not directory.is_absolute():
            raise ValueError("Music receipt directory must be absolute")
        directory.mkdir(parents=True, exist_ok=True)
    except (KeyError, OSError, ValueError):
        report("receipt_unavailable")
        return MusicStatus.UNAVAILABLE
    try:
        # Retain the empty receipt even after a crash or uncertain dispatch.
        (directory / request_id).touch(exist_ok=False)
    except FileExistsError:
        report("duplicate_request")
        return MusicStatus.UNCONFIRMED
    except OSError:
        report("receipt_unavailable")
        return MusicStatus.UNAVAILABLE
    # Windows PowerShell Add-Type needs writable compiler scratch space.
    scratch = directory / "_adapter_tmp"
    try:
        scratch.mkdir(exist_ok=True)
        # Match the launch probe's ordinary stderr handle on Windows.
        with tempfile.TemporaryDirectory(prefix="adapter-", dir=scratch) as temporary:
            with (Path(temporary) / "stderr").open("w+b") as progress:
                status = _invoke_adapter(
                    payload, request_id, deadline_ms, cancelled, report,
                    scratch=scratch, progress=progress,
                )
                progress.seek(0)
                for line in progress.read(4096).decode("ascii", errors="replace").splitlines():
                    if line in COLD_START_MARKERS or COLD_START_DETAIL.fullmatch(line):
                        report(line)
    except OSError:
        report("adapter_precondition")
        return MusicStatus.UNCONFIRMED
    return status


def _watch_input(stdin: BinaryIO, cancelled: Event) -> None:
    # EOF permits one-shot use. Additional bytes revoke the pending request.
    try:
        if stdin.read(1):
            cancelled.set()
    except OSError:
        cancelled.set()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--diagnostics", action="store_true")
    parser.add_argument("--receipt-dir", type=Path)
    args = parser.parse_args()
    # Use the raw stream so the watcher does not hold a buffered I/O lock on exit.
    stdin = sys.stdin.buffer.raw
    payload = stdin.readline(MAX_LINE_BYTES + 1)
    try:
        request_id, _, deadline = decode_request(payload)
    except (ValueError, TypeError):
        return 2
    cancelled = Event()
    Thread(target=_watch_input, args=(stdin, cancelled), daemon=True).start()
    reasons: list[str] = []
    status = handle_request(payload, request_id, deadline, cancelled,
                            receipt_dir=args.receipt_dir, report=reasons.append)
    response = {"request_id": request_id, "status": status}
    if args.diagnostics:
        reason = next((reason for reason in reversed(reasons) if not COLD_START_DETAIL.fullmatch(reason)), None)
        if reason is not None:
            response["reason"] = reason
    sys.stdout.buffer.write(encode_message(response))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
