import ctypes
import os
import time
from contextlib import suppress
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Protocol
from uuid import uuid4


class SubjectCredentialStore(Protocol):
    def load(self) -> str | None: ...

    def save(self, token: str) -> None: ...

    def clear(self) -> None: ...


class CredentialStoreWithMemoryFallback:
    """Keep a new session usable when Windows denies credential-file writes."""

    def __init__(self, persistent_store: SubjectCredentialStore):
        self.persistent_store = persistent_store
        self.token: str | None = None
        self.using_memory_fallback = False
        self.permission_error: PermissionError | None = None
        self.permission_notice: Callable[[PermissionError], None] | None = None

    def load(self) -> str | None:
        """Load the saved token unless this process has switched to memory."""
        if self.using_memory_fallback:
            return self.token
        return self.persistent_store.load()

    def save(self, token: str) -> None:
        """Save a token in memory when Windows denies its persistent file write."""
        if self.using_memory_fallback:
            self.token = token
            return
        try:
            self.persistent_store.save(token)
        except PermissionError as error:
            self.using_memory_fallback = True
            self.permission_error = error
            self.token = token
            if self.permission_notice is not None:
                self.permission_notice(error)

    def clear(self) -> None:
        """Clear the saved token and report when persistent deletion was denied."""
        if self.using_memory_fallback:
            self.token = None
            if self.permission_error is not None:
                raise self.permission_error
            return
        try:
            self.persistent_store.clear()
        except PermissionError as error:
            self.using_memory_fallback = True
            self.permission_error = error
            self.token = None
            if self.permission_notice is not None:
                self.permission_notice(error)
            raise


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
        _write_bytes_atomically(self.path, protected)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


def _write_bytes_atomically(path: Path, value: bytes) -> None:
    """Replace a file through a unique same-directory temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    for attempt in range(5):
        temporary_path = path.with_name(f".{path.name}.{uuid4().hex[:12]}.tmp")
        try:
            descriptor = os.open(temporary_path, flags, 0o600)
            break
        except FileExistsError:
            if attempt == 4:
                raise

    try:
        with os.fdopen(descriptor, "wb") as temporary_file:
            temporary_file.write(value)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        for attempt in range(5):
            try:
                temporary_path.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except OSError:
        with suppress(OSError):
            temporary_path.unlink(missing_ok=True)
        raise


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
