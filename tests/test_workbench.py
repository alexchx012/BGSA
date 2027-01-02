import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from fastapi.testclient import TestClient
from PySide6.QtWidgets import QApplication

import bgsa.client.window as window_module
from bgsa.client.api import BgsaApiClient
from bgsa.client.credentials import (
    CredentialStoreWithMemoryFallback,
    DpapiCredentialStore,
    _write_bytes_atomically,
)
from bgsa.client.local_state import InMemoryLocalStateStore, LocalStateStoreWithMemoryFallback
from bgsa.client.workbench import ProjectWorkspace
from bgsa.server.app import create_app
from bgsa.client.window import WorkbenchWindow


class MemoryCredentialStore:
    def __init__(self):
        self.token = None

    def load(self):
        return self.token

    def save(self, token):
        self.token = token

    def clear(self):
        self.token = None


class PermissionDeniedLocalStateStore(InMemoryLocalStateStore):
    def __init__(self, denied_path):
        super().__init__()
        self.denied_path = denied_path

    def set_active_subject_id(self, subject_id):
        raise PermissionError(13, "Permission denied", self.denied_path)


class PermissionDeniedCredentialStore:
    def __init__(self, denied_path):
        self.denied_path = denied_path

    def load(self):
        return None

    def save(self, _token):
        raise PermissionError(13, "Permission denied", self.denied_path)

    def clear(self):
        raise PermissionError(13, "Permission denied", self.denied_path)


def test_concurrent_local_state_writes_use_distinct_temporary_files(tmp_path):
    target = tmp_path / "active-subject.dpapi"
    values = [f"subject-{index}".encode("utf-8") for index in range(20)]

    def write_value(value):
        _write_bytes_atomically(target, value)

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(write_value, values))

    assert target.read_bytes() in values
    assert list(tmp_path.glob(".active-subject.dpapi.*.tmp")) == []


def prepare_quota_session(client, credentials, project_limit=2):
    login = client.post(
        "/admin/auth/session",
        json={"username": "admin", "password": "initial-admin-password"},
    ).json()
    admin_headers = {"Authorization": f"Bearer {login['access_token']}"}
    client.post(
        "/admin/auth/password",
        headers=admin_headers,
        json={
            "current_password": "initial-admin-password",
            "new_password": "replacement-admin-password",
        },
    )
    client.put("/admin/settings/trial", headers=admin_headers, json={"enabled": False})
    subject = client.post("/auth/session", json={"nickname": "Milo"}).json()
    client.patch(
        f"/admin/subjects/{subject['subject_id']}",
        headers=admin_headers,
        json={"project_limit": project_limit},
    )
    key = client.post(
        f"/admin/subjects/{subject['subject_id']}/access-key", headers=admin_headers
    ).json()["access_key"]
    customer_session = client.post("/auth/session", json={"access_key": key}).json()
    credentials.save(customer_session["access_token"])
    return subject["subject_id"]


@pytest.mark.skipif(os.name != "nt", reason="DPAPI credentials are Windows-only")
def test_windows_credential_store_encrypts_and_clears_subject_token(tmp_path):
    credential_file = tmp_path / "subject.dpapi"
    credentials = DpapiCredentialStore(credential_file)

    credentials.save("test-subject-token")

    assert credential_file.read_bytes() != b"test-subject-token"
    assert credentials.load() == "test-subject-token"
    credentials.clear()
    assert credentials.load() is None


def test_workbench_starts_creates_switches_and_reopens_projects(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'workbench.db'}"
    app = create_app(
        database_url,
        trial_mode=False,
        project_limit=2,
        admin_username="admin",
        admin_initial_password="initial-admin-password",
    )
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        prepare_quota_session(transport, credentials)
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        first = workspace.create_project("First game", {"brief": "First draft"})
        second = workspace.create_project("Second game", {"brief": "Second draft"})
        workspace.select_project(first["project_id"])
        workspace.save_project("First game revised", {"brief": "Saved on the server"})
        subject_id = workspace.subject["subject_id"]

    restarted_app = create_app(database_url, project_limit=2)
    with TestClient(restarted_app) as transport:
        reopened_workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials
        )
        reopened_workspace.open()

    assert reopened_workspace.subject["subject_id"] == subject_id
    assert reopened_workspace.current_project["project_id"] == first["project_id"]
    assert reopened_workspace.current_project["name"] == "First game revised"
    assert reopened_workspace.current_project["content"] == {"brief": "Saved on the server"}
    assert {item["project_id"] for item in reopened_workspace.projects} == {
        first["project_id"],
        second["project_id"],
    }


def test_workspace_opens_with_memory_stores_when_dpapi_writes_are_denied(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'local-state-permission.db'}", trial_mode=True)
    denied_credential_path = r"C:\Users\SNight\AppData\Local\BGSA\subject.dpapi.tmp"
    denied_path = r"C:\Users\SNight\AppData\Local\BGSA\local-state\active-subject.dpapi.tmp"
    credentials = CredentialStoreWithMemoryFallback(
        PermissionDeniedCredentialStore(denied_credential_path)
    )
    local_state = LocalStateStoreWithMemoryFallback(
        PermissionDeniedLocalStateStore(denied_path)
    )

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials, local_state
        )

        workspace.open("Milo")

        assert workspace.subject is not None
        assert workspace.offline is False
        assert credentials.using_memory_fallback is True
        assert credentials.permission_error.filename == denied_credential_path
        assert credentials.load() == workspace.api.access_token
        assert local_state.using_memory_fallback is True
        assert local_state.permission_error.filename == denied_path
        assert local_state.active_subject_id() == workspace.subject["subject_id"]

        project = workspace.create_project("Fallback game", "Server-backed configuration")
        workspace.update_production_set_count(25)
        workspace.create_component(
            {
                "category": "card",
                "name": "Character deck",
                "quantity_per_set": 12,
                "quantity_unit": "piece",
                "specifications": {"size": "standard", "material": "paper"},
                "unpriced_attributes": {},
            }
        )

        server_bom = workspace.api.get_bom(project["project_id"])
        assert server_bom["production_set_count"] == 25
        assert server_bom["items"][0]["name"] == "Character deck"
        assert workspace.clear_subject_drafts(workspace.subject["subject_id"]) is False
        with pytest.raises(PermissionError, match="Permission denied"):
            local_state.clear_subject(workspace.subject["subject_id"])
        with pytest.raises(PermissionError, match="Permission denied"):
            credentials.clear()
        assert credentials.load() is None


def test_creating_and_selecting_a_project_fetches_changes_once_per_refresh(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'change-refresh.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        api = BgsaApiClient("http://testserver", transport)
        workspace = ProjectWorkspace(api, credentials)
        workspace.open("Milo")
        original_list_changes = api.list_changes
        requested_projects = []

        def record_change_request(project_id):
            requested_projects.append(project_id)
            return original_list_changes(project_id)

        api.list_changes = record_change_request
        project = workspace.create_project("Change tracking", "")
        assert requested_projects == [project["project_id"]]

        workspace.select_project(project["project_id"])

    assert requested_projects == [project["project_id"], project["project_id"]]


def test_native_window_creates_switches_and_reopens_saved_projects(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(
        f"sqlite:///{tmp_path / 'native-window.db'}",
        trial_mode=False,
        project_limit=2,
        admin_username="admin",
        admin_initial_password="initial-admin-password",
    )
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        prepare_quota_session(transport, credentials)
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        window = WorkbenchWindow(workspace)

        window.name_input.setText("First game")
        window.brief_input.setPlainText("First project content")
        window.create_button.click()
        first_id = workspace.current_project["project_id"]

        window.name_input.setText("Second game")
        window.brief_input.setPlainText("Second project content")
        window.create_button.click()
        second_id = workspace.current_project["project_id"]

        window.project_selector.setCurrentIndex(window.project_selector.findText("First game"))
        assert window.name_input.text() == "First game"
        assert window.brief_input.toPlainText() == "First project content"

        window.name_input.setText("First game saved")
        window.brief_input.setPlainText("Restored from the service")
        window.save_button.click()
        assert workspace.current_project["name"] == "First game saved"
        assert second_id in {item["project_id"] for item in workspace.projects}
        window.close()

        restarted_workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials
        )
        restarted_workspace.open()
        reopened_window = WorkbenchWindow(restarted_workspace)

        assert reopened_window.name_input.text() == "First game saved"
        assert reopened_window.brief_input.toPlainText() == "Restored from the service"
        reopened_window.close()

    application.processEvents()


def test_native_window_shows_trial_limit_rejection(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'native-trial-limit.db'}")

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), MemoryCredentialStore()
        )
        workspace.open("Milo")
        window = WorkbenchWindow(workspace)

        window.name_input.setText("First game")
        window.create_button.click()
        first_id = workspace.current_project["project_id"]

        window.name_input.setText("Second game")
        window.create_button.click()

        assert len(workspace.projects) == 1
        assert workspace.projects[0]["project_id"] == first_id
        assert window.statusBar().currentMessage() == "一次性试用模式仅允许创建一个配置项目。"
        window.close()

    application.processEvents()


def test_customer_access_key_is_exchanged_for_session_without_being_saved(tmp_path):
    app = create_app(
        f"sqlite:///{tmp_path / 'customer-key.db'}",
        trial_mode=False,
        admin_username="admin",
        admin_initial_password="initial-admin-password",
    )
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        login = transport.post(
            "/admin/auth/session",
            json={"username": "admin", "password": "initial-admin-password"},
        ).json()
        admin_headers = {"Authorization": f"Bearer {login['access_token']}"}
        transport.post(
            "/admin/auth/password",
            headers=admin_headers,
            json={
                "current_password": "initial-admin-password",
                "new_password": "replacement-admin-password",
            },
        )
        subject_id = workspace.subject["subject_id"]
        transport.patch(
            f"/admin/subjects/{subject_id}",
            headers=admin_headers,
            json={"project_limit": 1},
        )
        access_key = transport.post(
            f"/admin/subjects/{subject_id}/access-key", headers=admin_headers
        ).json()["access_key"]

        workspace.authorize_with_key(access_key)
        created = workspace.create_project("Authorized game", "Saved with a key")

    assert created["name"] == "Authorized game"
    assert credentials.load() is not None
    assert credentials.load() != access_key


def test_workbench_displays_field_history_and_undo_creates_a_new_version(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'history-workbench.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands", "First draft")
        window = WorkbenchWindow(workspace)

        window.brief_input.setPlainText("Revised draft")
        window.save_button.click()

        assert window.changes_table.rowCount() == 1
        assert "First draft → Revised draft" in window.changes_table.item(0, 2).text()
        change_version = int(window.changes_table.item(0, 0).text())
        window.changes_table.selectRow(0)
        window.undo_change_button.click()

        assert workspace.current_project["version"] == change_version + 1
        assert workspace.current_project["content"]["brief"] == "First draft"
        assert window.changes_table.rowCount() == 2
        assert window.changes_table.item(0, 3).text() == str(change_version)
        window.close()

    application.processEvents()


def test_workbench_offers_reapply_after_a_version_conflict(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'conflict-workbench.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()

    class Button:
        def __init__(self, label):
            self.label = label

    class ConflictDialog:
        ButtonRole = SimpleNamespace(AcceptRole=1, ActionRole=2, RejectRole=3)
        last = None

        def __init__(self, _parent):
            self.buttons = []
            self.selected = None
            ConflictDialog.last = self

        def setWindowTitle(self, _title):
            pass

        def setText(self, text):
            self.message = text

        def addButton(self, label, _role):
            button = Button(label)
            self.buttons.append(button)
            return button

        def exec(self):
            self.selected = self.buttons[1]

        def clickedButton(self):
            return self.selected

    monkeypatch.setattr(window_module, "QMessageBox", ConflictDialog)
    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        workspace.create_project("Original name", "First draft")
        window = WorkbenchWindow(workspace)
        concurrent_workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials
        )
        concurrent_workspace.open()
        concurrent_workspace.save_project("Concurrent name", {"brief": "First draft"})

        window.name_input.setText("My local name")
        window.save_button.click()

        assert workspace.current_project["name"] == "My local name"
        assert workspace.current_project["version"] == 3
        assert "当前值：/name = Concurrent name" in ConflictDialog.last.message
        assert ConflictDialog.last.buttons[1].label == "重新应用我的修改"
        window.close()

    application.processEvents()
