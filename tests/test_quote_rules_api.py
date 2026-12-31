from copy import deepcopy
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import event, select

from bgsa.server.app import create_app
from bgsa.server.database import QuoteRuleDraft, QuoteRuleState, QuoteRuleVersion


def test_admin_can_preview_publish_and_roll_back_quote_rule_versions(tmp_path):
    app = create_app(
        f"sqlite:///{tmp_path / 'quote-rules.db'}",
        trial_mode=True,
        admin_username="admin",
        admin_initial_password="initial-password-35",
    )

    with TestClient(app) as client:
        admin_headers = _admin_headers(client)
        customer_headers, project = _create_project(client)
        project_version = _add_card(client, customer_headers, project)
        first_quote = _create_quote(client, customer_headers, project["project_id"], project_version)

        state = client.get("/admin/quote-rules", headers=admin_headers).json()
        assert state["current_version"] == "simulated-v1"
        draft = deepcopy(state["draft_rules"])
        draft["base_unit_price_fen"]["card"] *= 2
        invalid_rules = deepcopy(draft)
        invalid_rules["quantity_tiers"][1]["factor"] = "1.10"
        invalid = client.put(
            "/admin/quote-rules/draft",
            headers=admin_headers,
            json={"rules": invalid_rules},
        )
        publish_without_preview = client.post(
            "/admin/quote-rules/publish", headers=admin_headers, json={}
        )

        saved_draft = client.put(
            "/admin/quote-rules/draft",
            headers=admin_headers,
            json={"rules": draft},
        )
        preview = client.post("/admin/quote-rules/preview", headers=admin_headers, json={})
        unchanged_state = client.get("/admin/quote-rules", headers=admin_headers).json()
        changed_after_preview = client.put(
            "/admin/quote-rules/draft",
            headers=admin_headers,
            json={"rules": draft},
        )
        publish_stale_preview = client.post(
            "/admin/quote-rules/publish", headers=admin_headers, json={}
        )
        preview_after_change = client.post(
            "/admin/quote-rules/preview", headers=admin_headers, json={}
        )

        assert invalid.status_code == 422
        assert invalid.json()["detail"]["code"] == "quote_rules_invalid"
        assert saved_draft.status_code == 200
        assert publish_without_preview.status_code == 409
        assert publish_without_preview.json()["detail"]["code"] == "quote_rule_preview_required"
        assert changed_after_preview.status_code == 200
        assert publish_stale_preview.status_code == 409
        assert publish_stale_preview.json()["detail"]["code"] == "quote_rule_preview_required"
        assert unchanged_state["current_version"] == "simulated-v1"
        assert unchanged_state["current_rules"]["base_unit_price_fen"]["card"] == 18
        assert unchanged_state["draft_rules"]["base_unit_price_fen"]["card"] == 36
        assert preview.status_code == 200
        assert preview_after_change.status_code == 200
        preview_row = preview_after_change.json()["previews"][0]
        assert preview_row["current_quote"]["total_fen"] < preview_row["draft_quote"]["total_fen"]

        published = client.post("/admin/quote-rules/publish", headers=admin_headers, json={})
        quote_state_after_publish = client.get(
            f"/projects/{project['project_id']}/quotes", headers=customer_headers
        ).json()
        second_quote = _create_quote(
            client,
            customer_headers,
            project["project_id"],
            quote_state_after_publish["project_version"],
        )
        rollback = client.post(
            "/admin/quote-rules/versions/simulated-v1/rollback",
            headers=admin_headers,
            json={},
        )
        state_after_rollback = client.get("/admin/quote-rules", headers=admin_headers).json()
        quotes_after_rollback = client.get(
            f"/projects/{project['project_id']}/quotes", headers=customer_headers
        ).json()
        third_quote = _create_quote(
            client,
            customer_headers,
            project["project_id"],
            quotes_after_rollback["project_version"],
        )

    assert published.status_code == 201
    assert published.json()["version"] == "simulated-v2"
    assert quote_state_after_publish["current_quote"] is None
    assert quote_state_after_publish["history"][0]["rule_version"] == "simulated-v1"
    assert second_quote["rule_version"] == "simulated-v2"
    assert second_quote["total_fen"] > first_quote["total_fen"]
    assert first_quote["line_items"][0]["base_unit_price_fen"] == 18
    assert second_quote["line_items"][0]["base_unit_price_fen"] == 36
    assert rollback.status_code == 201
    assert rollback.json()["version"] == "simulated-v3"
    assert state_after_rollback["current_rules"]["base_unit_price_fen"]["card"] == 18
    assert [item["version"] for item in state_after_rollback["versions"]] == [
        "simulated-v3",
        "simulated-v2",
        "simulated-v1",
    ]
    assert quotes_after_rollback["current_quote"] is None
    assert third_quote["rule_version"] == "simulated-v3"
    assert third_quote["total_fen"] == first_quote["total_fen"]


def test_quote_rule_write_routes_require_changed_admin_session(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'quote-rule-auth.db'}", trial_mode=True)

    with TestClient(app) as client:
        saved_draft = client.put("/admin/quote-rules/draft", json={"rules": {}})
        preview = client.post("/admin/quote-rules/preview", json={})
        publish = client.post("/admin/quote-rules/publish", json={})
        rollback = client.post("/admin/quote-rules/versions/simulated-v1/rollback", json={})

    assert saved_draft.status_code == 401
    assert preview.status_code == 401
    assert publish.status_code == 401
    assert rollback.status_code == 401


def test_default_quote_rule_seed_is_foreign_key_safe_and_idempotent(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'quote-rule-seed.db'}", trial_mode=True)
    engine = app.state.session_factory.kw["bind"]

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    with TestClient(app):
        pass

    with TestClient(app):
        with app.state.session_factory() as session:
            state = session.get(QuoteRuleState, 1)
            version = session.get(QuoteRuleVersion, "simulated-v1")
            draft = session.get(QuoteRuleDraft, 1)
            version_count = len(session.scalars(select(QuoteRuleVersion.version)).all())

    assert state is not None
    assert state.current_version == "simulated-v1"
    assert version is not None
    assert draft is not None
    assert draft.based_on_version == "simulated-v1"
    assert version_count == 1


def _admin_headers(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/admin/auth/session",
        json={"username": "admin", "password": "initial-password-35"},
    ).json()
    token = login["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    password_change = client.post(
        "/admin/auth/password",
        headers=headers,
        json={
            "current_password": "initial-password-35",
            "new_password": "new-secure-password-35",
        },
    )
    assert password_change.status_code == 204
    return headers


def _create_project(client: TestClient) -> tuple[dict[str, str], dict]:
    session = client.post("/auth/session", json={"nickname": "Milo"}).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    operation_id = str(uuid4())
    step_id = str(uuid4())
    project = client.post(
        "/projects",
        headers={
            **headers,
            "X-Operation-Id": operation_id,
            "Idempotency-Key": step_id,
        },
        json={"name": "Rule version project"},
    )
    assert project.status_code == 201
    return headers, project.json()


def _add_card(client: TestClient, headers: dict[str, str], project: dict) -> int:
    response = client.post(
        f"/projects/{project['project_id']}/components",
        headers={**headers, **_write_headers()},
        json={
            "expected_version": project["version"],
            "category": "card",
            "name": "Character deck",
            "quantity_per_set": 1,
            "specifications": {"size": "standard", "material": "paper", "finish": "matte"},
        },
    )
    assert response.status_code == 201
    return client.get(f"/projects/{project['project_id']}/bom", headers=headers).json()[
        "project_version"
    ]


def _create_quote(
    client: TestClient,
    headers: dict[str, str],
    project_id: str,
    expected_version: int,
):
    response = client.post(
        f"/projects/{project_id}/quotes",
        headers={**headers, **_write_headers()},
        json={"expected_version": expected_version},
    )
    assert response.status_code == 201
    return response.json()


def _write_headers() -> dict[str, str]:
    return {"X-Operation-Id": str(uuid4()), "Idempotency-Key": str(uuid4())}
