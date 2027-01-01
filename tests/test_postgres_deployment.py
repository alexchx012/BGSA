import os
from uuid import uuid4
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select

from bgsa.server.app import create_app
from bgsa.server.database import Base, Subject, TrialPolicy


@pytest.mark.skipif(
    not os.getenv("BGSA_TEST_POSTGRES_URL"),
    reason="Set BGSA_TEST_POSTGRES_URL to run the PostgreSQL deployment check",
)
def test_postgres_authorized_project_and_quote_rule_history_flow():
    database_url = os.environ["BGSA_TEST_POSTGRES_URL"]
    database_name = urlsplit(database_url).path.removeprefix("/").lower()
    if database_name != "test" and not database_name.endswith("_test"):
        pytest.fail("BGSA_TEST_POSTGRES_URL must point to a disposable database ending in '_test'")
    engine = create_engine(database_url)
    existing_tables = inspect(engine).get_table_names()
    engine.dispose()
    if existing_tables:
        pytest.fail("BGSA_TEST_POSTGRES_URL must point to a database without existing tables")
    app = create_app(
        database_url,
        trial_mode=False,
        admin_username="admin",
        admin_initial_password="postgres-check-initial-password",
    )
    try:
        with TestClient(app) as client:
            with app.state.session_factory() as database:
                assert database.scalar(select(Subject.id).limit(1)) is None
                assert database.get(TrialPolicy, 1).enabled is False

            initial_login = client.post(
                "/admin/auth/session",
                json={"username": "admin", "password": "postgres-check-initial-password"},
            )
            assert initial_login.status_code == 200
            admin_headers = {
                "Authorization": f"Bearer {initial_login.json()['access_token']}"
            }
            password_change = client.post(
                "/admin/auth/password",
                headers=admin_headers,
                json={
                    "current_password": "postgres-check-initial-password",
                    "new_password": "postgres-check-new-password",
                },
            )
            assert password_change.status_code == 204

            initial_session = client.post(
                "/auth/session", json={"nickname": "PostgreSQL check"}
            )
            assert initial_session.status_code == 201
            subject_id = initial_session.json()["subject_id"]
            unkeyed_headers = {
                "Authorization": f"Bearer {initial_session.json()['access_token']}"
            }
            denied_project = client.post(
                "/projects",
                headers={
                    **unkeyed_headers,
                    "X-Operation-Id": str(uuid4()),
                    "Idempotency-Key": str(uuid4()),
                },
                json={"name": "Trial must stay closed"},
            )
            assert denied_project.status_code == 403
            assert denied_project.json()["detail"]["code"] == "project_creation_requires_access_key"
            quota = client.patch(
                f"/admin/subjects/{subject_id}",
                headers=admin_headers,
                json={"project_limit": 1},
            )
            assert quota.status_code == 200
            issued_key = client.post(
                f"/admin/subjects/{subject_id}/access-key", headers=admin_headers
            )
            assert issued_key.status_code == 201
            customer_session = client.post(
                "/auth/session",
                json={"nickname": "PostgreSQL check", "access_key": issued_key.json()["access_key"]},
            )
            assert customer_session.status_code == 201
            customer_headers = {
                "Authorization": f"Bearer {customer_session.json()['access_token']}"
            }

            project_operation_id = str(uuid4())
            project = client.post(
                "/projects",
                headers={
                    **customer_headers,
                    "X-Operation-Id": project_operation_id,
                    "Idempotency-Key": str(uuid4()),
                },
                json={"name": "PostgreSQL deployment check"},
            )
            assert project.status_code == 201
            project_id = project.json()["project_id"]
            receipt = client.get(
                f"/operations/{project_operation_id}", headers=customer_headers
            )
            assert receipt.status_code == 200
            assert receipt.json()["status"] == "completed"
            assert receipt.json()["steps"][0]["project_id"] == project_id
            quota_exceeded = client.post(
                "/projects",
                headers={
                    **customer_headers,
                    "X-Operation-Id": str(uuid4()),
                    "Idempotency-Key": str(uuid4()),
                },
                json={"name": "Project quota must be enforced"},
            )
            assert quota_exceeded.status_code == 409
            assert quota_exceeded.json()["detail"]["code"] == "project_limit_reached"
            component = client.post(
                f"/projects/{project_id}/components",
                headers={
                    **customer_headers,
                    "X-Operation-Id": str(uuid4()),
                    "Idempotency-Key": str(uuid4()),
                },
                json={
                    "expected_version": project.json()["version"],
                    "category": "card",
                    "name": "Character deck",
                    "quantity_per_set": 1,
                    "specifications": {"size": "standard", "material": "linen"},
                },
            )
            assert component.status_code == 201
            project_version = client.get(
                f"/projects/{project_id}", headers=customer_headers
            ).json()["version"]
            quote_request = {"expected_version": project_version}

            preview = client.post(
                f"/projects/{project_id}/quotes/preview",
                headers=customer_headers,
                json=quote_request,
            )
            assert preview.status_code == 200
            assert client.get(
                f"/projects/{project_id}/quotes", headers=customer_headers
            ).json()["history"] == []
            first_quote = client.post(
                f"/projects/{project_id}/quotes",
                headers={
                    **customer_headers,
                    "X-Operation-Id": str(uuid4()),
                    "Idempotency-Key": str(uuid4()),
                },
                json=quote_request,
            )
            assert first_quote.status_code == 201

            rule_state = client.get("/admin/quote-rules", headers=admin_headers).json()
            draft_rules = rule_state["draft_rules"]
            draft_rules["base_unit_price_fen"]["card"] += 1
            assert client.put(
                "/admin/quote-rules/draft",
                headers=admin_headers,
                json={"rules": draft_rules},
            ).status_code == 200
            assert client.post(
                "/admin/quote-rules/preview", headers=admin_headers, json={}
            ).status_code == 200
            published = client.post(
                "/admin/quote-rules/publish", headers=admin_headers, json={}
            )
            assert published.status_code == 201

            old_history = client.get(
                f"/projects/{project_id}/quotes", headers=customer_headers
            ).json()
            second_preview = client.post(
                f"/projects/{project_id}/quotes/preview",
                headers=customer_headers,
                json={"expected_version": old_history["project_version"]},
            )
            assert second_preview.status_code == 200
            assert second_preview.json()["total_fen"] > first_quote.json()["total_fen"]
            history_after_preview = client.get(
                f"/projects/{project_id}/quotes", headers=customer_headers
            ).json()["history"]
            assert len(history_after_preview) == 1
            assert history_after_preview[0]["total_fen"] == first_quote.json()["total_fen"]
            second_quote = client.post(
                f"/projects/{project_id}/quotes",
                headers={
                    **customer_headers,
                    "X-Operation-Id": str(uuid4()),
                    "Idempotency-Key": str(uuid4()),
                },
                json={"expected_version": old_history["project_version"]},
            )
            history = client.get(
                f"/projects/{project_id}/quotes", headers=customer_headers
            ).json()["history"]

        assert old_history["current_quote"] is None
        assert old_history["history"][0]["quote_id"] == first_quote.json()["quote_id"]
        assert second_quote.status_code == 201
        assert first_quote.json()["rule_version"] != second_quote.json()["rule_version"]
        assert second_quote.json()["total_fen"] == second_preview.json()["total_fen"]
        assert second_quote.json()["total_fen"] > first_quote.json()["total_fen"]
        assert history[0]["total_fen"] == second_quote.json()["total_fen"]
        assert len(history) == 2
        assert {item["quote_id"] for item in history} == {
            first_quote.json()["quote_id"],
            second_quote.json()["quote_id"],
        }
    finally:
        engine = app.state.session_factory.kw["bind"]
        Base.metadata.drop_all(engine)
