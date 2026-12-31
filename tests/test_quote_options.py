from uuid import uuid4

from fastapi.testclient import TestClient

from bgsa.server.app import create_app


def test_option_preview_preserves_locked_fields_and_apply_is_one_reversible_write(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'quote-options.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project = _create_project(client)
        project_id = project["project_id"]
        component = client.post(
            f"/projects/{project_id}/components",
            headers={**headers, **_write_headers()},
            json={
                "expected_version": project["version"],
                "category": "card",
                "name": "Character cards",
                "quantity_per_set": 40,
                "specifications": {
                    "size": "standard",
                    "material": "linen",
                    "finish": "matte",
                },
            },
        ).json()
        version = client.get(f"/projects/{project_id}", headers=headers).json()["version"]
        preview = client.post(
            f"/projects/{project_id}/quote-options/preview",
            headers=headers,
            json={
                "expected_version": version,
                "budget_total_fen": 1,
                "hard_constraints": {
                    component["entry_id"]: {"size": "standard"},
                },
            },
        )
        unchanged = client.get(f"/projects/{project_id}", headers=headers).json()
        quote_history_before = client.get(
            f"/projects/{project_id}/quotes", headers=headers
        ).json()["history"]

        operation_id = "apply-economy"
        step_id = "apply-option"
        apply_headers = {
            **headers,
            "X-Operation-Id": operation_id,
            "Idempotency-Key": step_id,
        }
        apply_payload = {
            "rule_version": preview.json()["rule_version"],
            "expected_version": version,
            "budget_total_fen": 1,
            "hard_constraints": {
                component["entry_id"]: {"size": "standard"},
            },
            "accept_budget_conflict": False,
        }
        requires_budget_acknowledgement = client.post(
            f"/projects/{project_id}/quote-options/economy/apply",
            headers=apply_headers,
            json=apply_payload,
        )
        accepted_payload = {**apply_payload, "accept_budget_conflict": True}
        applied = client.post(
            f"/projects/{project_id}/quote-options/economy/apply",
            headers=apply_headers,
            json=accepted_payload,
        )
        replay = client.post(
            f"/projects/{project_id}/quote-options/economy/apply",
            headers=apply_headers,
            json=accepted_payload,
        )
        current_project = client.get(f"/projects/{project_id}", headers=headers).json()
        current_bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()
        quote_state = client.get(f"/projects/{project_id}/quotes", headers=headers).json()
        changes = client.get(f"/projects/{project_id}/changes", headers=headers).json()

        undo = client.post(
            f"/projects/{project_id}/changes/{current_project['version']}/undo",
            headers={**headers, **_write_headers()},
            json={"expected_version": current_project["version"]},
        )
        restored_bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()
        quote_state_after_undo = client.get(
            f"/projects/{project_id}/quotes", headers=headers
        ).json()

    assert preview.status_code == 200
    result = preview.json()
    assert [option["level"] for option in result["options"]] == [
        "economy",
        "standard",
        "premium",
    ]
    economy, standard, premium = result["options"]
    assert economy["total_fen"] < standard["total_fen"] < premium["total_fen"]
    assert all(option["budget_conflict"] for option in result["options"])
    assert all(option["budget_message"] for option in result["options"])
    assert "material" in {change["field"] for change in economy["changes"]}
    assert "size" not in {change["field"] for change in economy["changes"]}
    assert economy["difference_reason"]
    assert unchanged["version"] == version
    assert quote_history_before == []

    assert requires_budget_acknowledgement.status_code == 409
    assert (
        requires_budget_acknowledgement.json()["detail"]["code"]
        == "budget_conflict_requires_confirmation"
    )
    assert applied.status_code == 201
    assert applied.json()["level"] == "economy"
    assert replay.status_code == 201
    assert replay.json()["quote_id"] == applied.json()["quote_id"]
    assert current_project["version"] == version + 1
    assert current_bom["items"][0]["specifications"]["size"] == "standard"
    assert current_bom["items"][0]["specifications"]["material"] == "paper"
    assert current_project["content"]["hard_constraints"] == {
        component["entry_id"]: {"size": "standard"}
    }
    assert quote_state["current_quote"]["quote_id"] == applied.json()["quote_id"]
    assert any(change["version"] == version + 1 for change in changes)
    assert undo.status_code == 200
    assert restored_bom["items"][0]["specifications"]["material"] == "linen"
    assert quote_state_after_undo["current_quote"] is None
    assert quote_state_after_undo["history"][0]["quote_id"] == applied.json()["quote_id"]


def test_options_report_blockers_without_writing_or_showing_amounts(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'quote-options-blocked.db'}", trial_mode=True)

    with TestClient(app) as client:
        headers, project = _create_project(client)
        client.post(
            f"/projects/{project['project_id']}/components",
            headers={**headers, **_write_headers()},
            json={
                "expected_version": project["version"],
                "category": "card",
                "name": "Incomplete cards",
                "quantity_per_set": 20,
                "specifications": {},
            },
        ).json()
        version = client.get(f"/projects/{project['project_id']}", headers=headers).json()[
            "version"
        ]
        preview = client.post(
            f"/projects/{project['project_id']}/quote-options/preview",
            headers=headers,
            json={
                "expected_version": version,
            },
        )
        current_project = client.get(
            f"/projects/{project['project_id']}", headers=headers
        ).json()

    assert preview.status_code == 422
    assert preview.json()["detail"]["code"] == "quote_blocked"
    assert [item["field"] for item in preview.json()["detail"]["blocking_fields"]] == [
        "size",
        "material",
    ]
    assert current_project["version"] == version


def test_option_apply_requires_the_rule_version_used_for_preview(tmp_path):
    app = create_app(
        f"sqlite:///{tmp_path / 'quote-options-rule-version.db'}",
        trial_mode=True,
        admin_username="admin",
        admin_initial_password="initial-password-options",
    )

    with TestClient(app) as client:
        headers, project = _create_project(client)
        project_id = project["project_id"]
        component = client.post(
            f"/projects/{project_id}/components",
            headers={**headers, **_write_headers()},
            json={
                "expected_version": project["version"],
                "category": "card",
                "name": "Character cards",
                "quantity_per_set": 40,
                "specifications": {"size": "standard", "material": "linen"},
            },
        ).json()
        version = client.get(f"/projects/{project_id}", headers=headers).json()["version"]
        preview = client.post(
            f"/projects/{project_id}/quote-options/preview",
            headers=headers,
            json={
                "expected_version": version,
                "hard_constraints": {component["entry_id"]: {"size": "standard"}},
            },
        ).json()

        admin_headers = _admin_headers(client)
        current_rules = client.get("/admin/quote-rules", headers=admin_headers).json()
        draft = current_rules["draft_rules"]
        draft["base_unit_price_fen"]["card"] *= 2
        assert client.put(
            "/admin/quote-rules/draft",
            headers=admin_headers,
            json={"rules": draft},
        ).status_code == 200
        assert client.post(
            "/admin/quote-rules/preview", headers=admin_headers, json={}
        ).status_code == 200
        assert client.post(
            "/admin/quote-rules/publish", headers=admin_headers, json={}
        ).status_code == 201

        apply = client.post(
            f"/projects/{project_id}/quote-options/economy/apply",
            headers={**headers, **_write_headers()},
            json={
                "rule_version": preview["rule_version"],
                "expected_version": version,
                "hard_constraints": {component["entry_id"]: {"size": "standard"}},
                "budget_total_fen": None,
                "accept_budget_conflict": False,
            },
        )
        current_project = client.get(f"/projects/{project_id}", headers=headers).json()
        quote_state = client.get(f"/projects/{project_id}/quotes", headers=headers).json()

    assert apply.status_code == 409
    assert apply.json()["detail"] == {
        "code": "quote_rule_version_conflict",
        "expected_rule_version": "simulated-v1",
        "current_rule_version": "simulated-v2",
    }
    assert current_project["version"] == version
    assert quote_state["history"] == []


def _create_project(client: TestClient) -> tuple[dict[str, str], dict]:
    session = client.post("/auth/session", json={"nickname": "Milo"}).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    project = client.post(
        "/projects",
        headers=_write_headers(headers),
        json={"name": "Options", "content": {"brief": ""}},
    ).json()
    return headers, project


def _write_headers(base: dict[str, str] | None = None) -> dict[str, str]:
    return {
        **(base or {}),
        "X-Operation-Id": str(uuid4()),
        "Idempotency-Key": str(uuid4()),
    }


def _admin_headers(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/admin/auth/session",
        json={"username": "admin", "password": "initial-password-options"},
    ).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    password_change = client.post(
        "/admin/auth/password",
        headers=headers,
        json={
            "current_password": "initial-password-options",
            "new_password": "new-secure-password-options",
        },
    )
    assert password_change.status_code == 204
    return headers
