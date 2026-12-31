import hashlib
import os
import secrets
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pwdlib import PasswordHash
from pwdlib.exceptions import PwdlibError
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from bgsa.server.database import (
    AccessKey,
    AdminAccount,
    AdminSession,
    CustomerSession,
    Project,
    Subject,
    SubjectAccess,
    TrialPolicy,
    create_session_factory,
    get_session,
    initialize_schema,
    utc_now,
)
from bgsa.server.bom import (
    ComponentInput,
    ComponentPatch,
    ProductionSetUpdate,
    normalized_component,
    normalized_component_patch,
)


bearer_scheme = HTTPBearer(auto_error=False)
password_hash = PasswordHash.recommended()


class SessionStart(BaseModel):
    nickname: str | None = Field(default=None, min_length=1, max_length=64)
    access_key: str | None = Field(default=None, min_length=32, max_length=128)


class SessionStarted(BaseModel):
    subject_id: str
    nickname: str
    access_token: str


class SubjectView(BaseModel):
    subject_id: str
    nickname: str
    project_limit: int
    projects_created: int


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    content: dict[str, Any] = Field(default_factory=dict)


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=160)
    content: dict[str, Any] | None = None


class ProjectSummary(BaseModel):
    project_id: str
    name: str
    created_at: str
    updated_at: str


class ProjectView(ProjectSummary):
    content: dict[str, Any]


class AdminLogin(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class AdminLoginResult(BaseModel):
    access_token: str
    must_change_password: bool


class AdminPasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class TrialPolicyUpdate(BaseModel):
    enabled: bool


class SubjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_limit: int | None = Field(default=None, ge=0, le=100_000)
    status: Literal["active", "banned"] | None = None


class AccessKeyStatusUpdate(BaseModel):
    status: Literal["active", "paused", "revoked"]


class AdminAccessKeySummary(BaseModel):
    key_id: str
    status: str


class AdminSubjectSummary(BaseModel):
    subject_id: str
    project_limit: int
    projects_created: int
    status: str
    created_at: str
    access_key: AdminAccessKeySummary | None


class AdminProjectSummary(BaseModel):
    project_id: str
    subject_id: str
    created_at: str
    updated_at: str


class TrialPolicyView(BaseModel):
    enabled: bool


class AccessKeyIssued(BaseModel):
    key_id: str
    access_key: str
    status: str


class AccessKeyView(BaseModel):
    key_id: str
    status: str


@dataclass(frozen=True)
class CustomerPrincipal:
    subject: Subject
    session: CustomerSession | None


def credential_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def subject_status(session: Session, subject_id: str) -> str:
    record = session.get(SubjectAccess, subject_id)
    return record.status if record is not None else "active"


def create_app(
    database_url: str | None = None,
    trial_mode: bool | None = None,
    project_limit: int | None = None,
    session_factory: sessionmaker[Session] | None = None,
    admin_username: str | None = None,
    admin_initial_password: str | None = None,
) -> FastAPI:
    configured_trial_mode = trial_mode
    if configured_trial_mode is None:
        configured_trial_mode = os.getenv("BGSA_TRIAL_MODE", "true").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if project_limit is None:
        project_limit = 1 if configured_trial_mode else 0

    bootstrap_username = admin_username or os.getenv("BGSA_ADMIN_USERNAME")
    bootstrap_password = admin_initial_password or os.getenv("BGSA_ADMIN_INITIAL_PASSWORD")

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        initialize_schema(application.state.session_factory)
        with application.state.session_factory() as session:
            policy = session.get(TrialPolicy, 1)
            if policy is None:
                policy = TrialPolicy(id=1, enabled=configured_trial_mode)
                session.add(policy)
            elif trial_mode is not None:
                policy.enabled = configured_trial_mode
            if bootstrap_username and bootstrap_password:
                admin = session.scalar(
                    select(AdminAccount).where(AdminAccount.username == bootstrap_username)
                )
                if admin is None:
                    session.add(
                        AdminAccount(
                            id=str(uuid4()),
                            username=bootstrap_username,
                            password_hash=password_hash.hash(bootstrap_password),
                            must_change_password=True,
                        )
                    )
            session.commit()
            application.state.trial_mode = policy.enabled
        yield

    app = FastAPI(
        title="BGSA Customer Project Service",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.session_factory = session_factory or create_session_factory(
        database_url or os.getenv("BGSA_DATABASE_URL", "sqlite:///./bgsa.db")
    )
    app.state.trial_mode = configured_trial_mode
    app.state.project_limit = max(0, project_limit)

    def session_dependency(request: Request):
        yield from get_session(request.app.state.session_factory)

    def current_customer(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
        session: Session = Depends(session_dependency),
    ) -> CustomerPrincipal:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "subject_credential_required"},
                headers={"WWW-Authenticate": "Bearer"},
            )

        token_hash = credential_hash(credentials.credentials)
        customer_session = session.scalar(
            select(CustomerSession).where(CustomerSession.credential_hash == token_hash)
        )
        if customer_session is not None:
            subject = session.get(Subject, customer_session.subject_id)
            if customer_session.revoked or subject is None:
                raise revoked_subject_session()
        else:
            subject = session.scalar(
                select(Subject).where(Subject.credential_hash == token_hash)
            )
            if subject is None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"code": "subject_credential_invalid"},
                    headers={"WWW-Authenticate": "Bearer"},
                )

        if subject_status(session, subject.id) == "banned":
            raise revoked_subject_session()
        return CustomerPrincipal(subject=subject, session=customer_session)

    def current_subject(
        customer: CustomerPrincipal = Depends(current_customer),
    ) -> Subject:
        return customer.subject

    def current_admin(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
        session: Session = Depends(session_dependency),
    ) -> tuple[AdminAccount, AdminSession]:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise admin_authentication_required()
        token_hash = credential_hash(credentials.credentials)
        admin_session = session.scalar(
            select(AdminSession).where(AdminSession.credential_hash == token_hash)
        )
        now = utc_now()
        if (
            admin_session is None
            or admin_session.revoked
            or normalize_datetime(admin_session.expires_at) <= now
        ):
            raise admin_authentication_required()
        admin = session.get(AdminAccount, admin_session.admin_id)
        if admin is None:
            raise admin_authentication_required()
        return admin, admin_session

    def changed_admin(
        current: tuple[AdminAccount, AdminSession] = Depends(current_admin),
    ) -> tuple[AdminAccount, AdminSession]:
        admin, _ = current
        if admin.must_change_password:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "admin_password_change_required"},
            )
        return current

    @app.post("/auth/session", response_model=SessionStarted, status_code=status.HTTP_201_CREATED)
    def start_session(payload: SessionStart, session: Session = Depends(session_dependency)):
        if payload.access_key:
            access_key = session.scalar(
                select(AccessKey).where(AccessKey.key_hash == credential_hash(payload.access_key))
            )
            if access_key is None or access_key.status != "active":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "access_key_not_authorized"},
                )
            subject = session.get(Subject, access_key.subject_id)
            if subject is None or subject_status(session, subject.id) == "banned":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "subject_banned"},
                )
            return issue_customer_session(session, subject, access_key)

        nickname = payload.nickname.strip() if payload.nickname else ""
        if not nickname:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "nickname_required"},
            )

        token = secrets.token_urlsafe(32)
        token_hash = credential_hash(token)
        subject = Subject(
            id=str(uuid4()),
            nickname=nickname,
            credential_hash=token_hash,
            project_limit=app.state.project_limit,
            projects_created=0,
            created_at=utc_now(),
        )
        session.add(subject)
        session.add(
            CustomerSession(
                id=str(uuid4()),
                subject_id=subject.id,
                credential_hash=token_hash,
                created_at=utc_now(),
                revoked=False,
            )
        )
        session.commit()
        return SessionStarted(subject_id=subject.id, nickname=subject.nickname, access_token=token)

    @app.get("/me", response_model=SubjectView)
    def read_subject(subject: Subject = Depends(current_subject)):
        return SubjectView(
            subject_id=subject.id,
            nickname=subject.nickname,
            project_limit=subject.project_limit,
            projects_created=subject.projects_created,
        )

    @app.post("/projects", response_model=ProjectView, status_code=status.HTTP_201_CREATED)
    def create_project(
        payload: ProjectCreate,
        request: Request,
        customer: CustomerPrincipal = Depends(current_customer),
        session: Session = Depends(session_dependency),
    ):
        if "bom" in payload.content:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "bom_requires_component_endpoint"},
            )
        subject = customer.subject
        if customer.session is not None and customer.session.access_key_id is not None:
            access_key = session.get(AccessKey, customer.session.access_key_id)
            if (
                access_key is None
                or access_key.status != "active"
                or access_key.generation != customer.session.access_key_generation
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "access_key_not_authorized"},
                )
            authorized_limit = subject.project_limit
        else:
            policy = session.get(TrialPolicy, 1)
            trial_enabled = policy.enabled if policy is not None else request.app.state.trial_mode
            if not trial_enabled:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "project_creation_requires_access_key"},
                )
            authorized_limit = 1

        claim = session.execute(
            update(Subject)
            .where(
                Subject.id == subject.id,
                Subject.projects_created < authorized_limit,
            )
            .values(projects_created=Subject.projects_created + 1)
        )
        if claim.rowcount != 1:
            session.rollback()
            error_code = (
                "trial_project_limit_reached"
                if customer.session is None or customer.session.access_key_id is None
                else "project_limit_reached"
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": error_code},
            )

        now = utc_now()
        project = Project(
            id=str(uuid4()),
            subject_id=subject.id,
            name=payload.name.strip(),
            content=payload.content,
            created_at=now,
            updated_at=now,
        )
        if not project.name:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "project_name_required"},
            )
        session.add(project)
        session.commit()
        return project_view(project)

    @app.get("/projects", response_model=list[ProjectSummary])
    def list_projects(
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        projects = session.scalars(
            select(Project)
            .where(Project.subject_id == subject.id)
            .order_by(Project.updated_at.desc(), Project.created_at.desc())
        )
        return [project_summary(project) for project in projects]

    @app.get("/projects/{project_id}", response_model=ProjectView)
    def read_project(
        project_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        return project_view(project)

    @app.patch("/projects/{project_id}", response_model=ProjectView)
    def update_project(
        project_id: str,
        payload: ProjectUpdate,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "project_update_required"},
            )
        project = owned_project(session, subject.id, project_id)
        if "name" in changes:
            name = changes["name"].strip()
            if not name:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "project_name_required"},
                )
            project.name = name
        if "content" in changes:
            if changes["content"] is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "project_content_required"},
                )
            existing_content = project.content if isinstance(project.content, dict) else {}
            submitted_bom = changes["content"].get("bom")
            if (
                "bom" in changes["content"]
                and submitted_bom != existing_content.get("bom")
            ):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "bom_requires_component_endpoint"},
                )
            content = dict(changes["content"])
            if "bom" in existing_content:
                content["bom"] = existing_content["bom"]
            project.content = content
        project.updated_at = utc_now()
        session.commit()
        session.refresh(project)
        return project_view(project)

    @app.get("/projects/{project_id}/bom")
    def read_bom(
        project_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        return project_bom(project)

    @app.patch("/projects/{project_id}/bom")
    def update_bom(
        project_id: str,
        payload: ProductionSetUpdate,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        bom = project_bom(project)
        bom["production_set_count"] = payload.production_set_count
        for item in bom["items"]:
            item["total_quantity"] = payload.production_set_count * item["quantity_per_set"]
        save_project_bom(project, bom)
        session.commit()
        session.refresh(project)
        return project_bom(project)

    @app.post("/projects/{project_id}/components", status_code=status.HTTP_201_CREATED)
    def create_component(
        project_id: str,
        payload: ComponentInput,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        bom = project_bom(project)
        try:
            item = normalized_component(payload, bom["production_set_count"])
        except ValidationError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "invalid_component_specification"},
            ) from error
        item["entry_id"] = str(uuid4())
        bom["items"].append(item)
        save_project_bom(project, bom)
        session.commit()
        session.refresh(project)
        return item

    @app.patch("/projects/{project_id}/components/{entry_id}")
    def update_component(
        project_id: str,
        entry_id: str,
        payload: ComponentPatch,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        bom = project_bom(project)
        for index, item in enumerate(bom["items"]):
            if item["entry_id"] == entry_id:
                changes = payload.model_dump(exclude_unset=True)
                if not changes or any(value is None for value in changes.values()):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={"code": "component_update_required"},
                    )
                try:
                    updated = normalized_component_patch(
                        item, changes, bom["production_set_count"]
                    )
                except ValidationError as error:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={"code": "invalid_component_specification"},
                    ) from error
                bom["items"][index] = updated
                save_project_bom(project, bom)
                session.commit()
                session.refresh(project)
                return updated
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "component_not_found"},
        )

    @app.delete(
        "/projects/{project_id}/components/{entry_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def remove_component(
        project_id: str,
        entry_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        bom = project_bom(project)
        remaining_items = [item for item in bom["items"] if item["entry_id"] != entry_id]
        if len(remaining_items) == len(bom["items"]):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "component_not_found"},
            )
        bom["items"] = remaining_items
        save_project_bom(project, bom)
        session.commit()
        return None
    @app.post("/admin/auth/session", response_model=AdminLoginResult)
    def start_admin_session(payload: AdminLogin, session: Session = Depends(session_dependency)):
        admin = session.scalar(
            select(AdminAccount).where(AdminAccount.username == payload.username)
        )
        if admin is None or not verify_password(payload.password, admin.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "admin_credentials_invalid"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        token = secrets.token_urlsafe(32)
        session.add(
            AdminSession(
                id=str(uuid4()),
                admin_id=admin.id,
                credential_hash=credential_hash(token),
                expires_at=utc_now() + timedelta(hours=12),
                revoked=False,
            )
        )
        session.commit()
        return AdminLoginResult(
            access_token=token,
            must_change_password=admin.must_change_password,
        )

    @app.post("/admin/auth/password", status_code=status.HTTP_204_NO_CONTENT)
    def change_admin_password(
        payload: AdminPasswordChange,
        current: tuple[AdminAccount, AdminSession] = Depends(current_admin),
        session: Session = Depends(session_dependency),
    ):
        admin, _ = current
        if not verify_password(payload.current_password, admin.password_hash):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "admin_current_password_invalid"},
            )
        if payload.current_password == payload.new_password:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "admin_new_password_must_differ"},
            )
        admin.password_hash = password_hash.hash(payload.new_password)
        admin.must_change_password = False
        session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/admin/settings/trial", response_model=TrialPolicyView)
    def read_trial_policy(
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        policy = session.get(TrialPolicy, 1)
        return TrialPolicyView(enabled=policy.enabled if policy else app.state.trial_mode)

    @app.put("/admin/settings/trial", response_model=TrialPolicyView)
    def update_trial_policy(
        payload: TrialPolicyUpdate,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        policy = session.get(TrialPolicy, 1)
        if policy is None:
            policy = TrialPolicy(id=1, enabled=payload.enabled)
            session.add(policy)
        else:
            policy.enabled = payload.enabled
        session.commit()
        app.state.trial_mode = payload.enabled
        return TrialPolicyView(enabled=policy.enabled)

    @app.get("/admin/subjects", response_model=list[AdminSubjectSummary])
    def list_admin_subjects(
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        subjects = session.scalars(select(Subject).order_by(Subject.created_at.desc()))
        result = []
        for subject in subjects:
            access_key = session.scalar(
                select(AccessKey).where(AccessKey.subject_id == subject.id)
            )
            key_summary = (
                AdminAccessKeySummary(key_id=access_key.id, status=access_key.status)
                if access_key
                else None
            )
            result.append(
                AdminSubjectSummary(
                    subject_id=subject.id,
                    project_limit=subject.project_limit,
                    projects_created=subject.projects_created,
                    status=subject_status(session, subject.id),
                    created_at=subject.created_at.isoformat(),
                    access_key=key_summary,
                )
            )
        return result

    @app.patch("/admin/subjects/{subject_id}", response_model=AdminSubjectSummary)
    def update_admin_subject(
        subject_id: str,
        payload: SubjectUpdate,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        if payload.project_limit is None and payload.status is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "subject_update_required"},
            )
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "subject_not_found"},
            )
        if payload.project_limit is not None:
            subject.project_limit = payload.project_limit
        if payload.status is not None:
            state = session.get(SubjectAccess, subject_id)
            if state is None:
                state = SubjectAccess(subject_id=subject_id, status=payload.status)
                session.add(state)
            else:
                state.status = payload.status
            if payload.status == "banned":
                session.execute(
                    update(CustomerSession)
                    .where(CustomerSession.subject_id == subject_id)
                    .values(revoked=True)
                )
                subject.credential_hash = credential_hash(secrets.token_urlsafe(32))
        session.commit()
        session.refresh(subject)
        access_key = session.scalar(
            select(AccessKey).where(AccessKey.subject_id == subject_id)
        )
        return AdminSubjectSummary(
            subject_id=subject.id,
            project_limit=subject.project_limit,
            projects_created=subject.projects_created,
            status=subject_status(session, subject.id),
            created_at=subject.created_at.isoformat(),
            access_key=(
                AdminAccessKeySummary(key_id=access_key.id, status=access_key.status)
                if access_key
                else None
            ),
        )

    @app.get("/admin/projects", response_model=list[AdminProjectSummary])
    def list_admin_projects(
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        projects = session.scalars(
            select(Project).order_by(Project.updated_at.desc(), Project.created_at.desc())
        )
        return [
            AdminProjectSummary(
                project_id=project.id,
                subject_id=project.subject_id,
                created_at=project.created_at.isoformat(),
                updated_at=project.updated_at.isoformat(),
            )
            for project in projects
        ]

    @app.post(
        "/admin/subjects/{subject_id}/access-key",
        response_model=AccessKeyIssued,
        status_code=status.HTTP_201_CREATED,
    )
    def issue_access_key(
        subject_id: str,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "subject_not_found"},
            )
        existing = session.scalar(select(AccessKey).where(AccessKey.subject_id == subject_id))
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "access_key_already_issued"},
            )
        return save_access_key(session, subject_id, generation=1)

    @app.post(
        "/admin/subjects/{subject_id}/access-key/rotate",
        response_model=AccessKeyIssued,
        status_code=status.HTTP_201_CREATED,
    )
    def rotate_access_key(
        subject_id: str,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "subject_not_found"},
            )
        access_key = session.scalar(select(AccessKey).where(AccessKey.subject_id == subject_id))
        if access_key is None:
            return save_access_key(session, subject_id, generation=1)
        return save_access_key(session, subject_id, generation=access_key.generation + 1)

    @app.patch("/admin/subjects/{subject_id}/access-key", response_model=AccessKeyView)
    def update_access_key(
        subject_id: str,
        payload: AccessKeyStatusUpdate,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        access_key = session.scalar(select(AccessKey).where(AccessKey.subject_id == subject_id))
        if access_key is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "access_key_not_found"},
            )
        if access_key.status == "revoked" and payload.status == "active":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "access_key_revoked_must_rotate"},
            )
        access_key.status = payload.status
        session.commit()
        return AccessKeyView(key_id=access_key.id, status=access_key.status)

    admin_web = Path(__file__).resolve().parents[3] / "admin-web" / "dist"
    if (admin_web / "index.html").is_file():
        app.mount("/", StaticFiles(directory=admin_web, html=True), name="admin-web")

    return app


def verify_password(candidate: str, stored_hash: str) -> bool:
    try:
        return password_hash.verify(candidate, stored_hash)
    except PwdlibError:
        return False


def normalize_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def revoked_subject_session() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "subject_session_revoked"},
        headers={"WWW-Authenticate": "Bearer"},
    )


def admin_authentication_required() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "admin_authentication_required"},
        headers={"WWW-Authenticate": "Bearer"},
    )


def issue_customer_session(
    session: Session,
    subject: Subject,
    access_key: AccessKey | None,
) -> SessionStarted:
    token = secrets.token_urlsafe(32)
    session.add(
        CustomerSession(
            id=str(uuid4()),
            subject_id=subject.id,
            credential_hash=credential_hash(token),
            access_key_id=access_key.id if access_key else None,
            access_key_generation=access_key.generation if access_key else None,
            created_at=utc_now(),
            revoked=False,
        )
    )
    session.commit()
    return SessionStarted(subject_id=subject.id, nickname=subject.nickname, access_token=token)


def save_access_key(session: Session, subject_id: str, generation: int) -> AccessKeyIssued:
    token = secrets.token_urlsafe(32)
    key_id = str(uuid4())
    key = session.scalar(select(AccessKey).where(AccessKey.subject_id == subject_id))
    if key is None:
        key = AccessKey(
            id=key_id,
            subject_id=subject_id,
            key_hash=credential_hash(token),
            status="active",
            generation=generation,
            created_at=utc_now(),
        )
        session.add(key)
    else:
        key.key_hash = credential_hash(token)
        key.status = "active"
        key.generation = generation
        key.created_at = utc_now()
    session.commit()
    return AccessKeyIssued(key_id=key.id, access_key=token, status=key.status)


def owned_project(session: Session, subject_id: str, project_id: str) -> Project:
    project = session.scalar(
        select(Project).where(Project.id == project_id, Project.subject_id == subject_id)
    )
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "project_not_found"},
        )
    return project


def project_summary(project: Project) -> ProjectSummary:
    return ProjectSummary(
        project_id=project.id,
        name=project.name,
        created_at=project.created_at.isoformat(),
        updated_at=project.updated_at.isoformat(),
    )


def project_view(project: Project) -> ProjectView:
    summary = project_summary(project)
    return ProjectView(**summary.model_dump(), content=project.content)


def project_bom(project: Project) -> dict:
    content = project.content if isinstance(project.content, dict) else {}
    stored = content.get("bom")
    if not isinstance(stored, dict):
        return {"production_set_count": 1, "items": []}
    production_set_count = stored.get("production_set_count", 1)
    items = deepcopy(stored.get("items", []))
    for item in items:
        item["total_quantity"] = production_set_count * item["quantity_per_set"]
    return {"production_set_count": production_set_count, "items": items}


def save_project_bom(project: Project, bom: dict) -> None:
    content = dict(project.content) if isinstance(project.content, dict) else {}
    items = [
        {key: value for key, value in item.items() if key != "total_quantity"}
        for item in bom["items"]
    ]
    content["bom"] = {
        "production_set_count": bom["production_set_count"],
        "items": items,
    }
    project.content = content
    project.updated_at = utc_now()


app = create_app()
