import hashlib
import json
import os
from pathlib import Path
from typing import Any, Protocol

from bgsa.client.credentials import _protect, _unprotect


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
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        temporary_path.write_bytes(encrypted)
        temporary_path.replace(path)\n