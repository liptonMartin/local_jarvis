"""Observe native startup exceptions in one verified Yandex Music process."""

import argparse
import ctypes
from ctypes import wintypes as win
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from jarvis.music import windows_process_environment
from jarvis.music_executor import _windows_powershell

DEBUG_ONLY_THIS_PROCESS = 2
DBG_CONTINUE = 0x00010002
DBG_EXCEPTION_NOT_HANDLED = 0x80010001
EXCEPTION_BREAKPOINT = 0x80000003


class ExceptionRecord(ctypes.Structure):
    _fields_ = [
        ("code", win.DWORD), ("flags", win.DWORD), ("nested", ctypes.c_void_p),
        ("address", ctypes.c_void_p), ("parameter_count", win.DWORD),
        ("parameters", ctypes.c_size_t * 15),
    ]


class ExceptionEvent(ctypes.Structure):
    _fields_ = [("record", ExceptionRecord), ("first_chance", win.DWORD)]


class DebugInfo(ctypes.Union):
    _fields_ = [
        ("exception", ExceptionEvent), ("file", win.HANDLE), ("exit_code", win.DWORD),
    ]


class DebugEvent(ctypes.Structure):
    _fields_ = [("kind", win.DWORD), ("pid", win.DWORD), ("tid", win.DWORD), ("info", DebugInfo)]


class MemoryRegion(ctypes.Structure):
    _fields_ = [
        ("base", ctypes.c_void_p), ("allocation_base", ctypes.c_void_p),
        ("allocation_protect", win.DWORD), ("partition_id", win.WORD),
        ("size", ctypes.c_size_t), ("state", win.DWORD),
        ("protect", win.DWORD), ("kind", win.DWORD),
    ]


def exception_eax(kernel, tid: int) -> int | None:
    # Windows x64 CONTEXT is 16-byte aligned. Only ContextFlags and Rax are used.
    context_flags_offset = 48
    rax_offset = 120
    raw = ctypes.create_string_buffer(1232 + 15)
    address = (ctypes.addressof(raw) + 15) & ~15
    win.DWORD.from_address(address + context_flags_offset).value = 0x00100002  # CONTEXT_INTEGER
    thread = kernel.OpenThread(0x0008, False, tid)  # THREAD_GET_CONTEXT
    if not thread:
        return None
    try:
        if kernel.GetThreadContext(thread, address):
            return win.DWORD.from_address(address + rax_offset).value
    finally:
        kernel.CloseHandle(thread)
    return None


def observe(command: list[str], cwd: Path) -> dict:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    mapped_name = ctypes.WinDLL("psapi", use_last_error=True).GetMappedFileNameW
    mapped_name.argtypes = [win.HANDLE, ctypes.c_void_p, win.LPWSTR, win.DWORD]
    mapped_name.restype = win.DWORD
    kernel.VirtualQueryEx.argtypes = [
        win.HANDLE, ctypes.c_void_p, ctypes.POINTER(MemoryRegion), ctypes.c_size_t,
    ]
    kernel.VirtualQueryEx.restype = ctypes.c_size_t
    kernel.OpenThread.argtypes = [win.DWORD, win.BOOL, win.DWORD]
    kernel.OpenThread.restype = win.HANDLE
    kernel.GetThreadContext.argtypes = [win.HANDLE, ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [win.HANDLE]
    kernel.WaitForDebugEvent.argtypes = [ctypes.POINTER(DebugEvent), win.DWORD]
    kernel.ContinueDebugEvent.argtypes = [win.DWORD, win.DWORD, win.DWORD]
    kernel.DebugActiveProcessStop.argtypes = [win.DWORD]
    kernel.DebugSetProcessKillOnExit.argtypes = [win.BOOL]

    # Match the subprocess environment while keeping target output out of the report.
    process = subprocess.Popen(
        command, cwd=cwd, env=windows_process_environment(),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=DEBUG_ONLY_THIS_PROCESS,
    )
    result = {"status": "observation_timeout", "exceptions": []}
    event = DebugEvent()
    initial_breakpoint = True
    exited = False
    deadline = time.monotonic() + 8
    try:
        while time.monotonic() < deadline:
            if not kernel.WaitForDebugEvent(ctypes.byref(event), 100):
                error = ctypes.get_last_error()
                if error != 121:  # ERROR_SEM_TIMEOUT
                    raise ctypes.WinError(error)
                continue
            disposition = DBG_CONTINUE
            try:
                if event.kind in (3, 6) and event.info.file:
                    kernel.CloseHandle(event.info.file)
                if event.kind == 3 and not kernel.DebugSetProcessKillOnExit(False):
                    raise ctypes.WinError(ctypes.get_last_error())
                if event.kind == 1:
                    exception = event.info.exception
                    code = exception.record.code
                    if initial_breakpoint and exception.first_chance and code == EXCEPTION_BREAKPOINT:
                        initial_breakpoint = False
                    else:
                        disposition = DBG_EXCEPTION_NOT_HANDLED
                        if not exception.first_chance and len(result["exceptions"]) < 8:
                            name = ctypes.create_unicode_buffer(1024)
                            handle = int(process._handle)
                            address = exception.record.address
                            mapped_name(handle, address, name, len(name))
                            region = MemoryRegion()
                            # Query the mapping, without reading process memory.
                            found = kernel.VirtualQueryEx(handle, address, ctypes.byref(region), ctypes.sizeof(region))
                            rva = None
                            if found and address and region.allocation_base:
                                rva = f"0x{address - region.allocation_base:X}"
                            fault = {"code": f"0x{code:08X}", "module": Path(name.value).name or None, "rva": rva}
                            if code == EXCEPTION_BREAKPOINT and rva == "0x2A1DC28" and fault["module"] == Path(command[0]).name:
                                # This build branches to INT3 on a nonzero sandbox result in EAX.
                                fault["sandbox_result"] = exception_eax(kernel, event.tid)
                            result["exceptions"].append(fault)
                if event.kind == 5:
                    result.update(status="process_exited", exit_code=f"0x{event.info.exit_code:08X}")
            finally:
                if not kernel.ContinueDebugEvent(event.pid, event.tid, disposition):
                    raise ctypes.WinError(ctypes.get_last_error())
            if event.kind == 5:
                exited = True
                process.wait(timeout=2)
                break
    finally:
        if not exited and not kernel.DebugActiveProcessStop(process.pid) and process.poll() is None:
            raise ctypes.WinError(ctypes.get_last_error())
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup-root", required=True, type=Path)
    parser.add_argument("--inspect-only", action="store_true")
    args = parser.parse_args()
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        parser.error("This probe requires 64-bit Python on Windows.")
    adapter = Path(__file__).resolve().parents[1] / "src/jarvis/defaults/yandex_music.ps1"
    scratch = args.setup_root.resolve(strict=True) / ".jarvis-local/music/receipts/_adapter_tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    inspection = subprocess.run(
        [str(_windows_powershell()), "-NoProfile", "-NonInteractive", "-File", str(adapter), "-Inspect"],
        capture_output=True, check=True, timeout=10,
        env=windows_process_environment() | {"JARVIS_ADAPTER_SCRATCH": str(scratch)},
    )
    state = json.loads(inspection.stdout)
    cold_ready = (
        state["status"] == "verified"
        and state["client_process_count"] == 0
        and state["exact_session_count"] == 0
    )
    if args.inspect_only or not cold_ready:
        print(json.dumps({
            "status": "cold_preflight_ready" if cold_ready else "cold_preflight_failed",
            "handler_verified": state["handler_verified"],
            "client_process_count": state["client_process_count"],
            "exact_session_count": state["exact_session_count"],
        }))
        return 0 if cold_ready else 1
    executable = Path(os.environ["LOCALAPPDATA"]) / "Programs/YandexMusic/Яндекс Музыка.exe"
    result = observe([
        str(executable), "--enable-features=UiaProvider", "--force-renderer-accessibility=complete",
    ], executable.parent)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
