import ctypes
import os
from ctypes import wintypes
from pathlib import Path
from typing import Protocol


class SubjectCredentialStore(Protocol):
    def load(self) -> str | None: ...

    def save(self, token: str) -> None: ...

    def clear(self) -> None: ...


class DpapiCredentialStore:
    def __init__(self, path: Path | None = None):
        if os.name != "nt":
            raise OSError("Windows DPAPI is available only on Windows")

        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        self.path = path or local_app_data / "BGSA" / "subject.dpapi"

    def load(self) -> str | None:
        if not self.path.exists():
            return None
        return _unprotect(self.path.read_bytes()).decode("utf-8")

    def save(self, token: str) -> None:
        protected = _protect(token.encode("utf-8"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary_path.write_bytes(protected)
        temporary_path.replace(self.path)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_byte))]


def _make_blob(value: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(value)
    blob = _DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    return blob, buffer


def _protect(value: bytes) -> bytes:
    if os.name != "nt":
        raise OSError("Windows DPAPI is available only on Windows")

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    source, source_buffer = _make_blob(value)
    encrypted = _DataBlob()
    succeeded = crypt32.CryptProtectData(
        ctypes.byref(source),
        "BGSA subject credential",
        None,
        None,
        None,
        0,
        ctypes.byref(encrypted),
    )
    if not succeeded:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(encrypted.data, encrypted.size)
    finally:
        _free_data(encrypted.data)
        del source_buffer


def _unprotect(value: bytes) -> bytes:
    if os.name != "nt":
        raise OSError("Windows DPAPI is available only on Windows")

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    source, source_buffer = _make_blob(value)
    decrypted = _DataBlob()
    succeeded = crypt32.CryptUnprotectData(
        ctypes.byref(source),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(decrypted),
    )
    if not succeeded:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(decrypted.data, decrypted.size)
    finally:
        _free_data(decrypted.data)
        del source_buffer


def _free_data(pointer: ctypes.POINTER(ctypes.c_byte)) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.LocalFree(ctypes.cast(pointer, ctypes.c_void_p))
