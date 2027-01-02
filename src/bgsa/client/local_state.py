import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Protocol

from bgsa.client.credentials import _protect, _unprotect, _write_bytes_atomically


class LocalStateStore(Protocol):
    def load_subject(self, subject_id: str) -> dict[str, Any]: ...

    def save_subject(self, subject_id: str, state: dict[str, Any]) -> None: ...

    def clear_subject(self, subject_id: str) -> None: ...

    def active_subject_id(self) -> str | None: ...

    def set_active_subject_id(self, subject_id: str | None) -> None: ...


class InMemoryLocalStateStore:
    def __init__(self):
        self.subject_states: dict[str, dict[str, Any]] = {}
        self._active_subject_id: str | None = None

    def load_subject(self, subject_id: str) -> dict[str, Any]:
        return json.loads(json.dumps(self.subject_states.get(subject_id, {})))

    def save_subject(self, subject_id: str, state: dict[str, Any]) -> None:
        self.subject_states[subject_id] = json.loads(json.dumps(state))

    def clear_subject(self, subject_id: str) -> None:
        self.subject_states.pop(subject_id, None)

    def active_subject_id(self) -> str | None:
        return self._active_subject_id

    def set_active_subject_id(self, subject_id: str | None) -> None:
        self._active_subject_id = subject_id


class LocalStateStoreWithMemoryFallback:
    """Keep the workbench usable when Windows denies local-state file access."""

    def __init__(
        self,
        persistent_store: LocalStateStore,
        memory_store: InMemoryLocalStateStore | None = None,
    ):
        self.persistent_store = persistent_store
        self.memory_store = memory_store or InMemoryLocalStateStore()
        self.using_memory_fallback = False
        self.permission_error: PermissionError | None = None
        self.permission_notice: Callable[[PermissionError], None] | None = None
        self._active_subject_id: str | None = None

    def load_subject(self, subject_id: str) -> dict[str, Any]:
        """Read existing encrypted drafts until this session has its own copy."""
        if subject_id in self.memory_store.subject_states:
            return self.memory_store.load_subject(subject_id)
        try:
            state = self.persistent_store.load_subject(subject_id)
        except PermissionError as error:
            self._switch_to_memory(error)
            state = {}
        if self.using_memory_fallback:
            self.memory_store.save_subject(subject_id, state)
        return state

    def save_subject(self, subject_id: str, state: dict[str, Any]) -> None:
        """Keep edits in memory after the first access denial."""
        if not self.using_memory_fallback:
            try:
                self.persistent_store.save_subject(subject_id, state)
                return
            except PermissionError as error:
                self._switch_to_memory(error)
        self.memory_store.save_subject(subject_id, state)

    def clear_subject(self, subject_id: str) -> None:
        """Prevent rereading undeleted drafts and report failed persistent deletion."""
        if not self.using_memory_fallback:
            try:
                self.persistent_store.clear_subject(subject_id)
                return
            except PermissionError as error:
                self._switch_to_memory(error)
        self.memory_store.save_subject(subject_id, {})
        if self.permission_error is not None:
            raise self.permission_error

    def active_subject_id(self) -> str | None:
        """Read the last active subject unless the session has switched to memory."""
        if self.using_memory_fallback:
            return self.memory_store.active_subject_id()
        try:
            self._active_subject_id = self.persistent_store.active_subject_id()
        except PermissionError as error:
            self._switch_to_memory(error)
        return self._active_subject_id

    def set_active_subject_id(self, subject_id: str | None) -> None:
        """Keep the selected subject available even if the marker cannot be written."""
        self._active_subject_id = subject_id
        if self.using_memory_fallback:
            self.memory_store.set_active_subject_id(subject_id)
            return
        try:
            self.persistent_store.set_active_subject_id(subject_id)
        except PermissionError as error:
            self._switch_to_memory(error)

    def _switch_to_memory(self, error: PermissionError) -> None:
        """Record the storage failure and notify the application on the first fallback."""
        if self.using_memory_fallback:
            return
        self.using_memory_fallback = True
        self.permission_error = error
        if self._active_subject_id is not None:
            self.memory_store.set_active_subject_id(self._active_subject_id)
        if self.permission_notice is not None:
            self.permission_notice(error)


class DpapiLocalStateStore:
    def __init__(self, directory: Path | None = None):
        if os.name != "nt":
            raise OSError("Windows DPAPI is available only on Windows")
        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        self.directory = directory or local_app_data / "BGSA" / "local-state"

    def load_subject(self, subject_id: str) -> dict[str, Any]:
        path = self._subject_path(subject_id)
        if not path.exists():
            return {}
        value = json.loads(_unprotect(path.read_bytes()).decode("utf-8"))
        return value if isinstance(value, dict) else {}

    def save_subject(self, subject_id: str, state: dict[str, Any]) -> None:
        self._write_encrypted(self._subject_path(subject_id), state)

    def clear_subject(self, subject_id: str) -> None:
        self._subject_path(subject_id).unlink(missing_ok=True)

    def active_subject_id(self) -> str | None:
        path = self.directory / "active-subject.dpapi"
        if not path.exists():
            return None
        value = json.loads(_unprotect(path.read_bytes()).decode("utf-8"))
        subject_id = value.get("subject_id") if isinstance(value, dict) else None
        return subject_id if isinstance(subject_id, str) else None

    def set_active_subject_id(self, subject_id: str | None) -> None:
        path = self.directory / "active-subject.dpapi"
        if subject_id is None:
            path.unlink(missing_ok=True)
            return
        self._write_encrypted(path, {"subject_id": subject_id})

    def _subject_path(self, subject_id: str) -> Path:
        key = hashlib.sha256(subject_id.encode("utf-8")).hexdigest()
        return self.directory / f"{key}.dpapi"

    def _write_encrypted(self, path: Path, value: dict[str, Any]) -> None:
        encrypted = _protect(json.dumps(value, ensure_ascii=False).encode("utf-8"))
        _write_bytes_atomically(path, encrypted)
