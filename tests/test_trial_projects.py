from fastapi.testclient import TestClient

from bgsa.server.app import create_app


def mutation_headers(auth_headers: dict, operation: str) -> dict:
    return {
        **auth_headers,
        "X-Operation-Id": f"operation-{operation}",
        "Idempotency-Key": f"step-{operation}",
    }


def test_trial_subject_can_create_only_one_project(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'trial.db'}")

    with TestClient(app) as client:
        started = client.post("/auth/session", json={"nickname": "Milo"})
        assert started.status_code == 201
        session = started.json()
        assert len(session["access_token"]) >= 32

        headers = {"Authorization": f"Bearer {session['access_token']}"}
        created = client.post(
            "/projects",
            headers=mutation_headers(headers, "trial-first"),
            json={"name": "Clockwork Islands", "content": {"brief": "A cooperative game"}},
        )
        assert created.status_code == 201
        assert created.json()["name"] == "Clockwork Islands"

        rejected = client.post(
            "/projects",
            headers=mutation_headers(headers, "trial-second"),
            json={"name": "Second Game", "content": {}},
        )
        assert rejected.status_code == 409
        assert rejected.json()["detail"]["code"] == "trial_project_limit_reached"

        listed = client.get("/projects", headers=headers)
        assert [project["name"] for project in listed.json()] == ["Clockwork Islands"]


def test_multiple_edits_and_quotes_do_not_consume_another_project_slot(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'project-quota-scope.db'}")

    with TestClient(app) as client:
        started = client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {started['access_token']}"}
        project = client.post(
            "/projects",
            headers=mutation_headers(headers, "quota-project"),
            json={"name": "One game"},
        ).json()
        project_id = project["project_id"]
        edited = client.patch(
            f"/projects/{project_id}",
            headers=mutation_headers(headers, "quota-edit"),
            json={"expected_version": project["version"], "name": "One game revised"},
        )
        added = client.post(
            f"/projects/{project_id}/components",
            headers=mutation_headers(headers, "quota-add-card"),
            json={
                "expected_version": edited.json()["version"],
                "category": "card",
                "name": "Main deck",
                "quantity_per_set": 54,
                "specifications": {"size": "standard", "material": "paper"},
            },
        )
        bom = client.get(f"/projects/{project_id}/bom", headers=headers).json()
        preview = client.post(
            f"/projects/{project_id}/quotes/preview",
            headers=headers,
            json={"expected_version": bom["project_version"]},
        )
        second_project = client.post(
            "/projects",
            headers=mutation_headers(headers, "quota-second-project"),
            json={"name": "Second game"},
        )
        subject = client.get("/me", headers=headers).json()

    assert edited.status_code == 200
    assert added.status_code == 201
    assert preview.status_code == 200
    assert subject["projects_created"] == 1
    assert second_project.status_code == 409
    assert second_project.json()["detail"]["code"] == "trial_project_limit_reached"


def test_projects_reopen_from_server_after_client_restart(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'recovery.db'}"
    first_app = create_app(database_url)

    with TestClient(first_app) as first_client:
        started = first_client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {started['access_token']}"}
        created = first_client.post(
            "/projects",
            headers=mutation_headers(headers, "recovery-create"),
            json={"name": "Clockwork Islands", "content": {"brief": "Two players explore"}},
        ).json()
        first_client.patch(
            f"/projects/{created['project_id']}",
            headers=mutation_headers(headers, "recovery-edit"),
            json={
                "expected_version": created["version"],
                "content": {"brief": "Four players explore an archipelago"},
            },
        )

    restarted_app = create_app(database_url)
    with TestClient(restarted_app) as restarted_client:
        headers = {"Authorization": f"Bearer {started['access_token']}"}
        subject = restarted_client.get("/me", headers=headers)
        projects = restarted_client.get("/projects", headers=headers)
        reopened = restarted_client.get(
            f"/projects/{created['project_id']}", headers=headers
        )

    assert subject.json()["subject_id"] == started["subject_id"]
    assert [project["project_id"] for project in projects.json()] == [created["project_id"]]
    assert reopened.json()["content"] == {"brief": "Four players explore an archipelago"}


def test_same_nickname_does_not_grant_another_subject_access(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'identity.db'}")

    with TestClient(app) as client:
        first = client.post("/auth/session", json={"nickname": "Milo"}).json()
        second = client.post("/auth/session", json={"nickname": "Milo"}).json()
        first_headers = {"Authorization": f"Bearer {first['access_token']}"}
        second_headers = {"Authorization": f"Bearer {second['access_token']}"}

        created = client.post(
            "/projects",
            headers=mutation_headers(first_headers, "private-create"),
            json={"name": "Private project", "content": {"brief": "Private"}},
        ).json()
        second_projects = client.get("/projects", headers=second_headers)
        foreign_project = client.get(
            f"/projects/{created['project_id']}", headers=second_headers
        )

    assert first["subject_id"] != second["subject_id"]
    assert first["access_token"] != second["access_token"]
    assert second_projects.json() == []
    assert foreign_project.status_code == 404


def test_closed_trial_does_not_allow_project_without_a_quota(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'closed-trial.db'}", trial_mode=False)

    with TestClient(app) as client:
        started = client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {started['access_token']}"}
        rejected = client.post(
            "/projects",
            headers=mutation_headers(headers, "closed-trial"),
            json={"name": "Unlicensed project", "content": {}},
        )

    assert rejected.status_code == 403
    assert rejected.json()["detail"]["code"] == "project_creation_requires_access_key"


def test_closing_trial_keeps_existing_projects_readable_and_blocks_free_slot(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'trial-policy-change.db'}"
    trial_app = create_app(database_url)

    with TestClient(trial_app) as trial_client:
        started = trial_client.post("/auth/session", json={"nickname": "Milo"}).json()
        headers = {"Authorization": f"Bearer {started['access_token']}"}
        created = trial_client.post(
            "/projects",
            headers=mutation_headers(headers, "saved-project"),
            json={"name": "Saved project", "content": {"brief": "Still available"}},
        ).json()

    closed_app = create_app(database_url, trial_mode=False)
    with TestClient(closed_app) as closed_client:
        headers = {"Authorization": f"Bearer {started['access_token']}"}
        existing = closed_client.get(f"/projects/{created['project_id']}", headers=headers)
        second_project = closed_client.post(
            "/projects",
            headers=mutation_headers(headers, "no-longer-free"),
            json={"name": "No longer free", "content": {}},
        )

    assert existing.status_code == 200
    assert second_project.status_code == 403
    assert second_project.json()["detail"]["code"] == "project_creation_requires_access_key"
