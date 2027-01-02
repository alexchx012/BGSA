import errno
import importlib
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from bgsa.client.local_state import (
    DpapiLocalStateStore,
    InMemoryLocalStateStore,
    LocalStateStoreWithMemoryFallback,
)


def test_readable_drafts_survive_denied_active_subject_write():
    class ReadOnlyStore(InMemoryLocalStateStore):
        def set_active_subject_id(self, subject_id):
            raise PermissionError("read only")

    disk = ReadOnlyStore()
    original = {"drafts": {"p": {"chat_message": "保留草稿"}}}
    disk.save_subject("first", original)
    disk.save_subject("second", {"cached_subject": "second"})
    store = LocalStateStoreWithMemoryFallback(disk)
    store.set_active_subject_id("first")
    assert store.active_subject_id() == "first"
    assert store.load_subject("first") == original
    store.save_subject("first", {})
    store.set_active_subject_id("second")
    assert store.load_subject("second") == {"cached_subject": "second"}
    assert store.load_subject("first") == {}
    assert disk.load_subject("first") == original
    with pytest.raises(PermissionError):
        store.clear_subject("second")
    assert store.load_subject("second") == {}


def test_denied_read_never_overwrites_unreadable_state():
    class UnreadableStore(InMemoryLocalStateStore):
        def load_subject(self, subject_id):
            raise PermissionError("unreadable")

    disk = UnreadableStore()
    store = LocalStateStoreWithMemoryFallback(disk)
    notices = []
    store.permission_notice = notices.append
    store.set_active_subject_id("first")
    assert store.load_subject("first") == {}
    store.save_subject("first", {"drafts": {}})
    assert store.load_subject("first") == {"drafts": {}}
    assert store.active_subject_id() == "first"
    assert disk.subject_states == {}
    assert len(notices) == 1


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows DPAPI")
def test_encrypted_drafts_survive_restart_in_writable_directory(tmp_path):
    store = DpapiLocalStateStore(tmp_path)
    store.set_active_subject_id("first")
    draft = {"drafts": {"p": {"chat_message": "未发送的中文草稿"}}}
    store.save_subject("first", draft)
    restarted = DpapiLocalStateStore(tmp_path)
    assert restarted.active_subject_id() == "first"
    assert restarted.load_subject("first") == draft
    assert restarted.load_subject("second") == {}
    assert all("未发送的中文草稿".encode() not in file.read_bytes() for file in tmp_path.iterdir())


def test_startup_reports_local_store_permission_error(monkeypatch):
    client_main = importlib.import_module("bgsa.client.main")
    application = QApplication.instance() or QApplication([])
    denied_path = r"C:\Users\SNight\AppData\Local\BGSA\subject.dpapi"
    messages = []

    class Workspace:
        def open(self):
            raise PermissionError(13, "Permission denied", denied_path)

    monkeypatch.setattr(client_main, "apply_workbench_theme", lambda _application: None)
    monkeypatch.setattr(client_main, "BgsaApiClient", lambda _url: object())
    monkeypatch.setattr(client_main, "ProjectWorkspace", lambda *_args: Workspace())
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        lambda _parent, title, message: messages.append((title, message)),
    )
    monkeypatch.setattr(sys, "argv", ["BGSA.exe"])

    client_main.main()

    assert messages
    assert denied_path in messages[0][1]
    assert "权限" in messages[0][1]
    assert application is not None


@pytest.mark.skipif(os.name != "nt", reason="Tests the Windows DPAPI startup path")
def test_main_warns_when_local_state_uses_memory_fallback(monkeypatch, tmp_path):
    client_main = importlib.import_module("bgsa.client.main")
    application = QApplication.instance() or QApplication([])
    original_open = os.open
    denied_paths = []
    warnings = []
    events = []
    windows = []

    def deny_temporary_file(path, flags, *args, **kwargs):
        path = Path(path)
        if path.parent != tmp_path or not path.name.startswith(".active-subject.dpapi."):
            return original_open(path, flags, *args, **kwargs)
        denied_paths.append(path)
        assert len(denied_paths) == 1, "Permission denial must not trigger another file creation"
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    class ApiClient:
        def close(self):
            pass

    class Workspace:
        def __init__(self, _api, _credentials, local_state_store):
            self.local_state_store = local_state_store

        def open(self):
            self.local_state_store.set_active_subject_id("subject-id")

    class Window:
        def __init__(self, _workspace):
            windows.append(self)

        def show(self):
            events.append("window-shown")

    monkeypatch.setattr(client_main, "apply_workbench_theme", lambda _application: None)
    monkeypatch.setattr(client_main, "BgsaApiClient", lambda _url: ApiClient())
    monkeypatch.setattr(client_main, "DpapiCredentialStore", lambda: object())
    monkeypatch.setattr(
        client_main, "DpapiLocalStateStore", lambda: DpapiLocalStateStore(tmp_path)
    )
    monkeypatch.setattr(client_main, "ProjectWorkspace", Workspace)
    monkeypatch.setattr(client_main, "WorkbenchWindow", Window)
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, title, message: (
            events.append("warning-shown"),
            warnings.append((parent, title, message)),
        ),
    )
    monkeypatch.setattr(
        QApplication,
        "exec",
        lambda _application: events.append("event-loop-started") or 0,
    )
    monkeypatch.setattr(sys, "argv", ["BGSA.exe"])
    monkeypatch.setattr(os, "open", deny_temporary_file)

    client_main.main()

    assert warnings
    assert len(denied_paths) == 1
    assert events.index("window-shown") < events.index("warning-shown")
    assert warnings[0][0] is windows[0]
    assert str(denied_paths[0]) in warnings[0][2]
    assert "只保存在内存" in warnings[0][2]
    assert "完整解压" in warnings[0][2]
    assert "普通用户目录" in warnings[0][2]
    assert application is not None
