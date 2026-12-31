from uuid import uuid4

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from bgsa.server.app import create_app


class ScriptedModel:
    def __init__(self, responses):
        self.responses = iter(responses)

    def bind_tools(self, tools, tool_choice, parallel_tool_calls):
        assert tool_choice == "auto"
        assert parallel_tool_calls is False
        assert tools
        return self

    def invoke(self, messages):
        return next(self.responses)


class FailingModel(ScriptedModel):
    def __init__(self, response):
        self.response = response
        self.called = False

    def invoke(self, messages):
        if not self.called:
            self.called = True
            return self.response
        raise RuntimeError("provider error must stay out of customer output")


def test_chat_persists_clarification_and_restores_it_on_reload(tmp_path):
    model = ScriptedModel([AIMessage(content="请说明卡牌尺寸和材质。")])
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-history.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "我想加一副卡牌"},
        )
        history = client.get(f"/projects/{project_id}/chat", headers=headers)

    assert response.status_code == 200
    assert response.json()["answer"] == "请说明卡牌尺寸和材质。"
    assert response.json()["tool_steps"] == []
    assert [item["role"] for item in history.json()] == ["user", "assistant"]
    assert history.json()[0]["content"] == "我想加一副卡牌"


def test_chat_tool_write_uses_current_project_version_and_replays_idempotently(tmp_path):
    component_call = {
        "name": "add_component",
        "args": {
            "category": "card",
            "name": "主牌组",
            "quantity_per_set": 54,
            "specifications": {"size": "standard", "material": "paper"},
        },
        "id": "tool-add-card",
    }
    model = ScriptedModel(
        [AIMessage(content="", tool_calls=[component_call]), AIMessage(content="已添加一副 54 张主牌组。")]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-component.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        request_headers = write_headers("chat-op", "chat-step")
        payload = {"expected_version": 1, "message": "添加 54 张标准纸质主牌组"}
        first = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **request_headers},
            json=payload,
        )
        replay = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **request_headers},
            json=payload,
        )
        project = client.get(f"/projects/{project_id}", headers=headers).json()
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()
        changes = client.get(f"/projects/{project_id}/changes", headers=headers).json()

    assert first.status_code == 200
    assert replay.json() == first.json()
    assert first.json()["project_version"] == 2
    assert [step["status"] for step in first.json()["tool_steps"]] == ["committed"]
    assert project["version"] == 2
    assert len(bom["items"]) == 1
    assert bom["items"][0]["quantity_per_set"] == 54
    assert changes[0]["version"] == 2


def test_chat_request_rejects_stale_expected_version(tmp_path):
    model = ScriptedModel([])
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-stale.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        client.patch(
            f"/projects/{project_id}",
            headers={**headers, **write_headers("edit-op", "edit-step")},
            json={"expected_version": 1, "name": "New name"},
        )
        stale = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "加卡牌"},
        )

    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "project_version_conflict"
    assert "expected_version" in stale.json()["detail"]


def test_chat_field_update_changes_only_the_named_component_field(tmp_path):
    model = ScriptedModel([])
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-field-update.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        created = client.post(
            f"/projects/{project_id}/components",
            headers={**headers, **write_headers()},
            json={
                "expected_version": 1,
                "category": "card",
                "name": "主牌组",
                "quantity_per_set": 54,
                "specifications": {"size": "standard", "material": "linen"},
            },
        )
        model = ScriptedModel(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "update_component",
                            "args": {
                                "entry_id": created.json()["entry_id"],
                                "name": "角色牌组",
                            },
                            "id": "tool-update-card",
                        }
                    ],
                ),
                AIMessage(content="名称已更新，其他字段保持不变。"),
            ]
        )
        app.state.chat_model_factory = lambda: model
        updated = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 2, "message": "只把主牌组名称改成角色牌组"},
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert updated.status_code == 200
    assert bom["project_version"] == 3
    assert bom["items"][0]["name"] == "角色牌组"
    assert bom["items"][0]["specifications"] == {"size": "standard", "material": "linen"}
    assert bom["items"][0]["quantity_per_set"] == 54


def test_chat_tool_loop_stops_after_five_calls_without_reverting_writes(tmp_path):
    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "read_configuration",
                    "args": {},
                    "id": f"read-{index}",
                }
            ],
        )
        for index in range(6)
    ]
    model = ScriptedModel(responses)
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-tool-limit.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "查看配置"},
        )

    assert response.status_code == 200
    assert "五次工具操作上限" in response.json()["answer"]
    assert len(response.json()["tool_steps"]) == 5


def test_chat_rejects_parallel_tool_requests_without_writing(tmp_path):
    model = ScriptedModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "read_configuration", "args": {}, "id": "read-1"},
                    {
                        "name": "add_component",
                        "args": {
                            "category": "card",
                            "name": "Main deck",
                            "quantity_per_set": 54,
                            "specifications": {"size": "standard", "material": "paper"},
                        },
                        "id": "add-1",
                    },
                ],
            )
        ]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-parallel-tools.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "查看配置并添加主牌组"},
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert response.status_code == 200
    assert "未执行这组操作" in response.json()["answer"]
    assert bom["project_version"] == 1
    assert bom["items"] == []


def test_model_failure_after_a_committed_tool_keeps_the_change_and_reports_it(tmp_path):
    component_call = {
        "name": "add_component",
        "args": {
            "category": "card",
            "name": "主牌组",
            "quantity_per_set": 54,
            "specifications": {"size": "standard", "material": "paper"},
        },
        "id": "tool-add-card",
    }
    model = FailingModel(AIMessage(content="", tool_calls=[component_call]))
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-provider-failure.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "添加主牌组"},
        )
        project = client.get(f"/projects/{project_id}", headers=headers).json()
        history = client.get(f"/projects/{project_id}/chat", headers=headers).json()

    assert response.status_code == 503
    assert response.json()["tool_steps"] == [{"tool": "add_component", "status": "committed"}]
    assert "已提交 1 项变更" in response.json()["answer"]
    assert "provider error" not in response.json()["answer"]
    assert project["version"] == 2
    assert [message["role"] for message in history] == ["user", "assistant"]


def test_chat_service_error_is_saved_when_server_key_is_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    app = create_app(f"sqlite:///{tmp_path / 'chat-no-key.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "询问配件规格"},
        )
        history = client.get(f"/projects/{project_id}/chat", headers=headers).json()

    assert response.status_code == 503
    assert response.json()["failed"] is True
    assert "暂时不可用" in response.json()["answer"]
    assert [message["role"] for message in history] == ["user", "assistant"]
    assert "credentials are unavailable" not in history[-1]["content"]


def create_project(client: TestClient) -> tuple[dict, str]:
    session = client.post("/auth/session", json={"nickname": "Milo"}).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    project = client.post(
        "/projects",
        headers={**headers, **write_headers()},
        json={"name": "Dialogue project"},
    ).json()
    return headers, project["project_id"]


def write_headers(operation_id: str | None = None, step_id: str | None = None) -> dict:
    return {
        "X-Operation-Id": operation_id or str(uuid4()),
        "Idempotency-Key": step_id or str(uuid4()),
    }
