"""Serialize probe commands and keep account state encrypted for the Windows user."""

import ctypes
import ctypes.wintypes as windows
import json
import msvcrt
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from .provider import ProbeError

STATE_DIR = Path(__file__).resolve().parents[1] / ".jarvis-local"
UI_FORBIDDEN = 1


class Blob(ctypes.Structure):
    _fields_ = [("size", windows.DWORD), ("data", ctypes.c_void_p)]


def dpapi(data, *, encrypt):
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    operation.argtypes = [
        ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, windows.DWORD, ctypes.POINTER(Blob),
    ]
    operation.restype = windows.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    result = Blob()
    if not operation(ctypes.byref(source), None, None, None, None, UI_FORBIDDEN, ctypes.byref(result)):
        raise ProbeError("Windows could not protect or read the Local Jarvis sign-in.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


@contextmanager
def profile_store(directory=STATE_DIR):
    directory.mkdir(exist_ok=True)
    with (directory / "command.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ProbeError("Another Local Jarvis probe command is running.") from None
        yield directory / "profile.dpapi"


def load(path):
    try:
        encrypted = path.read_bytes()
    except FileNotFoundError:
        return {}
    try:
        result = json.loads(dpapi(encrypted, encrypt=False))
        if isinstance(result, dict):
            return result
    except ValueError:
        pass
    raise ProbeError("Local Jarvis sign-in data is unreadable.")


def save(path, profile):
    encrypted = dpapi(json.dumps(profile).encode(), encrypt=True)
    staging = NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(staging.name)
    try:
        with staging:
            staging.write(encrypted)
            staging.flush()
            os.fsync(staging.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
