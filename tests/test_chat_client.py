import httpx
import os
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from bgsa.client.api import ApiError, BgsaApiClient
from bgsa.client.workbench import ProjectWorkspace
from bgsa.client.window import WorkbenchWindow


def test_chat_request_sends_version_and_operation_headers():
    transport = RecordingTransport()
    api = BgsaApiClient("https://example.test", transport)
    api.access_token = "subject-token"

    response = api.send_chat_message("project-1", "Add a card deck", 4, ("op-1", "step-1"))

    assert response["answer"] == "Please specify the material."
    assert transport.method == "POST"
    assert transport.path == "/projects/project-1/chat"
    assert transport.payload == {"message": "Add a card deck", "expected_version": 4}
    assert transport.headers == {
        "Authorization": "Bearer subject-token",
        "X-Client-API-Version": "1",
        "X-Operation-Id": "op-1",
        "Idempotency-Key": "step-1",
    }


def test_chat_client_preserves_saved_assistant_status_when_provider_is_unavailable():
    transport = RecordingTransport(
        status_code=503,
        body={
            "answer": "AI 服务中断，已提交变更保留。",
            "tool_steps": [{"tool": "add_component", "status": "committed"}],
            "project_version": 5,
            "failed": True,
        },
    )
    api = BgsaApiClient("https://example.test", transport)

    result = api.send_chat_message("project-1", "Add cards", 4, ("op-1", "step-1"))

    assert result["failed"] is True
    assert result["project_version"] == 5
    assert result["tool_steps"][0]["status"] == "committed"


def test_workspace_reloads_saved_chat_after_sending_message():
    api = MemoryChatApi()
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    workspace.current_project = api.project
    workspace.projects = [api.project]

    result = workspace.send_chat_message("Add a card deck")

    assert result["answer"] == "Please specify the material."
    assert api.sent["expected_version"] == 4
    assert workspace.current_project["version"] == 4
    assert [message["role"] for message in workspace.chat_messages] == ["user", "assistant"]
    assert workspace.chat_messages[-1]["content"] == "Please specify the material."


def test_unknown_chat_result_keeps_operation_ids_for_explicit_retry():
    api = UncertainChatApi()
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    workspace.current_project = api.project

    with pytest.raises(ApiError, match="network_unavailable"):
        workspace.send_chat_message("Add a card deck")

    with pytest.raises(ApiError, match="chat_operation_pending"):
        workspace.send_chat_message("Add a dice set")
    workspace.send_chat_message("Add a card deck")

    assert api.requests[0] == api.requests[1]


class UncertainChatApi:
    def __init__(self):
        self.project = {"project_id": "project-1", "name": "Project", "version": 4, "content": {}}
        self.requests = []

    def send_chat_message(self, project_id, message, expected_version, operation_ids):
        self.requests.append((project_id, message, expected_version, operation_ids))
        if len(self.requests) == 1:
            raise ApiError(0, "network_unavailable")
        return {"answer": "ok", "tool_steps": []}

    def get_project(self, project_id):
        return self.project

    def get_bom(self, project_id):
        return {"project_version": 4, "production_set_count": 1, "items": []}

    def get_quotes(self, project_id):
        return {
            "project_version": 4,
            "current_quote": None,
            "history": [],
            "blocking_fields": [],
            "needs_recalculation": True,
        }

    def get_chat(self, project_id):
        return []

    def list_projects(self):
        return [self.project]

    def list_changes(self, project_id):
        return []


@pytest.mark.parametrize(("tool_steps", "completed"), [
    ([], 0),
    ([
        {"tool": "add_component", "round": 1, "status": "failed"},
        {"tool": "add_component", "round": 1, "status": "committed"},
        {"tool": "read_configuration", "round": 2, "status": "completed"},
    ], 2),
    ([{"tool": "update_component", "round": 1, "status": "pending"}], None),
])
def test_fluent_workbench_sends_and_displays_persisted_chat(tool_steps, completed):
    application = QApplication.instance() or QApplication([])
    api = MemoryChatApi(tool_steps)
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    workspace.current_project = api.project
    workspace.projects = [api.project]
    window = WorkbenchWindow(workspace)
    window.chat_input.setPlainText("Add a card deck")

    window.send_chat_button.click()

    assert api.sent is None
    assert "发送前请先阅读" in window.statusBar().currentMessage()
    assert "七天" in window.chat_privacy_notice.text()
    window.chat_privacy_acknowledgement.setChecked(True)
    window.send_chat_button.click()

    assert window.chat_input.toPlainText() == ""
    assert "Add a card deck" in window.chat_history.toPlainText()
    assert "Please specify the material." in window.chat_history.toPlainText()
    if completed:
        transcript = window.chat_history.toPlainText()
        assert "已提交 1 项（add_component）" in transcript
        assert "已完成 1 项（read_configuration）" in transcript
        assert "失败 1 项（add_component）" in transcript
    if completed is None:
        assert "待确认 1 项（update_component）" in window.chat_history.toPlainText()
        assert "已完成" not in window.chat_history.toPlainText()
        assert window.statusBar().currentMessage() == "消息已保存，请确认 AI 提议的配件变更"
    else:
        assert window.statusBar().currentMessage() == f"消息已保存，完成 {completed} 项工具操作"
    window.close()
    application.processEvents()


def test_empty_workspace_requires_a_project_before_editing():
    application = QApplication.instance() or QApplication([])
    api = MemoryChatApi()
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    window = WorkbenchWindow(workspace)
    try:
        actions = (
            window.chat_input, window.send_chat_button,
            window.production_set_count_input, window.save_production_count_button,
            window.reload_bom_button, window.component_name_input,
        )
        assert window.create_button.isEnabled()
        assert all(not action.isEnabled() for action in actions)
        workspace.current_project = api.project
        workspace.projects = [api.project]
        window._refresh_projects()
        assert all(action.isEnabled() for action in actions)
    finally:
        window.close()
        application.processEvents()


def test_reopening_project_shows_latest_chat_receipt_after_layout():
    application = QApplication.instance() or QApplication([])
    api = MemoryChatApi()
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    workspace.current_project = api.project
    workspace.projects = [api.project]
    workspace.chat_messages = [
        {"role": "assistant", "content": f"Message {index}"} for index in range(30)
    ]
    window = WorkbenchWindow(workspace)
    try:
        window.show()
        application.processEvents()
        scrollbar = window.chat_history.verticalScrollBar()
        assert scrollbar.maximum() > 0
        assert scrollbar.value() == scrollbar.maximum()
    finally:
        window.close()
        application.processEvents()


class RecordingTransport:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.body = body or {"answer": "Please specify the material."}

    def request(self, method, path, json=None, headers=None):
        self.method = method
        self.path = path
        self.payload = json
        self.headers = headers
        return httpx.Response(self.status_code, json=self.body)


class MemoryChatApi:
    def __init__(self, tool_steps=()):
        self.project = {"project_id": "project-1", "name": "Project", "version": 4, "content": {}}
        self.sent = None
        self.messages = []
        self.tool_steps = list(tool_steps)

    def send_chat_message(self, project_id, message, expected_version, operation_ids):
        self.sent = {"project_id": project_id, "message": message, "expected_version": expected_version}
        self.messages = [
            {"message_id": "user-1", "role": "user", "content": message},
            {
                "message_id": "assistant-1",
                "role": "assistant",
                "content": "Please specify the material.",
                "tool_steps": self.tool_steps,
            },
        ]
        return {
            "answer": "Please specify the material.",
            "tool_steps": self.tool_steps,
            "project_version": 4,
        }

    def get_project(self, project_id):
        return self.project

    def get_bom(self, project_id):
        return {"project_version": self.project["version"], "production_set_count": 1, "items": []}

    def get_quotes(self, project_id):
        return {
            "project_version": self.project["version"],
            "current_quote": None,
            "history": [],
            "blocking_fields": [],
            "needs_recalculation": True,
        }

    def get_chat(self, project_id):
        return self.messages

    def list_projects(self):
        return [self.project]

    def list_changes(self, project_id):
        return []


class MemoryCredentialStore:
    def load(self):
        return None

    def save(self, token):
        pass
