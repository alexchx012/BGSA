import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
import pytest
from fastapi.testclient import TestClient
from PySide6.QtWidgets import QApplication

from bgsa.client.api import ApiError, BgsaApiClient
from bgsa.client.credentials import DpapiCredentialStore
from bgsa.client.local_state import DpapiLocalStateStore, InMemoryLocalStateStore
import bgsa.client.window as window_module
from bgsa.client.window import WorkbenchWindow
from bgsa.client.workbench import ProjectWorkspace
from bgsa.server.app import create_app
import bgsa.server.app as server_app_module


class MessageBoxButton:
    def __init__(self, label):
        self.label = label


class MessageBoxStub:
    ButtonRole = SimpleNamespace(AcceptRole=1, DestructiveRole=2, RejectRole=3)

    def __init__(self, _parent):
        self.buttons = []

    def setWindowTitle(self, _title):
        pass

    def setText(self, _text):
        pass

    def addButton(self, label, _role):
        button = MessageBoxButton(label)
        self.buttons.append(button)
        return button

    def exec(self):
        self.selected = self.selected_button()

    def clickedButton(self):
        return self.selected


def connection_failure(request):
    raise httpx.ConnectError("offline", request=request)


class MemoryCredentialStore:
    def __init__(self):
        self.token = None

    def load(self):
        return self.token

    def save(self, token):
        self.token = token

    def clear(self):
        self.token = None


@pytest.mark.skipif(os.name != "nt", reason="DPAPI is Windows-only")
def test_local_state_store_encrypts_subject_drafts_and_pending_operations(tmp_path):
    store = DpapiLocalStateStore(tmp_path)
    state = {
        "drafts": {"project-1": {"chat_message": "未发送文本"}},
        "pending_operations": [{"operation_id": "op-1", "step_id": "step-1"}],
    }

    store.set_active_subject_id("subject-1")
    store.save_subject("subject-1", state)

    active_file = tmp_path / "active-subject.dpapi"
    state_file = next(
        path for path in tmp_path.glob("*.dpapi") if path.name != "active-subject.dpapi"
    )
    assert b"subject-1" not in active_file.read_bytes()
    assert "未发送文本".encode("utf-8") not in state_file.read_bytes()
    assert store.active_subject_id() == "subject-1"
    assert store.load_subject("subject-1") == state

    store.clear_subject("subject-1")
    assert store.load_subject("subject-1") == {}


def test_local_state_isolated_by_subject_and_returns_independent_values():
    store = InMemoryLocalStateStore()
    draft = {"project-1": {"brief": "本地草稿"}}

    store.set_active_subject_id("subject-1")
    store.save_subject("subject-1", {"drafts": draft})
    loaded = store.load_subject("subject-1")
    loaded["drafts"]["project-1"]["brief"] = "已改副本"

    assert store.load_subject("subject-1")["drafts"]["project-1"]["brief"] == "本地草稿"
    assert store.load_subject("subject-2") == {}


def test_workspace_saves_and_restores_project_drafts(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'draft-recovery.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()
    local_state = InMemoryLocalStateStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials, local_state
        )
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands", "已提交摘要")
        workspace.save_draft(
            project["project_id"],
            {
                "name": "未提交名称",
                "brief": "未提交摘要",
                "chat_message": "还没发送",
                "production_set_count": "2400",
            },
        )

        restarted = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials, local_state
        )
        restarted.open()

        assert restarted.current_project["content"]["brief"] == "已提交摘要"
        assert restarted.draft_for(project["project_id"]) == {
            "name": "未提交名称",
            "brief": "未提交摘要",
            "chat_message": "还没发送",
            "production_set_count": "2400",
        }


def _make_fake_subject_dialog(accepted: bool, mode: str, value: str, draft_decision: str):
    """Build a lightweight SubjectDialog test double returning fixed exec and submission values."""

    class FakeSubjectDialog:
        ResultPrimary = 1

        def __init__(self, _subject, _has_current_project, _parent=None):
            pass

        def exec(self):
            return 1 if accepted else 0

        def submission(self):
            return (mode, value, draft_decision)

    return FakeSubjectDialog


@pytest.mark.parametrize(
    ("decision", "keeps_draft", "switches"),
    [("保留加密草稿", True, True), ("丢弃草稿", False, True), ("取消", True, False)],
)
def test_window_requires_a_draft_decision_before_switching_subject(
    tmp_path, monkeypatch, decision, keeps_draft, switches
):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'subject-switch.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()
    local_state = InMemoryLocalStateStore()

    draft_mode = "discard" if decision == "丢弃草稿" else "save"
    monkeypatch.setattr(
        window_module,
        "SubjectDialog",
        _make_fake_subject_dialog(decision != "取消", "access_key", "valid-key", draft_mode),
    )
    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials, local_state
        )
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands", "Saved on server")
        previous_subject_id = workspace.subject["subject_id"]
        window = WorkbenchWindow(workspace)
        window.brief_input.setPlainText("Unsubmitted brief")
        prompt_count = []

        def authorize(_access_key):
            prompt_count.append("prompted")
            workspace._clear_memory()
            workspace.subject = {"subject_id": "subject-2", "nickname": "New"}
            workspace.local_state_store.set_active_subject_id("subject-2")
            workspace.local_state = workspace.local_state_store.load_subject("subject-2")

        workspace.authorize_with_key = authorize
        window._refresh_projects = lambda: None

        window._switch_subject()

        assert bool(prompt_count) is switches
        old_subject_drafts = local_state.load_subject(previous_subject_id).get("drafts", {})
        assert bool(old_subject_drafts) is keeps_draft
        if keeps_draft:
            assert old_subject_drafts[project["project_id"]]["brief"] == "Unsubmitted brief"
        else:
            assert old_subject_drafts == {}
        window.close()


def test_failed_subject_switch_does_not_discard_a_draft(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'failed-switch.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()
    local_state = InMemoryLocalStateStore()

    monkeypatch.setattr(
        window_module,
        "SubjectDialog",
        _make_fake_subject_dialog(True, "access_key", "invalid-key", "discard"),
    )
    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials, local_state
        )
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands", "Saved on server")
        window = WorkbenchWindow(workspace)
        window.brief_input.setPlainText("Unsubmitted brief")

        window._switch_subject()

        assert workspace.subject["subject_id"] == local_state.active_subject_id()
        assert workspace.draft_for(project["project_id"])["brief"] == "Unsubmitted brief"
        window.close()


def test_switch_to_trial_subject_creates_new_subject_refreshes_quota_and_clears_old_draft(
    tmp_path, monkeypatch
):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'trial-switch.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()
    local_state = InMemoryLocalStateStore()

    monkeypatch.setattr(
        window_module,
        "SubjectDialog",
        _make_fake_subject_dialog(True, "trial", "新试用访客", "discard"),
    )
    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials, local_state
        )
        workspace.open("Milo")
        assert workspace.subject["projects_created"] == 0
        assert workspace.subject["project_limit"] == 1
        project = workspace.create_project("Clockwork Islands", "Saved on server")
        workspace.quote_options = {"options": [{"level": "standard"}]}
        previous_subject_id = workspace.subject["subject_id"]
        window = WorkbenchWindow(workspace)
        window.brief_input.setPlainText("Unsubmitted brief")

        window._switch_subject()

        assert workspace.subject["subject_id"] != previous_subject_id
        assert workspace.subject["nickname"] == "新试用访客"
        assert workspace.subject["projects_created"] == 0
        assert workspace.current_project is None
        assert workspace.quote_options is None
        assert local_state.load_subject(previous_subject_id).get("drafts", {}) == {}
        window.close()


def test_unknown_write_is_queried_after_restart_and_only_retried_explicitly(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'pending-recovery.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()
    local_state = InMemoryLocalStateStore()

    with TestClient(app) as transport:
        api = BgsaApiClient("http://testserver", transport)
        workspace = ProjectWorkspace(api, credentials, local_state)
        workspace.open("Milo")
        original_create = api.create_project
        seen_ids = []

        def timeout_before_response(name, content, operation_ids=None):
            seen_ids.append(operation_ids)
            if len(seen_ids) == 1:
                raise ApiError(0, "request_timeout")
            return original_create(name, content, operation_ids)

        api.create_project = timeout_before_response
        with pytest.raises(ApiError, match="request_timeout"):
            workspace.create_project("Clockwork Islands", "Draft")
        pending = workspace.pending_operations[0]

        restarted = ProjectWorkspace(api, credentials, local_state)
        restarted.open()

        assert len(seen_ids) == 1
        assert restarted.pending_operations[0]["recovery_status"] == "not_found"

        result = restarted.retry_pending_operation(
            pending["operation_id"], pending["step_id"]
        )

        assert len(seen_ids) == 2
        assert seen_ids[1] == seen_ids[0]
        assert result["project_id"] == restarted.current_project["project_id"]
        assert restarted.pending_operations == []


def test_committed_write_with_lost_response_is_recovered_without_replay(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'committed-recovery.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()
    local_state = InMemoryLocalStateStore()

    with TestClient(app) as transport:
        api = BgsaApiClient("http://testserver", transport)
        workspace = ProjectWorkspace(api, credentials, local_state)
        workspace.open("Milo")
        original_create = api.create_project
        seen_ids = []

        def commit_then_timeout(name, content, operation_ids=None):
            seen_ids.append(operation_ids)
            result = original_create(name, content, operation_ids)
            if len(seen_ids) == 1:
                raise ApiError(0, "request_timeout")
            return result

        api.create_project = commit_then_timeout
        with pytest.raises(ApiError, match="request_timeout"):
            workspace.create_project("Clockwork Islands", "Draft")
        pending = workspace.pending_operations[0]

        restarted = ProjectWorkspace(api, credentials, local_state)
        restarted.open()

        assert len(seen_ids) == 1
        assert restarted.pending_operations == []
        assert restarted.current_project["name"] == "Clockwork Islands"
        recovered = restarted.local_state["recovered_operations"][-1]
        assert recovered["operation_id"] == pending["operation_id"]
        assert recovered["server_result"]["status"] == "completed"


@pytest.mark.parametrize(
    ("transport_handler", "expected_reason"),
    [
        (
            connection_failure,
            "service_unavailable",
        ),
        (
            lambda request: httpx.Response(
                200,
                json={
                    "api_version": 5,
                    "minimum_client_api_version": 5,
                    "maximum_client_api_version": 5,
                },
                request=request,
            ),
            "client_api_incompatible",
        ),
    ],
)
def test_offline_and_incompatible_api_load_stale_cache_and_block_writes(
    transport_handler, expected_reason
):
    credentials = MemoryCredentialStore()
    credentials.save("saved-token")
    local_state = InMemoryLocalStateStore()
    local_state.set_active_subject_id("subject-1")
    local_state.save_subject(
        "subject-1",
        {
            "cached_subject": {"subject_id": "subject-1", "nickname": "Milo"},
            "last_project": {
                "project_id": "project-1",
                "name": "Cached project",
                "version": 3,
                "content": {"brief": "Server snapshot"},
            },
            "cached_bom": {"project_version": 3, "production_set_count": 1, "items": []},
        },
    )
    transport = httpx.Client(
        base_url="http://testserver", transport=httpx.MockTransport(transport_handler)
    )
    workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials, local_state)

    workspace.open()

    assert workspace.offline is True
    assert workspace.offline_reason == expected_reason
    assert workspace.projects[0]["offline_cache"] is True
    assert workspace.current_project["content"]["brief"] == "Server snapshot"
    with pytest.raises(ApiError):
        workspace.save_project("Cached project", {"brief": "must not write"})


def test_running_client_keeps_draft_when_server_api_becomes_incompatible(
    tmp_path, monkeypatch
):
    app = create_app(f"sqlite:///{tmp_path / 'runtime-version-change.db'}", trial_mode=True)
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), credentials
        )
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands", "Original content")
        workspace.save_draft(
            project["project_id"], {"brief": "Keep this local draft"}
        )

        monkeypatch.setattr(server_app_module, "API_CONTRACT_VERSION", 2)
        monkeypatch.setattr(
            server_app_module, "MINIMUM_CLIENT_API_VERSION", 2, raising=False
        )
        monkeypatch.setattr(
            server_app_module, "MAXIMUM_CLIENT_API_VERSION", 2, raising=False
        )

        with pytest.raises(ApiError, match="client_api_incompatible") as error:
            workspace.save_project(
                "Clockwork Islands", {"brief": "Must not reach the server"}
            )

        assert error.value.status_code == 426
        assert workspace.draft_for(project["project_id"]) == {
            "brief": "Keep this local draft"
        }
        assert workspace.api.api_compatible is False
        assert workspace.write_block_reason == "client_api_incompatible"
        saved_project = workspace.api.get_project(project["project_id"])
        assert saved_project["content"] == {"brief": "Original content"}

        legacy_request = transport.post(
            "/projects",
            headers={"Authorization": f"Bearer {workspace.api.access_token}"},
            json={"name": "Legacy write", "content": {}},
        )
        assert legacy_request.status_code == 426
        assert legacy_request.json()["detail"]["code"] == "client_api_incompatible"


def test_compatible_legacy_api_version_can_write_without_version_header(
    tmp_path, monkeypatch
):
    app = create_app(f"sqlite:///{tmp_path / 'legacy-version-range.db'}", trial_mode=True)
    monkeypatch.setattr(server_app_module, "API_CONTRACT_VERSION", 2)
    monkeypatch.setattr(
        server_app_module, "MINIMUM_CLIENT_API_VERSION", 1, raising=False
    )
    monkeypatch.setattr(
        server_app_module, "MAXIMUM_CLIENT_API_VERSION", 2, raising=False
    )

    with TestClient(app) as transport:
        version = transport.get("/version").json()
        session = transport.post("/auth/session", json={"nickname": "Legacy"})
        project = transport.post(
            "/projects",
            headers={
                "Authorization": f"Bearer {session.json()['access_token']}",
                "X-Operation-Id": "legacy-operation",
                "Idempotency-Key": "legacy-step",
            },
            json={"name": "Compatible legacy project", "content": {}},
        )

    assert version["minimum_client_api_version"] == 1
    assert version["maximum_client_api_version"] == 2
    assert session.status_code == 201
    assert project.status_code == 201


@pytest.mark.skipif(os.name != "nt", reason="DPAPI is Windows-only")
def test_windows_credential_store_and_local_state_store_can_share_user_protection(tmp_path):
    credentials = DpapiCredentialStore(tmp_path / "credential.dpapi")
    local_state = DpapiLocalStateStore(tmp_path / "local-state")

    credentials.save("access-token")
    local_state.set_active_subject_id("subject-1")
    local_state.save_subject("subject-1", {"drafts": {"project-1": {"brief": "未提交"}}})

    assert credentials.load() == "access-token"
    assert local_state.active_subject_id() == "subject-1"
    assert local_state.load_subject("subject-1")["drafts"]["project-1"]["brief"] == "未提交"
