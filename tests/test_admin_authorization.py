import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from bgsa.server.app import create_app
from bgsa.server.database import AdminAccount, AccessKey, Project, create_session_factory


def project_write_headers(auth_headers: dict, operation: str) -> dict:
    return {
        **auth_headers,
        "X-Operation-Id": f"operation-{operation}",
        "Idempotency-Key": f"step-{operation}",
    }


def create_admin_client(tmp_path, trial_mode=False):
    app = create_app(
        f"sqlite:///{tmp_path / 'admin.db'}",
        trial_mode=trial_mode,
        admin_username="admin",
        admin_initial_password="first-password-123",
    )
    return app, TestClient(app)


def log_in_and_change_initial_password(client):
    response = client.post(
        "/admin/auth/session",
        json={"username": "admin", "password": "first-password-123"},
    )
    assert response.status_code == 200
    login = response.json()
    assert login["must_change_password"] is True
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    blocked = client.get("/admin/subjects", headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "admin_password_change_required"

    changed = client.post(
        "/admin/auth/password",
        headers=headers,
        json={
            "current_password": "first-password-123",
            "new_password": "longer-secure-password-456",
        },
    )
    assert changed.status_code == 204
    return headers


def test_admin_password_is_hashed_and_initial_login_requires_change(tmp_path):
    app, client = create_admin_client(tmp_path)
    with client:
        invalid = client.post(
            "/admin/auth/session",
            json={"username": "admin", "password": "wrong-password"},
        )
        factory = app.state.session_factory
        with factory() as database:
            admin = database.scalar(select(AdminAccount))
            assert admin is not None
            assert admin.password_hash != "first-password-123"
            assert admin.password_hash.startswith("$argon2id$")
            assert admin.must_change_password is True

        headers = log_in_and_change_initial_password(client)
        subjects = client.get("/admin/subjects", headers=headers)
        assert subjects.status_code == 200

        new_login = client.post(
            "/admin/auth/session",
            json={"username": "admin", "password": "longer-secure-password-456"},
        )

    assert invalid.status_code == 401
    assert new_login.status_code == 200
    assert new_login.json()["must_change_password"] is False


def test_admin_can_set_trial_policy_and_project_quota(tmp_path):
    _, client = create_admin_client(tmp_path)
    with client:
        headers = log_in_and_change_initial_password(client)
        subject = client.post("/auth/session", json={"nickname": "Milo"}).json()
        subject_headers = {"Authorization": f"Bearer {subject['access_token']}"}

        policy = client.put(
            "/admin/settings/trial",
            headers=headers,
            json={"enabled": False},
        )
        quota = client.patch(
            f"/admin/subjects/{subject['subject_id']}",
            headers=headers,
            json={"project_limit": 2},
        )
        blocked = client.post(
            "/projects",
            headers=project_write_headers(subject_headers, "blocked-no-key"),
            json={"name": "No access key", "content": {}},
        )

    assert policy.status_code == 200
    assert policy.json() == {"enabled": False}
    assert quota.status_code == 200
    assert quota.json()["project_limit"] == 2
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "project_creation_requires_access_key"


def test_admin_project_status_rejects_a_quote_owned_by_another_project(tmp_path):
    app, client = create_admin_client(tmp_path, trial_mode=True)
    with client:
        admin_headers = log_in_and_change_initial_password(client)
        quote_ids = []
        project_ids = []
        for nickname in ("Milo", "Nora"):
            customer = client.post("/auth/session", json={"nickname": nickname}).json()
            customer_headers = {"Authorization": f"Bearer {customer['access_token']}"}
            project = client.post(
                "/projects",
                headers=project_write_headers(customer_headers, f"project-{nickname}"),
                json={"name": f"{nickname} project"},
            ).json()
            project_id = project["project_id"]
            project_ids.append(project_id)
            component = client.post(
                f"/projects/{project_id}/components",
                headers=project_write_headers(customer_headers, f"component-{nickname}"),
                json={
                    "expected_version": 1,
                    "category": "card",
                    "name": "Main deck",
                    "quantity_per_set": 54,
                    "specifications": {"size": "standard", "material": "paper"},
                },
            )
            assert component.status_code == 201
            quote = client.post(
                f"/projects/{project_id}/quotes",
                headers=project_write_headers(customer_headers, f"quote-{nickname}"),
                json={"expected_version": 2},
            )
            assert quote.status_code == 201
            quote_ids.append(quote.json()["quote_id"])

        with app.state.session_factory() as session:
            project = session.get(Project, project_ids[0])
            project.content = {**project.content, "current_quote_id": quote_ids[1]}
            session.commit()

        response = client.get("/admin/projects", headers=admin_headers)

    assert response.status_code == 200
    summaries = {item["project_id"]: item for item in response.json()}
    assert summaries[project_ids[0]]["quote_status"] == "outdated"
    assert summaries[project_ids[0]]["quote_total_fen"] is None
    assert summaries[project_ids[1]]["quote_status"] == "current"


def test_key_cleartext_is_one_time_and_rotation_preserves_existing_project_access(tmp_path):
    app, client = create_admin_client(tmp_path)
    with client:
        admin_headers = log_in_and_change_initial_password(client)
        subject = client.post("/auth/session", json={"nickname": "Milo"}).json()
        subject_id = subject["subject_id"]
        subject_headers = {"Authorization": f"Bearer {subject['access_token']}"}

        client.put(
            "/admin/settings/trial", headers=admin_headers, json={"enabled": False}
        )
        client.patch(
            f"/admin/subjects/{subject_id}",
            headers=admin_headers,
            json={"project_limit": 3},
        )
        issued = client.post(
            f"/admin/subjects/{subject_id}/access-key", headers=admin_headers
        )
        assert issued.status_code == 201
        key = issued.json()["access_key"]
        assert key

        with app.state.session_factory() as database:
            stored_key = database.scalar(select(AccessKey))
            assert stored_key.key_hash != key

        by_key = client.post(
            "/auth/session", json={"nickname": "Milo", "access_key": key}
        )
        keyed_headers = {"Authorization": f"Bearer {by_key.json()['access_token']}"}
        project = client.post(
            "/projects",
            headers=project_write_headers(keyed_headers, "saved-project"),
            json={"name": "Saved project", "content": {"brief": "Keep this"}},
        ).json()

        rotated = client.post(
            f"/admin/subjects/{subject_id}/access-key/rotate", headers=admin_headers
        )
        stale_create = client.post(
            "/projects",
            headers=project_write_headers(keyed_headers, "stale-key-project"),
            json={"name": "Rejected project", "content": {}},
        )
        existing_read = client.get(
            f"/projects/{project['project_id']}", headers=keyed_headers
        )
        replacement_session = client.post(
            "/auth/session", json={"access_key": rotated.json()["access_key"]}
        )
        replacement_project = client.post(
            "/projects",
            headers=project_write_headers(
                {"Authorization": f"Bearer {replacement_session.json()['access_token']}"},
                "replacement-project",
            ),
            json={"name": "Authorized after rotation", "content": {}},
        )
        listed = client.get("/admin/subjects", headers=admin_headers)

    assert rotated.status_code == 201
    assert rotated.json()["access_key"] != key
    assert stale_create.status_code == 403
    assert stale_create.json()["detail"]["code"] == "access_key_not_authorized"
    assert existing_read.status_code == 200
    assert existing_read.json()["content"] == {"brief": "Keep this"}
    assert replacement_project.status_code == 201
    assert key not in listed.text
    assert rotated.json()["access_key"] not in listed.text


@pytest.mark.parametrize("key_status", ["paused", "revoked"])
def test_key_status_blocks_new_projects_but_keeps_existing_projects_readable(tmp_path, key_status):
    _, client = create_admin_client(tmp_path)
    with client:
        admin_headers = log_in_and_change_initial_password(client)
        client.put(
            "/admin/settings/trial", headers=admin_headers, json={"enabled": False}
        )
        subject = client.post("/auth/session", json={"nickname": "Milo"}).json()
        subject_id = subject["subject_id"]
        client.patch(
            f"/admin/subjects/{subject_id}",
            headers=admin_headers,
            json={"project_limit": 2},
        )
        key = client.post(
            f"/admin/subjects/{subject_id}/access-key", headers=admin_headers
        ).json()["access_key"]
        session = client.post(
            "/auth/session", json={"nickname": "Milo", "access_key": key}
        ).json()
        customer_headers = {"Authorization": f"Bearer {session['access_token']}"}
        project = client.post(
            "/projects",
            headers=project_write_headers(customer_headers, "saved-project"),
            json={"name": "Saved", "content": {}},
        ).json()

        paused = client.patch(
            f"/admin/subjects/{subject_id}/access-key",
            headers=admin_headers,
            json={"status": key_status},
        )
        blocked = client.post(
            "/projects",
            headers=project_write_headers(customer_headers, "blocked-project"),
            json={"name": "Blocked", "content": {}},
        )
        readable = client.get(f"/projects/{project['project_id']}", headers=customer_headers)
        rejected_login = client.post("/auth/session", json={"access_key": key})
        reactivated = None
        if key_status == "revoked":
            reactivated = client.patch(
                f"/admin/subjects/{subject_id}/access-key",
                headers=admin_headers,
                json={"status": "active"},
            )

    assert paused.status_code == 200
    assert paused.json()["status"] == key_status
    assert blocked.status_code == 403
    assert rejected_login.status_code == 403
    assert readable.status_code == 200
    if key_status == "revoked":
        assert reactivated.status_code == 409
        assert reactivated.json()["detail"]["code"] == "access_key_revoked_must_rotate"


def test_banning_subject_revokes_sessions_and_preserves_project_data(tmp_path):
    _, client = create_admin_client(tmp_path, trial_mode=True)
    with client:
        admin_headers = log_in_and_change_initial_password(client)
        subject = client.post("/auth/session", json={"nickname": "Milo"}).json()
        subject_id = subject["subject_id"]
        key = client.post(
            f"/admin/subjects/{subject_id}/access-key", headers=admin_headers
        ).json()["access_key"]
        customer_session = client.post("/auth/session", json={"access_key": key}).json()
        customer_headers = {"Authorization": f"Bearer {customer_session['access_token']}"}
        project = client.post(
            "/projects",
            headers=project_write_headers(customer_headers, "retained-project"),
            json={"name": "Retained project", "content": {"brief": "Preserved"}},
        ).json()

        banned = client.patch(
            f"/admin/subjects/{subject_id}",
            headers=admin_headers,
            json={"status": "banned"},
        )
        subject_read = client.get("/me", headers=customer_headers)
        project_read = client.get(
            f"/projects/{project['project_id']}", headers=customer_headers
        )
        new_session = client.post("/auth/session", json={"access_key": key})
        listed = client.get("/admin/projects", headers=admin_headers)
        client.patch(
            f"/admin/subjects/{subject_id}",
            headers=admin_headers,
            json={"status": "active"},
        )
        restored_session = client.post("/auth/session", json={"access_key": key}).json()
        restored_project = client.get(
            f"/projects/{project['project_id']}",
            headers={"Authorization": f"Bearer {restored_session['access_token']}"},
        )

    assert banned.status_code == 200
    assert banned.json()["status"] == "banned"
    assert subject_read.status_code == 401
    assert subject_read.json()["detail"]["code"] == "subject_session_revoked"
    assert project_read.status_code == 401
    assert project_read.json()["detail"]["code"] == "subject_session_revoked"
    assert new_session.status_code == 403
    assert new_session.json()["detail"]["code"] == "subject_banned"
    assert listed.status_code == 200
    assert listed.json()[0]["project_id"] == project["project_id"]
    assert restored_project.status_code == 200
    assert restored_project.json()["content"] == {"brief": "Preserved"}
    assert "Retained project" not in listed.text


def test_admin_routes_reject_anonymous_and_customer_sessions(tmp_path):
    _, client = create_admin_client(tmp_path)
    with client:
        anonymous = client.get("/admin/subjects")
        customer = client.post("/auth/session", json={"nickname": "Milo"}).json()
        customer_headers = {"Authorization": f"Bearer {customer['access_token']}"}
        rejected = client.get("/admin/subjects", headers=customer_headers)

    assert anonymous.status_code == 401
    assert rejected.status_code == 401
