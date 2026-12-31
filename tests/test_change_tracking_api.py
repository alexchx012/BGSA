import sqlite3

from fastapi.testclient import TestClient

from bgsa.server.app import create_app


def create_customer_project(client: TestClient) -> tuple[dict, str, dict]:
    session = client.post("/auth/session", json={"nickname": "Milo"}).json()
    auth_headers = {"Authorization": f"Bearer {session['access_token']}"}
    project = client.post(
        "/projects",
        headers=write_headers(auth_headers, "create-project", "create-project"),
        json={"name": "Clockwork Islands", "content": {"brief": "First draft"}},
    ).json()
    return session, project["project_id"], auth_headers


def write_headers(auth_headers: dict, operation_id: str, step_id: str) -> dict:
    return {
        **auth_headers,
        "X-Operation-Id": operation_id,
        "Idempotency-Key": step_id,
    }


def test_project_creation_replays_the_original_project_and_rejects_changed_body(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'project-create-idempotency.db'}", trial_mode=True)

    with TestClient(app) as client:
        session = client.post("/auth/session", json={"nickname": "Milo"}).json()
        auth_headers = {"Authorization": f"Bearer {session['access_token']}"}
        headers = write_headers(auth_headers, "operation-create", "step-create")
        payload = {"name": "Clockwork Islands", "content": {"brief": "First draft"}}

        first = client.post("/projects", headers=headers, json=payload)
        replay = client.post("/projects", headers=headers, json=payload)
        mismatch = client.post(
            "/projects",
            headers=headers,
            json={"name": "Different project", "content": {"brief": "First draft"}},
        )
        projects = client.get("/projects", headers=auth_headers)

    assert first.status_code == replay.status_code == 201
    assert replay.json() == first.json()
    assert first.json()["version"] == 1
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "idempotency_conflict"
    assert [project["project_id"] for project in projects.json()] == [
        first.json()["project_id"]
    ]


def test_project_edits_record_versions_and_reject_overlapping_stale_writes(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'change-history.db'}", trial_mode=True)

    with TestClient(app) as client:
        _, project_id, auth_headers = create_customer_project(client)
        initial = client.get(f"/projects/{project_id}", headers=auth_headers).json()
        assert initial["version"] == 1

        saved = client.patch(
            f"/projects/{project_id}",
            headers=write_headers(auth_headers, "operation-brief", "step-brief"),
            json={"expected_version": 1, "content": {"brief": "Revised draft"}},
        )
        independent = client.patch(
            f"/projects/{project_id}",
            headers=write_headers(auth_headers, "operation-name", "step-name"),
            json={"expected_version": 1, "name": "New project name"},
        )
        merged = client.patch(
            f"/projects/{project_id}",
            headers=write_headers(auth_headers, "operation-name-merge", "step-name-merge"),
            json={"expected_version": 2, "name": "New project name"},
        )
        conflict = client.patch(
            f"/projects/{project_id}",
            headers=write_headers(auth_headers, "operation-stale", "step-stale"),
            json={"expected_version": 1, "content": {"brief": "Overwrite attempt"}},
        )
        history = client.get(f"/projects/{project_id}/changes", headers=auth_headers)

    assert saved.status_code == 200
    assert saved.json()["version"] == 2
    assert independent.status_code == 409
    assert independent.json()["detail"]["conflict_fields"] == []
    assert merged.status_code == 200
    assert merged.json()["version"] == 3
    assert merged.json()["content"]["brief"] == "Revised draft"
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {
        "code": "project_version_conflict",
        "expected_version": 1,
        "current_version": 3,
        "current_values": {"/content/brief": "Revised draft"},
        "conflict_fields": ["/content/brief"],
    }
    assert [record["version"] for record in history.json()] == [3, 2]
    assert history.json()[1]["changes"] == [
        {
            "path": "/content/brief",
            "before": "First draft",
            "after": "Revised draft",
            "before_exists": True,
            "after_exists": True,
        }
    ]


def test_repeated_step_replays_receipt_and_rejects_changed_request_body(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'idempotency.db'}", trial_mode=True)

    with TestClient(app) as client:
        _, project_id, auth_headers = create_customer_project(client)
        headers = write_headers(auth_headers, "operation-1", "step-1")
        payload = {"expected_version": 1, "name": "Clockwork Islands Revised"}

        first = client.patch(f"/projects/{project_id}", headers=headers, json=payload)
        replay = client.patch(f"/projects/{project_id}", headers=headers, json=payload)
        mismatch = client.patch(
            f"/projects/{project_id}",
            headers=headers,
            json={"expected_version": 1, "name": "Different request"},
        )
        history = client.get(f"/projects/{project_id}/changes", headers=auth_headers)

    assert replay.status_code == first.status_code == 200
    assert replay.json() == first.json()
    assert first.json()["version"] == 2
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "idempotency_conflict"
    assert len(history.json()) == 1


def test_undo_creates_a_reversal_record_without_overwriting_unrelated_changes(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'undo.db'}", trial_mode=True)

    with TestClient(app) as client:
        _, project_id, auth_headers = create_customer_project(client)
        first_change = client.patch(
            f"/projects/{project_id}",
            headers=write_headers(auth_headers, "operation-brief", "step-brief"),
            json={"expected_version": 1, "content": {"brief": "Revised draft"}},
        ).json()
        client.patch(
            f"/projects/{project_id}",
            headers=write_headers(auth_headers, "operation-name", "step-name"),
            json={"expected_version": first_change["version"], "name": "Current name"},
        )
        undone = client.post(
            f"/projects/{project_id}/changes/{first_change['version']}/undo",
            headers=write_headers(auth_headers, "operation-undo", "step-undo"),
            json={"expected_version": 3},
        )
        history = client.get(f"/projects/{project_id}/changes", headers=auth_headers)

    assert undone.status_code == 200
    assert undone.json()["version"] == 4
    assert undone.json()["name"] == "Current name"
    assert undone.json()["content"]["brief"] == "First draft"
    assert history.json()[0]["version"] == 4
    assert history.json()[0]["undo_of"] == first_change["version"]


def test_bom_writes_share_project_version_and_record_changed_component_fields(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'bom-version.db'}", trial_mode=True)

    with TestClient(app) as client:
        _, project_id, auth_headers = create_customer_project(client)
        create_headers = write_headers(auth_headers, "operation-create", "step-create")
        create_payload = {
            "expected_version": 1,
            "category": "card",
            "name": "Main deck",
            "quantity_per_set": 2,
        }
        created = client.post(
            f"/projects/{project_id}/components",
            headers=create_headers,
            json=create_payload,
        )
        replay = client.post(
            f"/projects/{project_id}/components",
            headers=create_headers,
            json=create_payload,
        )
        entry = created.json()
        edited = client.patch(
            f"/projects/{project_id}/components/{entry['entry_id']}",
            headers=write_headers(auth_headers, "operation-edit", "step-edit"),
            json={"expected_version": 2, "name": "Character deck"},
        )
        history = client.get(f"/projects/{project_id}/changes", headers=auth_headers)

    assert created.status_code == 201
    assert replay.status_code == 201
    assert replay.json() == entry
    assert client.get(f"/projects/{project_id}/bom", headers=auth_headers).json()[
        "project_version"
    ] == 3
    assert edited.status_code == 200
    assert history.json()[0]["changes"][0]["path"].endswith(
        f"/items/{entry['entry_id']}/name"
    )
    assert history.json()[0]["changes"][0]["before"] == "Main deck"
    assert history.json()[0]["changes"][0]["after"] == "Character deck"


def test_existing_database_projects_receive_a_version_column_on_startup(tmp_path):
    database_path = tmp_path / "existing-projects.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE projects ("
            "id VARCHAR(36) PRIMARY KEY, subject_id VARCHAR(36) NOT NULL, "
            "name VARCHAR(160) NOT NULL, content JSON NOT NULL, "
            "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"
        )
    app = create_app(f"sqlite:///{database_path}", trial_mode=True)

    with TestClient(app) as client:
        session = client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {session['access_token']}"}
        project = client.post(
            "/projects",
            headers=write_headers(headers, "migrated-project", "migrated-project"),
            json={"name": "Migrated project"},
        )

    assert project.status_code == 201
    assert project.json()["version"] == 1
