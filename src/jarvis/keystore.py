"""Hidden input and Windows DPAPI storage for the separate DeepSeek API key."""

from __future__ import annotations

import ctypes
import getpass
import os
from pathlib import Path
from typing import Callable, Mapping

DEFAULT_KEY_PATH = Path(".jarvis-local") / "deepseek.key"
ENV_NAME = "DEEPSEEK_API_KEY"
CRYPTPROTECT_UI_FORBIDDEN = 1


class CredentialError(RuntimeError):
    """A safe, secret-free description of a missing or unreadable key."""


def _dpapi(data: bytes, *, encrypt: bool) -> bytes:
    if os.name != "nt":
        raise CredentialError("Хранилище ключа DeepSeek использует Windows DPAPI.")
    import ctypes.wintypes as windows

    class Blob(ctypes.Structure):
        _fields_ = [("size", windows.DWORD), ("data", ctypes.c_void_p)]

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
    if not operation(ctypes.byref(source), None, None, None, None,
                     CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result)):
        raise CredentialError("Windows не смог защитить или прочитать ключ DeepSeek.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def validate_key(value: str) -> str:
    if not isinstance(value, str):
        raise CredentialError("Ключ DeepSeek пуст или содержит пробелы.")
    key = value.strip()
    if not key or any(character.isspace() for character in key):
        raise CredentialError("Ключ DeepSeek пуст или содержит пробелы.")
    return key


def save_key(key: str, path: Path | None = None) -> Path:
    target = Path(path) if path is not None else DEFAULT_KEY_PATH
    encrypted = _dpapi(validate_key(key).encode("utf-8"), encrypt=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        staging.write_bytes(encrypted)
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)
    return target


def load_key(path: Path | None = None,
             environ: Mapping[str, str] | None = None) -> str:
    target = Path(path) if path is not None else DEFAULT_KEY_PATH
    try:
        encrypted = target.read_bytes()
    except FileNotFoundError:
        fallback = (environ if environ is not None else os.environ).get(ENV_NAME, "")
        if fallback.strip():
            return validate_key(fallback)
        raise CredentialError(
            "Ключ DeepSeek не найден. Задай его командой "
            "python -m jarvis.cli --set-deepseek-key."
        ) from None
    except OSError:
        raise CredentialError("Не удалось прочитать файл ключа DeepSeek.") from None
    if not encrypted:
        raise CredentialError("Файл ключа DeepSeek пуст. Задай ключ снова.")
    try:
        key = _dpapi(encrypted, encrypt=False).decode("utf-8")
    except (CredentialError, UnicodeDecodeError):
        raise CredentialError(
            "Не удалось расшифровать ключ DeepSeek. Задай его снова командой "
            "--set-deepseek-key."
        ) from None
    try:
        return validate_key(key)
    except CredentialError:
        raise CredentialError(
            "Сохранённый ключ DeepSeek повреждён. Задай его снова командой "
            "--set-deepseek-key."
        ) from None


def read_hidden_key(reader: Callable[[str], str] | None = None) -> str:
    """Read one key through hidden terminal input; the caller never echoes it."""
    if reader is None:
        reader = getpass.getpass
    return validate_key(reader("Ключ DeepSeek API (ввод скрыт): "))


def store_key_interactive(path: Path | None = None,
                          reader: Callable[[str], str] | None = None) -> Path:
    target = Path(path) if path is not None else DEFAULT_KEY_PATH
    return save_key(read_hidden_key(reader), target)
