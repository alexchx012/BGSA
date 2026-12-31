import hashlib
import os
import secrets
from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from bgsa.server.database import (
    Project,
    Subject,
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


class SessionStart(BaseModel):
    nickname: str = Field(min_length=1, max_length=64)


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


def create_app(
    database_url: str | None = None,
    trial_mode: bool | None = None,
    project_limit: int | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> FastAPI:
    if trial_mode is None:
        trial_mode = os.getenv("BGSA_TRIAL_MODE", "true").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if project_limit is None:
        project_limit = 1 if trial_mode else 0

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        initialize_schema(application.state.session_factory)
        yield

    app = FastAPI(
        title="BGSA Customer Project Service",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.session_factory = session_factory or create_session_factory(
        database_url or os.getenv("BGSA_DATABASE_URL", "sqlite:///./bgsa.db")
    )
    app.state.trial_mode = trial_mode
    app.state.project_limit = max(0, project_limit)

    def session_dependency(request: Request):
        yield from get_session(request.app.state.session_factory)

    def current_subject(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
        session: Session = Depends(session_dependency),
    ) -> Subject:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "subject_credential_required"},
                headers={"WWW-Authenticate": "Bearer"},
            )

        credential_hash = hashlib.sha256(credentials.credentials.encode("utf-8")).hexdigest()
        subject = session.scalar(
            select(Subject).where(Subject.credential_hash == credential_hash)
        )
        if subject is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "subject_credential_invalid"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        return subject

    @app.post("/auth/session", response_model=SessionStarted, status_code=status.HTTP_201_CREATED)
    def start_session(payload: SessionStart, session: Session = Depends(session_dependency)):
        nickname = payload.nickname.strip()
        if not nickname:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "nickname_required"},
            )

        token = secrets.token_urlsafe(32)
        subject = Subject(
            id=str(uuid4()),
            nickname=nickname,
            credential_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            project_limit=app.state.project_limit,
            projects_created=0,
            created_at=utc_now(),
        )
        session.add(subject)
        session.commit()
        return SessionStarted(
            subject_id=subject.id,
            nickname=subject.nickname,
            access_token=token,
        )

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
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        if "bom" in payload.content:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "bom_requires_component_endpoint"},
            )
        if not request.app.state.trial_mode and request.app.state.project_limit == 0:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "project_creation_requires_access_key"},
            )

        claim = session.execute(
            update(Subject)
            .where(
                Subject.id == subject.id,
                Subject.projects_created < Subject.project_limit,
            )
            .values(projects_created=Subject.projects_created + 1)
        )
        if claim.rowcount != 1:
            session.rollback()
            error_code = (
                "trial_project_limit_reached"
                if request.app.state.trial_mode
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

    return app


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
