import hashlib
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import func, select

from bgsa.server.app import create_app
from bgsa.server.database import (
    AccessKey,
    AdminDiagnostic,
    ConfigurationChange,
    ConversationMessage,
    CustomerSession,
    OperationReceipt,
    Project,
    Quote,
    Subject,
    SubjectAccess,
    utc_now,
)


def test_admin_diagnostics_are_allowlisted_and_expire_without_deleting_receipts(tmp_path):
    model = PrivacyModel()
    app = create_app(
        f"sqlite:///{tmp_path / 'diagnostics.db'}",
        trial_mode=True,
        admin_username="admin",
        admin_initial_password="initial-password-37",
        chat_model_factory=lambda: model,
    )

    with TestClient(app) as client:
        admin_headers = changed_admin_headers(client)
        customer, project = create_project(client, "private-project")
        response = client.post(
            f"/projects/{project['project_id']}/chat",
            headers={**customer, **write_headers("private-operation", "private-step")},
            json={
                "expected_version": 1,
                "message": "PRIVATE_CUSTOMER_PROMPT marker 1e40f986",
            },
        )
        assert response.status_code == 200
        assistant_reply = response.json()["answer"]
        assert response.json()["tool_steps"][0]["status"] == "committed"

        factory = app.state.session_factory
        expired_id = "expired-diagnostic"
        with factory() as session:
            session.add(
                AdminDiagnostic(
                    id=expired_id,
                    subject_id=project["subject_id"],
                    project_id=project["project_id"],
                    operation_id="expired-operation",
                    step_id="expired-step",
                    model_name="deepseek-flash",
                    tool_name="add_component",
                    step_status="committed",
                    project_version=2,
                    round_number=1,
                    elapsed_ms=11,
                    error_code=None,
                    created_at=utc_now() - timedelta(days=8),
                )
            )
            receipts_before = session.scalar(select(func.count()).select_from(OperationReceipt))
            session.commit()

        diagnostics = client.get("/admin/diagnostics", headers=admin_headers)
        project_summaries = client.get("/admin/projects", headers=admin_headers)

        with factory() as session:
            receipts_after = session.scalar(select(func.count()).select_from(OperationReceipt))
            expired = session.get(AdminDiagnostic, expired_id)

    assert diagnostics.status_code == 200
    assert len(diagnostics.json()) == 1
    diagnostic = diagnostics.json()[0]
    assert diagnostic["tool_name"] == "add_component"
    assert diagnostic["step_status"] == "committed"
    assert diagnostic["round_number"] == 1
    assert diagnostic["project_version"] == 2
    assert receipts_after == receipts_before
    assert expired is None
    assert "PRIVATE_CUSTOMER_PROMPT" not in diagnostics.text
    assert "PRIVATE_COMPONENT_NAME" not in diagnostics.text
    assert "PRIVATE_TOOL_ARGUMENT" not in diagnostics.text
    assert assistant_reply
    assert assistant_reply not in diagnostics.text
    assert project_summaries.status_code == 200
    summary = project_summaries.json()[0]
    assert summary["project_id"] == project["project_id"]
    assert "name" not in summary
    assert "content" not in summary


def test_admin_deletes_one_project_or_subject_with_related_records_in_one_scope(tmp_path):
    app = create_app(
        f"sqlite:///{tmp_path / 'controlled-deletion.db'}",
        trial_mode=True,
        admin_username="admin",
        admin_initial_password="initial-password-37",
    )

    with TestClient(app) as client:
        admin_headers = changed_admin_headers(client)
        project_owner_headers, project_owner = create_project(client, "project-owner")
        subject_owner_headers, subject_owner_project = create_project(client, "subject-owner")
        seed_related_records(app, project_owner, project_owner_headers)
        seed_related_records(app, subject_owner_project, subject_owner_headers)

        project_delete = client.delete(
            f"/admin/projects/{project_owner['project_id']}", headers=admin_headers
        )
        subject_delete = client.delete(
            f"/admin/subjects/{subject_owner_project['subject_id']}", headers=admin_headers
        )

        with app.state.session_factory() as session:
            project_owner_still_exists = session.get(Subject, project_owner["subject_id"])
            project_gone = session.get(Project, project_owner["project_id"])
            subject_gone = session.get(Subject, subject_owner_project["subject_id"])
            subject_project_gone = session.get(Project, subject_owner_project["project_id"])
            dependent_counts = {
                ConversationMessage: session.scalar(
                    select(func.count()).select_from(ConversationMessage).where(
                        ConversationMessage.project_id == subject_owner_project["project_id"]
                    )
                ),
                Quote: session.scalar(
                    select(func.count()).select_from(Quote).where(
                        Quote.project_id == subject_owner_project["project_id"]
                    )
                ),
                ConfigurationChange: session.scalar(
                    select(func.count()).select_from(ConfigurationChange).where(
                        ConfigurationChange.project_id == subject_owner_project["project_id"]
                    )
                ),
                OperationReceipt: session.scalar(
                    select(func.count()).select_from(OperationReceipt).where(
                        OperationReceipt.subject_id == subject_owner_project["subject_id"]
                    )
                ),
                AdminDiagnostic: session.scalar(
                    select(func.count()).select_from(AdminDiagnostic).where(
                        AdminDiagnostic.subject_id == subject_owner_project["subject_id"]
                    )
                ),
                CustomerSession: session.scalar(
                    select(func.count()).select_from(CustomerSession).where(
                        CustomerSession.subject_id == subject_owner_project["subject_id"]
                    )
                ),
                AccessKey: session.scalar(
                    select(func.count()).select_from(AccessKey).where(
                        AccessKey.subject_id == subject_owner_project["subject_id"]
                    )
                ),
                SubjectAccess: session.scalar(
                    select(func.count()).select_from(SubjectAccess).where(
                        SubjectAccess.subject_id == subject_owner_project["subject_id"]
                    )
                ),
            }

    assert project_delete.status_code == 204
    assert subject_delete.status_code == 204
    assert project_owner_still_exists is not None
    assert project_gone is None
    assert subject_gone is None
    assert subject_project_gone is None
    assert all(count == 0 for count in dependent_counts.values())


def changed_admin_headers(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/admin/auth/session",
        json={"username": "admin", "password": "initial-password-37"},
    ).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    changed = client.post(
        "/admin/auth/password",
        headers=headers,
        json={
            "current_password": "initial-password-37",
            "new_password": "changed-password-37-secure",
        },
    )
    assert changed.status_code == 204
    return headers


def create_project(client: TestClient, operation: str) -> tuple[dict[str, str], dict]:
    login = client.post("/auth/session", json={"nickname": "Milo"}).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    project = client.post(
        "/projects",
        headers={
            **headers,
            "X-Operation-Id": f"project-op-{operation}",
            "Idempotency-Key": f"project-step-{operation}",
        },
        json={"name": "Private project"},
    )
    assert project.status_code == 201
    project_data = project.json()
    project_data["subject_id"] = login["subject_id"]
    return headers, project_data


def seed_related_records(app, project: dict, headers: dict[str, str]) -> None:
    session_result = app.state.session_factory
    project_id = project["project_id"]
    subject_id = project["subject_id"]
    with session_result() as session:
        session.add(
            ConversationMessage(
                id=str(uuid4()),
                project_id=project_id,
                operation_id=f"chat-{project_id}",
                step_id=f"message-{project_id}",
                role="user",
                content="private conversation",
                created_at=utc_now(),
            )
        )
        session.add(
            Quote(
                id=str(uuid4()),
                project_id=project_id,
                project_version=1,
                rule_version="simulated-v1",
                currency="CNY",
                total_fen=100,
                per_set_fen=100,
                input_snapshot={"production_set_count": 1, "items": []},
                line_items=[],
                created_at=utc_now(),
            )
        )
        session.add(
            ConfigurationChange(
                id=str(uuid4()),
                project_id=project_id,
                version=2,
                operation_id=f"change-{project_id}",
                step_id=f"step-{project_id}",
                changes=[],
                undo_of=None,
                created_at=utc_now(),
            )
        )
        session.add(
            OperationReceipt(
                id=str(uuid4()),
                subject_id=subject_id,
                project_id=project_id,
                operation_id=f"receipt-{project_id}",
                step_id=f"step-{project_id}",
                request_hash="a" * 64,
                status_code=200,
                response={"private": "response"},
                created_at=utc_now(),
            )
        )
        session.add(
            AdminDiagnostic(
                id=str(uuid4()),
                subject_id=subject_id,
                project_id=project_id,
                operation_id=f"diagnostic-{project_id}",
                step_id=f"step-{project_id}",
                model_name="deepseek-flash",
                tool_name="add_component",
                step_status="committed",
                project_version=1,
                round_number=1,
                elapsed_ms=12,
                error_code=None,
                created_at=utc_now(),
            )
        )
        access_key_id = str(uuid4())
        access_key_token = f"privacy-key-{project_id}"
        session.add(
            AccessKey(
                id=access_key_id,
                subject_id=subject_id,
                key_hash=hashlib.sha256(access_key_token.encode("utf-8")).hexdigest(),
                status="active",
                generation=1,
                created_at=utc_now(),
            )
        )
        session.flush()
        session.add(
            CustomerSession(
                id=str(uuid4()),
                subject_id=subject_id,
                credential_hash=hashlib.sha256(
                    f"session-{project_id}".encode("utf-8")
                ).hexdigest(),
                access_key_id=access_key_id,
                access_key_generation=1,
                revoked=False,
                created_at=utc_now(),
            )
        )
        session.commit()


class PrivacyModel:
    def __init__(self):
        self.calls = 0

    def bind_tools(self, tools, tool_choice, parallel_tool_calls):
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_component",
                        "args": {
                            "category": "card",
                            "name": "PRIVATE_COMPONENT_NAME",
                            "quantity_per_set": 12,
                            "specifications": {"size": "standard", "material": "paper"},
                            "unpriced_attributes": {"private": "PRIVATE_TOOL_ARGUMENT"},
                            "field_sources": {
                                "category": "explicit", "name": "explicit",
                                "quantity_per_set": "explicit",
                                "specifications.size": "explicit",
                                "specifications.material": "explicit",
                                "unpriced_attributes.private": "explicit",
                            },
                        },
                        "id": "private-add-card",
                    }
                ],
            )
        return AIMessage(content='{"version":1,"type":"committed"}')


def write_headers(operation_id: str, step_id: str) -> dict[str, str]:
    return {"X-Operation-Id": operation_id, "Idempotency-Key": step_id}
