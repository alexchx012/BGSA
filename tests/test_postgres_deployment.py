import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from bgsa.server.app import create_app


@pytest.mark.skipif(
    not os.getenv("BGSA_TEST_POSTGRES_URL"),
    reason="Set BGSA_TEST_POSTGRES_URL to run the PostgreSQL deployment check",
)
def test_postgres_customer_project_and_quote_flow():
    app = create_app(os.environ["BGSA_TEST_POSTGRES_URL"], trial_mode=True)

    with TestClient(app) as client:
        session = client.post("/auth/session", json={"nickname": "PostgreSQL check"})
        assert session.status_code == 201
        customer_headers = {"Authorization": f"Bearer {session.json()['access_token']}"}

        project = client.post(
            "/projects",
            headers={
                **customer_headers,
                "X-Operation-Id": str(uuid4()),
                "Idempotency-Key": str(uuid4()),
            },
            json={"name": "PostgreSQL deployment check"},
        )
        assert project.status_code == 201
        project_id = project.json()["project_id"]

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
        project_version = client.get(f"/projects/{project_id}", headers=customer_headers).json()[
            "version"
        ]

        preview = client.post(
            f"/projects/{project_id}/quotes/preview",
            headers=customer_headers,
            json={"expected_version": project_version},
        )
        assert preview.status_code == 200
        assert client.get(f"/projects/{project_id}/quotes", headers=customer_headers).json()[
            "history"
        ] == []

        quote = client.post(
            f"/projects/{project_id}/quotes",
            headers={
                **customer_headers,
                "X-Operation-Id": str(uuid4()),
                "Idempotency-Key": str(uuid4()),
            },
            json={"expected_version": project_version},
        )
        history = client.get(f"/projects/{project_id}/quotes", headers=customer_headers).json()

    assert quote.status_code == 201
    assert len(history["history"]) == 1
    assert history["history"][0]["quote_id"] == quote.json()["quote_id"]
