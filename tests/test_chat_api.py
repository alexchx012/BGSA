from uuid import uuid4

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from bgsa.server.app import create_app
from bgsa.server.chat import TOOL_SCHEMAS


class ScriptedModel:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.call_count = 0

    def bind_tools(self, tools, tool_choice, parallel_tool_calls):
        assert tool_choice == "auto"
        assert parallel_tool_calls is False
        assert tools
        return self

    def invoke(self, messages):
        self.call_count += 1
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


class ToolResultCapturingModel(ScriptedModel):
    def __init__(self, responses):
        super().__init__(responses)
        self.invocations = []

    def invoke(self, messages):
        self.invocations.append(list(messages))
        return super().invoke(messages)


def test_chat_tool_contract_supports_other_components_with_complete_price_metadata():
    add_component = next(
        tool["function"] for tool in TOOL_SCHEMAS if tool["function"]["name"] == "add_component"
    )
    category_schema = add_component["parameters"]["properties"]["category"]
    price_schema = add_component["parameters"]["properties"]["customer_unit_price"]

    assert "other" in category_schema["enum"]
    assert price_schema["required"] == ["amount", "currency", "unit"]
    assert price_schema["additionalProperties"] is False


def test_prompt_requires_clarification_for_ambiguous_sizes_and_zero_quantity():
    from bgsa.server.chat import SYSTEM_PROMPT

    assert "最大" in SYSTEM_PROMPT
    assert "零数量" in SYSTEM_PROMPT
    assert "失败后最多尝试一次修正" in SYSTEM_PROMPT
    assert "所有报价阻塞规格" in SYSTEM_PROMPT
    assert "不调用 add_component" in SYSTEM_PROMPT


def test_prompt_and_quote_schema_cover_explicit_cost_impact_requests():
    from bgsa.server.chat import SYSTEM_PROMPT

    preview_quote = next(
        tool["function"] for tool in TOOL_SCHEMAS if tool["function"]["name"] == "preview_quote"
    )

    assert "降低成本" in SYSTEM_PROMPT
    assert "preview_quote" in SYSTEM_PROMPT
    assert "未要求的可选" in SYSTEM_PROMPT
    assert "预览变更前报价" in SYSTEM_PROMPT
    assert "四步内完成" in SYSTEM_PROMPT
    assert "报价预览是只读操作" in SYSTEM_PROMPT
    assert "对比成本" in preview_quote["description"]
    assert "变更前配置" in preview_quote["description"]
    assert "预览本身不授权" in preview_quote["description"]
    assert "模型不得估算、代算或保证金额变化" in preview_quote["description"]


def test_add_component_schema_requires_all_blocking_specs_before_creation():
    add_component = next(
        tool["function"] for tool in TOOL_SCHEMAS if tool["function"]["name"] == "add_component"
    )
    specifications = add_component["parameters"]["properties"]["specifications"]

    assert "必须同时明确 size 和 material" in specifications["description"]
    assert "不调用 add_component" in specifications["description"]


def test_invalid_component_tool_result_returns_safe_field_error_to_model(tmp_path):
    model = ToolResultCapturingModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "die",
                            "name": "D6",
                            "quantity_per_set": 1,
                            "specifications": {
                                "face_count": "6 faces",
                                "size": "16 mm",
                                "material": "wood",
                            },
                        },
                        "id": "add-invalid-die",
                    }
                ],
            ),
            AIMessage(content="面数需要填写为整数 6，目前没有更改配置。"),
        ]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'safe-tool-field-errors.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "每套加一颗六面骰子"},
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    tool_result = model.invocations[1][-1].content
    assert response.status_code == 200
    assert '"field": "face_count"' in tool_result
    assert '"error": "integer_required"' in tool_result
    assert "6 faces" not in tool_result
    assert bom["project_version"] == 1
    assert bom["items"] == []


def test_incomplete_standard_component_is_rejected_before_any_bom_write(tmp_path):
    model = ToolResultCapturingModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "card",
                            "name": "主牌组",
                            "quantity_per_set": 54,
                            "specifications": {},
                        },
                        "id": "add-card-without-required-specifications",
                    }
                ],
            ),
            AIMessage(content="添加卡牌前请提供尺寸和材质。"),
        ]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-rejects-incomplete-card.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "我想新增一个标准卡牌条目"},
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    tool_result = model.invocations[1][-1].content
    assert response.status_code == 200
    assert response.json()["answer"] == "添加卡牌前请提供尺寸和材质。"
    assert response.json()["tool_steps"] == [
        {"tool": "add_component", "status": "failed"}
    ]
    assert '"error": "required_component_specifications_missing"' in tool_result
    assert '"field": "size"' in tool_result
    assert '"field": "material"' in tool_result
    assert bom["project_version"] == 1
    assert bom["items"] == []


def test_one_tool_repair_keeps_prior_commit_and_can_finish_independent_component(tmp_path):
    model = ToolResultCapturingModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "card",
                            "name": "主牌组",
                            "quantity_per_set": 54,
                            "specifications": {"size": "standard", "material": "paper"},
                        },
                        "id": "add-card",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "die",
                            "name": "D6",
                            "quantity_per_set": 1,
                            "specifications": {"face_count": "six", "size": "16mm", "material": "wood"},
                        },
                        "id": "add-invalid-die",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "die",
                            "name": "D6",
                            "quantity_per_set": 1,
                            "specifications": {"face_count": 6, "size": "16mm", "material": "wood"},
                        },
                        "id": "add-valid-die",
                    }
                ],
            ),
            AIMessage(content="两项独立配件均已记录。"),
        ]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-one-tool-repair.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "添加主牌组和六面骰子"},
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert response.status_code == 200
    assert [step["status"] for step in response.json()["tool_steps"]] == [
        "committed",
        "failed",
        "committed",
    ]
    assert model.call_count == 4
    assert {item["name"] for item in bom["items"]} == {"主牌组", "D6"}
    assert bom["project_version"] == 3


def test_second_failed_tool_attempt_stops_without_a_third_model_call(tmp_path):
    model = ToolResultCapturingModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "die",
                            "name": "D6",
                            "quantity_per_set": 1,
                            "specifications": {"face_count": "six", "size": "16mm", "material": "wood"},
                        },
                        "id": "invalid-die-one",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "die",
                            "name": "D6",
                            "quantity_per_set": 1,
                            "specifications": {"face_count": 0, "size": "16mm", "material": "wood"},
                        },
                        "id": "invalid-die-two",
                    }
                ],
            ),
            AIMessage(content="这条回答不应被调用。"),
        ]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-stop-after-failed-repair.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "添加一颗六面骰子"},
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert response.status_code == 200
    assert "修正操作仍未成功" in response.json()["answer"]
    assert "不应被调用" not in response.json()["answer"]
    assert model.call_count == 2
    assert [step["status"] for step in response.json()["tool_steps"]] == ["failed", "failed"]
    assert bom["project_version"] == 1
    assert bom["items"] == []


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


def test_ambiguous_batch_or_per_set_quantity_asks_for_clarification_without_writing(tmp_path):
    model = ScriptedModel(
        [AIMessage(content="请确认 1200 张是每套数量还是整批总数，并说明生产套数。")]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'ambiguous-quantity.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": 1, "message": "做一批游戏，需要 1200 张卡牌"},
        )
        project = client.get(f"/projects/{project_id}", headers=headers).json()
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()
        quotes = client.get(f"/projects/{project_id}/quotes", headers=headers).json()

    assert response.status_code == 200
    assert "每套数量" in response.json()["answer"]
    assert "整批总数" in response.json()["answer"]
    assert response.json()["tool_steps"] == []
    assert project["version"] == 1
    assert bom["items"] == []
    assert quotes["history"] == []


def test_chat_quote_preview_with_unpriced_other_returns_blockers_without_amount(tmp_path):
    model = ScriptedModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "preview_quote", "args": {}, "id": "preview-blocked-quote"}
                ],
            ),
            AIMessage(content="这项其他配件尚无单价，我不能给出总额。请提供单价、币种和计价单位。"),
        ]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'chat-unpriced-other.db'}",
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
                "category": "other",
                "name": "布袋",
                "quantity_per_set": 1,
                "quantity_unit": "piece",
                "specifications": {"description": "内袋"},
            },
        )
        current_bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={"expected_version": current_bom["project_version"], "message": "请报价"},
        )
        quotes = client.get(f"/projects/{project_id}/quotes", headers=headers).json()

    assert created.status_code == 201
    assert response.status_code == 200
    assert "不能给出总额" in response.json()["answer"]
    assert "¥" not in response.json()["answer"]
    assert response.json()["tool_steps"] == [
        {"tool": "preview_quote", "status": "completed"}
    ]
    assert quotes["history"] == []


def test_chat_asks_for_currency_and_unit_before_storing_incomplete_customer_price(tmp_path):
    model = ScriptedModel(
        [AIMessage(content="0.50 尚未包含币种和计价单位。请确认币种代码，以及价格是按每个、每袋还是其他单位计算。")]
    )
    app = create_app(
        f"sqlite:///{tmp_path / 'incomplete-customer-price.db'}",
        trial_mode=True,
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        headers, project_id = create_project(client)
        response = client.post(
            f"/projects/{project_id}/chat",
            headers={**headers, **write_headers()},
            json={
                "expected_version": 1,
                "message": "供应商给这个布袋的单价是 0.50。",
            },
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()

    assert response.status_code == 200
    assert "币种" in response.json()["answer"]
    assert "计价单位" in response.json()["answer"]
    assert response.json()["tool_steps"] == []
    assert bom["project_version"] == 1
    assert bom["items"] == []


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
