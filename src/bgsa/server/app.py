import asyncio
import hashlib
import json
import os
import re
import secrets
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pwdlib import PasswordHash
from pwdlib.exceptions import PwdlibError
from bgsa import __version__
from bgsa.api_contract import (
    API_CONTRACT_VERSION,
    CLIENT_API_VERSION_HEADER,
    LEGACY_CLIENT_API_VERSION,
)
from sqlalchemy import and_, delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from bgsa.server.database import (
    AccessKey,
    AdminAccount,
    AdminDiagnostic,
    AdminSession,
    ConfigurationChange,
    ConversationMessage,
    CustomerSession,
    PendingChatCandidate,
    OperationReceipt,
    Project,
    Quote,
    QuoteRuleDraft,
    QuoteRuleState,
    QuoteRuleVersion,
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
from bgsa.server.quotes import (
    BLOCKING_FIELDS,
    DEFAULT_RULE_VERSION,
    calculate_quote,
    default_quote_rules,
    excluded_quote_item_view,
    normalize_quote_rules,
    quote_blockers,
    quote_input_snapshot,
)
from bgsa.server.quote_options import build_quote_options
from bgsa.server.chat import ChatTurn, ConfirmedCandidateModel, run_chat_turn


load_dotenv()


bearer_scheme = HTTPBearer(auto_error=False)
password_hash = PasswordHash.recommended()
DIAGNOSTIC_RETENTION = timedelta(days=7)
DIAGNOSTIC_CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60
DIAGNOSTIC_TOOL_NAMES = {
    "read_configuration",
    "add_component",
    "update_component",
    "remove_component",
    "preview_quote",
}
DIAGNOSTIC_ERROR_CODES = {
    "component_not_found",
    "project_not_found",
    "component_update_required",
    "access_denied",
    "pending_candidate_stale",
    "idempotency_conflict",
    "invalid_component_specification",
    "project_version_conflict",
    "quote_blocked",
    "tool_operation_failed",
    "empty_model_response",
    "invalid_response_envelope",
    "model_declared_failure",
    "unverified_model_claim",
    "unauthorized_tool",
    "parallel_tools",
    "tool_attempts_exhausted",
    "tool_round_limit",
    "required_component_specifications_missing",
    "invalid_arguments",
    "invalid_provenance",
    "component_target_required",
}
MINIMUM_CLIENT_API_VERSION = API_CONTRACT_VERSION
MAXIMUM_CLIENT_API_VERSION = API_CONTRACT_VERSION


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

    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    content: dict[str, Any] | None = None


class UndoRequest(BaseModel):
    expected_version: int = Field(ge=1)


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class QuoteOptionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    budget_total_fen: int | None = Field(default=None, ge=1)
    hard_constraints: dict[str, dict[str, Any]] = Field(default_factory=dict)


class QuoteOptionApplyRequest(QuoteOptionsRequest):
    rule_version: str = Field(min_length=1, max_length=80)
    accept_budget_conflict: bool = False


class QuoteRuleDraftUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: dict[str, Any]


class QuoteRulePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    examples: list[dict[str, Any]] = Field(default_factory=list, max_length=10)


class QuoteRuleRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    message: str = Field(min_length=1, max_length=8_000)


class ProjectSummary(BaseModel):
    project_id: str
    name: str
    created_at: str
    updated_at: str
    version: int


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
    quote_status: Literal["none", "current", "outdated"]
    quote_rule_version: str | None
    quote_total_fen: int | None


class AdminDiagnosticView(BaseModel):
    diagnostic_id: str
    subject_id: str
    project_id: str
    operation_id: str
    step_id: str
    model_name: str
    tool_name: str | None
    step_status: Literal["completed", "committed", "failed"]
    project_version: int | None
    round_number: int
    elapsed_ms: int
    error_code: str | None
    created_at: str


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


def create_deepseek_model() -> ChatOpenAI:
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("DeepSeek credentials are unavailable")
    return ChatOpenAI(
        model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
        api_key=api_key,
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        temperature=0,
        timeout=60,
        max_retries=0,
        extra_body={"thinking": {"type": "disabled"}},
    )


def subject_status(session: Session, subject_id: str) -> str:
    record = session.get(SubjectAccess, subject_id)
    return record.status if record is not None else "active"


def build_quote_options_or_raise(
    bom: dict,
    rules: dict,
    rule_version: str,
    hard_constraints: dict,
    budget_total_fen: int | None,
) -> dict:
    try:
        result = build_quote_options(
            bom, rules, rule_version, hard_constraints, budget_total_fen
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "quote_options_invalid", "message": str(error)},
        ) from error
    if result["blocking_fields"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "quote_blocked", "blocking_fields": result["blocking_fields"]},
        )
    return result


def ensure_current_quote_rule_draft(
    state: QuoteRuleState, draft: QuoteRuleDraft
) -> None:
    if draft.based_on_version != state.current_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "quote_rule_draft_outdated",
                "current_version": state.current_version,
            },
        )


def cleanup_expired_diagnostics(session: Session, now: datetime | None = None) -> int:
    cutoff = (now or utc_now()) - DIAGNOSTIC_RETENTION
    result = session.execute(
        delete(AdminDiagnostic).where(AdminDiagnostic.created_at < cutoff)
    )
    session.commit()
    return result.rowcount or 0


def diagnostic_error_code(value: Any) -> str:
    candidate = value.get("code") if isinstance(value, dict) else value
    if isinstance(candidate, str) and candidate in DIAGNOSTIC_ERROR_CODES:
        return candidate
    return "tool_operation_failed"


def validate_chat_field_sources(
    tool: str, arguments: dict[str, Any], sources: Any, bom: dict[str, Any]
) -> dict[str, Any]:
    expected = set()
    assumed = []
    target = None
    if tool == "add_component":
        expected.update({"category", "name", "quantity_per_set"})
        category = arguments.get("category", "")
        if not isinstance(category, str):
            return {"error": "invalid_provenance", "pending": [], "assumed": []}
    else:
        expected.add("entry_id")
        entry_id = arguments.get("entry_id")
        item = next((item for item in bom["items"] if item["entry_id"] == entry_id), None)
        category = item.get("category", "") if item else ""
        if item is None:
            return {"error": None, "pending": [], "pending_paths": [], "assumed": [], "target": None}
        target = {"category": category, "name": item.get("name")}
    for key in ("quantity_unit", "name", "quantity_per_set"):
        if key in arguments:
            expected.add(key)
    for group in ("specifications", "unpriced_attributes", "customer_unit_price"):
        values = arguments.get(group, {})
        if isinstance(values, dict):
            expected.update(f"{group}.{key}" for key in values)
    if not isinstance(sources, dict):
        provenance_issues = {
            "missing_paths": sorted(expected),
            "unexpected_paths": [],
            "invalid_source_paths": [],
            "assumption_not_allowed_paths": [],
        }
        return {
            "error": "invalid_provenance",
            "provenance_issues": provenance_issues,
            "pending": [],
            "pending_paths": [],
            "assumed": [],
            "target": target,
        }
    missing_paths = sorted(expected - set(sources))
    unexpected_paths = sorted(set(sources) - expected)
    invalid_source_paths = sorted(
        key
        for key, value in sources.items()
        if not isinstance(value, str) or value not in {"explicit", "inferred", "assumed"}
    )
    if missing_paths or unexpected_paths or invalid_source_paths:
        return {
            "error": "invalid_provenance",
            "provenance_issues": {
                "missing_paths": missing_paths,
                "unexpected_paths": unexpected_paths,
                "invalid_source_paths": invalid_source_paths,
                "assumption_not_allowed_paths": [],
            },
            "pending": [],
            "pending_paths": [],
            "assumed": [],
            "target": target,
        }
    blocking = set(BLOCKING_FIELDS.get(category, {}))
    blocking_paths = {f"specifications.{field}" for field in blocking}
    blocking_paths.update({"category", "name", "quantity_per_set", "quantity_unit", "entry_id"})
    pending = [path for path in expected if path in blocking_paths and sources[path] == "inferred"]
    assumed_fields_by_category = {"card": {"finish"}, "wooden_piece": {"color"}}
    allowed_assumptions = {
        f"specifications.{field}" for field in assumed_fields_by_category.get(category, set())
    }
    assumed = [path for path in expected if sources[path] == "assumed"]
    assumption_not_allowed_paths = sorted(
        path for path in assumed if path not in allowed_assumptions
    )
    if assumption_not_allowed_paths:
        return {
            "error": "invalid_provenance",
            "provenance_issues": {
                "missing_paths": [],
                "unexpected_paths": [],
                "invalid_source_paths": [],
                "assumption_not_allowed_paths": assumption_not_allowed_paths,
            },
            "pending": [],
            "pending_paths": [],
            "assumed": [],
            "target": target,
        }
    if pending:
        fields = list(dict.fromkeys(
            "target_component" if path == "entry_id" else path.rsplit(".", 1)[-1]
            for path in pending
        ))
        return {"error": None, "pending": fields, "pending_paths": pending, "assumed": assumed, "target": target}
    return {"error": None, "pending": [], "pending_paths": [], "assumed": assumed, "target": target}


def customer_session_is_current(session: Session, customer: CustomerPrincipal) -> bool:
    if customer.session is None:
        return False
    session_id = customer.session.id
    current = session.scalar(
        select(CustomerSession)
        .where(CustomerSession.id == session_id)
        .execution_options(populate_existing=True)
    )
    if current is None or current.revoked or current.subject_id != customer.subject.id:
        return False
    subject_state = session.scalar(
        select(SubjectAccess.status).where(
            SubjectAccess.subject_id == customer.subject.id
        )
    )
    if subject_state == "banned":
        return False
    if current.access_key_id is None:
        return True
    key = session.scalar(
        select(AccessKey)
        .where(AccessKey.id == current.access_key_id)
        .execution_options(populate_existing=True)
    )
    return bool(
        key is not None
        and key.status == "active"
        and key.generation == current.access_key_generation
    )


def chat_confirmation_message(message: str) -> bool:
    normalized = "".join(message.split()).strip("。.!！")
    return normalized in {"确认", "确认候选值", "按候选值提交", "按这个提交"}


def chat_cancel_candidate_message(message: str) -> bool:
    normalized = "".join(message.split()).strip("。.!！")
    return normalized in {"取消", "取消候选操作", "不确认", "重新选择"}


def chat_candidate_correction_message(message: str) -> bool:
    normalized = "".join(message.split()).strip("。.!！")
    return any(
        marker in normalized
        for marker in ("改成", "改为", "换成", "改尺寸", "不对", "不要这个")
    )


def chat_candidate_field_value(arguments: dict[str, Any], path: str) -> Any:
    value: Any = arguments
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def safe_validation_field_errors(error: ValidationError) -> list[dict[str, str]]:
    error_codes = {
        "extra_forbidden": "unsupported_field",
        "greater_than": "positive_value_required",
        "int_parsing": "integer_required",
        "int_type": "integer_required",
        "string_pattern_mismatch": "text_format_invalid",
        "string_too_short": "text_required",
        "string_type": "text_required",
    }
    return [
        {
            "field": ".".join(str(part) for part in item["loc"]),
            "error": error_codes.get(item["type"], "invalid_value"),
        }
        for item in error.errors()
    ]


def delete_project_data(session: Session, project_id: str) -> None:
    session.execute(delete(AdminDiagnostic).where(AdminDiagnostic.project_id == project_id))
    session.execute(
        delete(PendingChatCandidate).where(PendingChatCandidate.project_id == project_id)
    )
    session.execute(
        delete(ConversationMessage).where(ConversationMessage.project_id == project_id)
    )
    session.execute(delete(Quote).where(Quote.project_id == project_id))
    session.execute(
        delete(ConfigurationChange).where(ConfigurationChange.project_id == project_id)
    )
    session.execute(delete(OperationReceipt).where(OperationReceipt.project_id == project_id))
    session.execute(delete(Project).where(Project.id == project_id))


def create_app(
    database_url: str | None = None,
    trial_mode: bool | None = None,
    project_limit: int | None = None,
    session_factory: sessionmaker[Session] | None = None,
    admin_username: str | None = None,
    admin_initial_password: str | None = None,
    chat_model_factory: Callable[[], Any] | None = None,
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

    async def periodic_diagnostic_cleanup(application: FastAPI) -> None:
        while True:
            await asyncio.sleep(DIAGNOSTIC_CLEANUP_INTERVAL_SECONDS)
            with application.state.session_factory() as session:
                cleanup_expired_diagnostics(session)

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
            initialize_quote_rules(session)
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
            cleanup_expired_diagnostics(session)
        cleanup_task = asyncio.create_task(periodic_diagnostic_cleanup(application))
        try:
            yield
        finally:
            cleanup_task.cancel()
            try:
                await cleanup_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="BGSA Customer Project Service",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.session_factory = session_factory or create_session_factory(
        database_url or os.getenv("BGSA_DATABASE_URL", "sqlite:///./bgsa.db")
    )
    app.state.trial_mode = configured_trial_mode
    app.state.project_limit = max(0, project_limit)
    app.state.chat_model_factory = chat_model_factory or create_deepseek_model

    @app.middleware("http")
    async def enforce_client_api_compatibility(request: Request, call_next):
        is_customer_write = request.method in {"POST", "PATCH", "PUT", "DELETE"} and (
            request.url.path == "/auth/session"
            or request.url.path == "/projects"
            or request.url.path.startswith("/projects/")
        )
        if is_customer_write:
            header_value = request.headers.get(CLIENT_API_VERSION_HEADER)
            try:
                client_api_version = (
                    LEGACY_CLIENT_API_VERSION
                    if header_value is None
                    else int(header_value)
                )
            except ValueError:
                client_api_version = None
            if client_api_version is None or not (
                MINIMUM_CLIENT_API_VERSION
                <= client_api_version
                <= MAXIMUM_CLIENT_API_VERSION
            ):
                return JSONResponse(
                    status_code=status.HTTP_426_UPGRADE_REQUIRED,
                    content={
                        "detail": {
                            "code": "client_api_incompatible",
                            "minimum_client_api_version": MINIMUM_CLIENT_API_VERSION,
                            "maximum_client_api_version": MAXIMUM_CLIENT_API_VERSION,
                        }
                    },
                )
        return await call_next(request)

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

    @app.get("/version")
    def read_api_version():
        return {
            "api_version": API_CONTRACT_VERSION,
            "minimum_client_api_version": MINIMUM_CLIENT_API_VERSION,
            "maximum_client_api_version": MAXIMUM_CLIENT_API_VERSION,
            "server_version": app.version,
        }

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
        session.flush()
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

    @app.get("/operations/{operation_id}")
    def read_operation_status(
        operation_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        receipts = session.scalars(
            select(OperationReceipt)
            .where(
                OperationReceipt.subject_id == subject.id,
                OperationReceipt.operation_id == operation_id,
            )
            .order_by(OperationReceipt.created_at, OperationReceipt.step_id)
        ).all()
        return {
            "operation_id": operation_id,
            "status": (
                "not_found" if not receipts
                else "failed" if any(receipt.status_code >= 400 for receipt in receipts)
                else "completed"
            ),
            "steps": [
                {
                    "project_id": receipt.project_id,
                    "step_id": receipt.step_id,
                    "status_code": receipt.status_code,
                    "response": receipt.response,
                    "created_at": receipt.created_at.isoformat(),
                }
                for receipt in receipts
            ],
        }

    @app.post("/projects", response_model=ProjectView, status_code=status.HTTP_201_CREATED)
    def create_project(
        payload: ProjectCreate,
        request: Request,
        customer: CustomerPrincipal = Depends(current_customer),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        subject = customer.subject
        request_hash = request_fingerprint(
            "POST", "/projects", 0, payload.model_dump()
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=None,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        if "bom" in payload.content:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "bom_requires_component_endpoint"},
            )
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
            version=1,
        )
        if not project.name:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "project_name_required"},
            )
        response = project_view(project)
        session.add(project)
        session.flush()
        session.add(
            OperationReceipt(
                id=str(uuid4()),
                subject_id=subject.id,
                project_id=project.id,
                operation_id=operation_id,
                step_id=step_id,
                request_hash=request_hash,
                status_code=status.HTTP_201_CREATED,
                response=response.model_dump(),
                created_at=now,
            )
        )
        session.commit()
        return response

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
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
        if not changes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "project_update_required"},
            )
        project = owned_project(session, subject.id, project_id)
        new_name = project.name
        new_content = deepcopy(project.content) if isinstance(project.content, dict) else {}
        if "name" in changes:
            name = changes["name"].strip() if isinstance(changes["name"], str) else ""
            if not name:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "project_name_required"},
                )
            new_name = name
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
            new_content = merge_content(new_content, changes["content"])

        request_hash = request_fingerprint(
            "PATCH", f"/projects/{project_id}", payload.expected_version, payload.model_dump()
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        response, response_status = commit_project_change(
            session,
            project=project,
            expected_version=payload.expected_version,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            new_name=new_name,
            new_content=new_content,
            response_factory=lambda _version: project_view(project).model_dump(),
        )
        return JSONResponse(content=response, status_code=response_status)

    @app.get("/projects/{project_id}/bom")
    def read_bom(
        project_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        return {**project_bom(project), "project_version": project.version}

    @app.patch("/projects/{project_id}/bom")
    def update_bom(
        project_id: str,
        payload: ProductionSetUpdate,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        project = owned_project(session, subject.id, project_id)
        bom = project_bom(project)
        bom["production_set_count"] = payload.production_set_count
        for item in bom["items"]:
            item["total_quantity"] = payload.production_set_count * item["quantity_per_set"]
        new_content = content_with_bom(project.content, bom)
        request_hash = request_fingerprint(
            "PATCH",
            f"/projects/{project_id}/bom",
            payload.expected_version,
            payload.model_dump(),
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        response, response_status = commit_project_change(
            session,
            project=project,
            expected_version=payload.expected_version,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            new_name=project.name,
            new_content=new_content,
            response_factory=lambda version: {
                **project_bom(project),
                "project_version": version,
            },
        )
        return JSONResponse(content=response, status_code=response_status)

    @app.post("/projects/{project_id}/components", status_code=status.HTTP_201_CREATED)
    def create_component(
        project_id: str,
        payload: ComponentInput,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        project = owned_project(session, subject.id, project_id)
        request_hash = request_fingerprint(
            "POST",
            f"/projects/{project_id}/components",
            payload.expected_version,
            payload.model_dump(mode="json"),
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        bom = project_bom(project)
        try:
            item = normalized_component(payload, bom["production_set_count"])
        except (ValidationError, ValueError) as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "invalid_component_specification"},
            ) from error
        item["entry_id"] = str(uuid4())
        bom["items"].append(item)
        new_content = content_with_bom(project.content, bom)
        response, response_status = commit_project_change(
            session,
            project=project,
            expected_version=payload.expected_version,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            new_name=project.name,
            new_content=new_content,
            response_status=status.HTTP_201_CREATED,
            response_factory=lambda _version: item,
        )
        return JSONResponse(content=response, status_code=response_status)

    @app.patch("/projects/{project_id}/components/{entry_id}")
    def update_component(
        project_id: str,
        entry_id: str,
        payload: ComponentPatch,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        project = owned_project(session, subject.id, project_id)
        request_hash = request_fingerprint(
            "PATCH",
            f"/projects/{project_id}/components/{entry_id}",
            payload.expected_version,
            payload.model_dump(mode="json", exclude_unset=True),
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        bom = project_bom(project)
        for index, item in enumerate(bom["items"]):
            if item["entry_id"] == entry_id:
                changes = payload.model_dump(
                    exclude_unset=True, exclude={"expected_version"}
                )
                if not changes or any(
                    value is None and field != "customer_unit_price"
                    for field, value in changes.items()
                ):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={"code": "component_update_required"},
                    )
                try:
                    updated = normalized_component_patch(
                        item, changes, bom["production_set_count"]
                    )
                except (ValidationError, ValueError) as error:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={"code": "invalid_component_specification"},
                    ) from error
                bom["items"][index] = updated
                new_content = content_with_bom(project.content, bom)
                response, response_status = commit_project_change(
                    session,
                    project=project,
                    expected_version=payload.expected_version,
                    operation_id=operation_id,
                    step_id=step_id,
                    request_hash=request_hash,
                    new_name=project.name,
                    new_content=new_content,
                    response_factory=lambda _version: updated,
                )
                return JSONResponse(content=response, status_code=response_status)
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
        expected_version: int = Query(ge=1),
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        project = owned_project(session, subject.id, project_id)
        request_hash = request_fingerprint(
            "DELETE",
            f"/projects/{project_id}/components/{entry_id}",
            expected_version,
            {},
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        bom = project_bom(project)
        remaining_items = [item for item in bom["items"] if item["entry_id"] != entry_id]
        if len(remaining_items) == len(bom["items"]):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "component_not_found"},
            )
        bom["items"] = remaining_items
        new_content = content_with_bom(project.content, bom)
        response, response_status = commit_project_change(
            session,
            project=project,
            expected_version=expected_version,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            new_name=project.name,
            new_content=new_content,
            response_factory=lambda _version: None,
            response_status=status.HTTP_204_NO_CONTENT,
        )
        if response_status == status.HTTP_204_NO_CONTENT:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        return JSONResponse(content=response, status_code=response_status)

    @app.get("/projects/{project_id}/quotes")
    def read_quotes(
        project_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        bom = project_bom(project)
        blocking_fields = quote_blockers(bom)
        current_snapshot = quote_input_snapshot(bom)
        content = project.content if isinstance(project.content, dict) else {}
        current_quote_id = content.get("current_quote_id")
        rule_state = session.get(QuoteRuleState, 1)
        current_rule_version = (
            rule_state.current_version if rule_state is not None else DEFAULT_RULE_VERSION
        )
        current_quote = session.get(Quote, current_quote_id) if current_quote_id else None
        current_quote_is_valid = quote_is_current(
            current_quote,
            project.id,
            current_rule_version,
            current_snapshot,
            blocking_fields,
        )
        if not current_quote_is_valid:
            current_quote = None

        quote_history = session.scalars(
            select(Quote)
            .where(Quote.project_id == project.id)
            .order_by(Quote.created_at.desc(), Quote.id.desc())
        )
        history = [
            quote_view(quote, quote.id == (current_quote.id if current_quote else None))
            for quote in quote_history
        ]
        current_view = quote_view(current_quote, True) if current_quote else None
        return {
            "project_version": project.version,
            "current_rule_version": current_rule_version,
            "current_quote": current_view,
            "history": history,
            "blocking_fields": blocking_fields,
            "needs_recalculation": current_quote is None,
        }

    @app.post("/projects/{project_id}/quotes/preview")
    def preview_quote(
        project_id: str,
        payload: QuoteRequest,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        if payload.expected_version != project.version:
            proposed_snapshot = {
                "name": project.name,
                "content": project.content if isinstance(project.content, dict) else {},
            }
            raise build_version_conflict(
                session, project, payload.expected_version, proposed_snapshot
            )
        bom = project_bom(project)
        blockers = quote_blockers(bom)
        if blockers:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "quote_blocked", "blocking_fields": blockers},
            )
        rule_state = session.get(QuoteRuleState, 1)
        rule_version = rule_state.current_version if rule_state is not None else DEFAULT_RULE_VERSION
        published = session.get(QuoteRuleVersion, rule_version)
        rules = published.rules if published is not None else default_quote_rules()
        quote = calculate_quote(bom, rules=rules, rule_version=rule_version)
        return {**quote, "project_version": project.version, "is_preview": True}

    @app.post("/projects/{project_id}/quote-options/preview")
    def preview_quote_options(
        project_id: str,
        payload: QuoteOptionsRequest,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        if payload.expected_version != project.version:
            current_snapshot = {
                "name": project.name,
                "content": project.content if isinstance(project.content, dict) else {},
            }
            raise build_version_conflict(
                session, project, payload.expected_version, current_snapshot
            )

        rule_state = session.get(QuoteRuleState, 1)
        rule_version = (
            rule_state.current_version if rule_state is not None else DEFAULT_RULE_VERSION
        )
        published = session.get(QuoteRuleVersion, rule_version)
        rules = published.rules if published is not None else default_quote_rules()
        result = build_quote_options_or_raise(
            project_bom(project),
            rules,
            rule_version,
            payload.hard_constraints,
            payload.budget_total_fen,
        )
        return {
            "project_version": project.version,
            "rule_version": rule_version,
            "options": [
                {key: value for key, value in option.items() if key != "candidate_bom"}
                for option in result["options"]
            ],
        }

    @app.post("/projects/{project_id}/quote-options/{level}/apply")
    def apply_quote_option(
        project_id: str,
        level: Literal["economy", "standard", "premium"],
        payload: QuoteOptionApplyRequest,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        project = owned_project(session, subject.id, project_id)
        request_hash = request_fingerprint(
            "POST",
            f"/projects/{project_id}/quote-options/{level}/apply",
            payload.expected_version,
            payload.model_dump(),
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        if payload.expected_version != project.version:
            current_snapshot = {
                "name": project.name,
                "content": project.content if isinstance(project.content, dict) else {},
            }
            raise build_version_conflict(
                session, project, payload.expected_version, current_snapshot
            )

        rule_state = session.get(QuoteRuleState, 1)
        rule_version = (
            rule_state.current_version if rule_state is not None else DEFAULT_RULE_VERSION
        )
        published = session.get(QuoteRuleVersion, rule_version)
        rules = published.rules if published is not None else default_quote_rules()
        if payload.rule_version != rule_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "quote_rule_version_conflict",
                    "expected_rule_version": payload.rule_version,
                    "current_rule_version": rule_version,
                },
            )
        result = build_quote_options_or_raise(
            project_bom(project),
            rules,
            rule_version,
            payload.hard_constraints,
            payload.budget_total_fen,
        )
        option = next(option for option in result["options"] if option["level"] == level)
        if option["budget_conflict"] and not payload.accept_budget_conflict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "budget_conflict_requires_confirmation",
                    "level": level,
                    "budget_total_fen": payload.budget_total_fen,
                    "quote_total_fen": option["total_fen"],
                },
            )

        calculated = option["quote"]
        option_bom = option["candidate_bom"]
        quote_id = str(uuid4())
        created_at = utc_now()
        new_content = content_with_bom(project.content, option_bom)
        new_content["hard_constraints"] = payload.hard_constraints
        new_content["current_quote_id"] = quote_id

        def save_quote(session: Session, project_version: int) -> None:
            session.add(
                quote_record(
                    quote_id, project.id, project_version, calculated, created_at
                )
            )

        response, response_status = commit_project_change(
            session,
            project=project,
            expected_version=payload.expected_version,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            new_name=project.name,
            new_content=new_content,
            response_factory=lambda version: {
                **{key: value for key, value in option.items() if key != "candidate_bom"},
                "quote_id": quote_id,
                "created_at": created_at.isoformat(),
                "project_version": version,
                "is_current": True,
            },
            response_status=status.HTTP_201_CREATED,
            extra_write=save_quote,
        )
        return JSONResponse(content=response, status_code=response_status)

    @app.post("/projects/{project_id}/quotes")
    def create_quote(
        project_id: str,
        payload: QuoteRequest,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        project = owned_project(session, subject.id, project_id)
        request_hash = request_fingerprint(
            "POST",
            f"/projects/{project_id}/quotes",
            payload.expected_version,
            payload.model_dump(),
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay

        if payload.expected_version != project.version:
            proposed_snapshot = {
                "name": project.name,
                "content": project.content if isinstance(project.content, dict) else {},
            }
            raise build_version_conflict(
                session, project, payload.expected_version, proposed_snapshot
            )

        bom = project_bom(project)
        blockers = quote_blockers(bom)
        if blockers:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "quote_blocked", "blocking_fields": blockers},
            )
        rule_state = session.get(QuoteRuleState, 1)
        rule_version = rule_state.current_version if rule_state is not None else DEFAULT_RULE_VERSION
        published = session.get(QuoteRuleVersion, rule_version)
        rules = published.rules if published is not None else default_quote_rules()
        calculated = calculate_quote(bom, rules=rules, rule_version=rule_version)
        quote_id = str(uuid4())
        created_at = utc_now()
        new_content = dict(project.content) if isinstance(project.content, dict) else {}
        new_content["current_quote_id"] = quote_id

        def save_quote(session: Session, project_version: int) -> None:
            session.add(
                quote_record(
                    quote_id, project.id, project_version, calculated, created_at
                )
            )

        response, response_status = commit_project_change(
            session,
            project=project,
            expected_version=payload.expected_version,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            new_name=project.name,
            new_content=new_content,
            response_factory=lambda version: {
                **calculated,
                "quote_id": quote_id,
                "created_at": created_at.isoformat(),
                "project_version": version,
                "is_current": True,
            },
            response_status=status.HTTP_201_CREATED,
            extra_write=save_quote,
        )
        return JSONResponse(content=response, status_code=response_status)

    @app.get("/projects/{project_id}/chat")
    def read_chat(
        project_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        owned_project(session, subject.id, project_id)
        messages = session.execute(
            select(ConversationMessage, OperationReceipt.response["tool_steps"])
            .outerjoin(
                OperationReceipt,
                and_(
                    ConversationMessage.role == "assistant",
                    OperationReceipt.subject_id == subject.id,
                    OperationReceipt.project_id == ConversationMessage.project_id,
                    OperationReceipt.operation_id == ConversationMessage.operation_id,
                    OperationReceipt.step_id == ConversationMessage.step_id,
                ),
            )
            .where(ConversationMessage.project_id == project_id)
            .order_by(ConversationMessage.created_at, ConversationMessage.id)
        )
        return [conversation_message_view(message, steps) for message, steps in messages]

    @app.post("/projects/{project_id}/chat")
    def send_chat_message(
        project_id: str,
        payload: ChatRequest,
        request: Request,
        customer: CustomerPrincipal = Depends(current_customer),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        subject = customer.subject
        project = owned_project(session, subject.id, project_id)
        path = f"/projects/{project_id}/chat"
        request_hash = request_fingerprint(
            "POST", path, payload.expected_version, payload.model_dump()
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        if payload.expected_version != project.version:
            proposed_snapshot = {
                "name": project.name,
                "content": project.content if isinstance(project.content, dict) else {},
            }
            raise build_version_conflict(
                session, project, payload.expected_version, proposed_snapshot
            )

        existing_candidate = session.get(PendingChatCandidate, project_id)
        confirming_candidate = (
            existing_candidate is not None
            and existing_candidate.subject_id == subject.id
            and chat_confirmation_message(payload.message)
        )
        waiting_for_confirmation = (
            existing_candidate is not None
            and existing_candidate.subject_id == subject.id
            and not confirming_candidate
            and not chat_cancel_candidate_message(payload.message)
            and not chat_candidate_correction_message(payload.message)
            and existing_candidate.project_version == project.version
        )
        cancelling_candidate = (
            existing_candidate is not None
            and existing_candidate.subject_id == subject.id
            and chat_cancel_candidate_message(payload.message)
        )
        if existing_candidate is not None and confirming_candidate:
            if existing_candidate.project_version != project.version:
                session.delete(existing_candidate)
                session.commit()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "pending_candidate_stale", "current_version": project.version},
                )
            confirmed_candidate = existing_candidate.candidate
        else:
            confirmed_candidate = None
            if existing_candidate is not None and not waiting_for_confirmation:
                session.delete(existing_candidate)
                session.commit()

        user_record = session.scalar(
            select(ConversationMessage).where(
                ConversationMessage.project_id == project_id,
                ConversationMessage.operation_id == operation_id,
                ConversationMessage.step_id == step_id,
                ConversationMessage.role == "user",
            )
        )
        if user_record is not None and user_record.content != payload.message:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "idempotency_conflict"},
            )
        if user_record is None:
            user_record = ConversationMessage(
                id=str(uuid4()),
                project_id=project_id,
                operation_id=operation_id,
                step_id=step_id,
                role="user",
                content=payload.message,
                created_at=utc_now(),
            )
            session.add(user_record)
            session.commit()

        history_records = session.scalars(
            select(ConversationMessage)
            .where(
                ConversationMessage.project_id == project_id,
                ConversationMessage.id != user_record.id,
            )
            .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
            .limit(12)
        ).all()
        history = [
            {"role": record.role, "content": record.content}
            for record in reversed(history_records)
        ]
        tool_write_count = 0

        quote_rule_state = ensure_quote_rule_state(session)
        current_bom = project_bom(project)
        project_content = project.content if isinstance(project.content, dict) else {}
        current_quote_id = project_content.get("current_quote_id")
        current_quote = session.get(Quote, current_quote_id) if current_quote_id else None
        current_quote_is_valid = quote_is_current(
            current_quote,
            project.id,
            quote_rule_state.current_version,
            quote_input_snapshot(current_bom),
            quote_blockers(current_bom),
        )
        turn = ChatTurn(
            project.version,
            stale=bool(current_quote_id and not current_quote_is_valid),
            quote=(
                quote_view(current_quote, True)
                if current_quote_is_valid and current_quote is not None
                else None
            ),
        )
        context = {
            "project_version": project.version,
            "quote_rule_version": quote_rule_state.current_version,
            "bom": current_bom,
            "history": history,
            "current_user_message": payload.message,
        }
        session.commit()

        def execute_chat_tool(name: str, arguments: dict[str, Any], tool_index: int):
            nonlocal tool_write_count, project
            if not customer_session_is_current(session, customer):
                return {"error": "access_denied"}, False
            current_project = session.scalar(
                select(Project)
                .where(Project.id == project_id, Project.subject_id == subject.id)
                .execution_options(populate_existing=True)
            )
            if current_project is None:
                return {"error": "project_not_found"}, False
            project = current_project
            if name == "read_configuration":
                bom = project_bom(project)
                return {
                    "project_version": project.version,
                    "bom": bom,
                    "quote_blockers": quote_blockers(bom),
                }, False
            if name == "preview_quote":
                bom = project_bom(project)
                blockers = quote_blockers(bom)
                if blockers:
                    return {"blocking_fields": blockers, "amount": None}, False
                rule_state = session.get(QuoteRuleState, 1)
                version = rule_state.current_version if rule_state is not None else DEFAULT_RULE_VERSION
                published = session.get(QuoteRuleVersion, version)
                rules = published.rules if published is not None else default_quote_rules()
                return calculate_quote(bom, rules=rules, rule_version=version), False

            if name == "add_component":
                category = arguments.get("category")
                if not isinstance(category, str):
                    return {"error": "invalid_component_specification"}, False
                required_specifications = BLOCKING_FIELDS.get(category)
                if required_specifications:
                    proposed_item = {
                        "category": category,
                        "name": arguments.get("name", ""),
                        "quantity_per_set": arguments.get("quantity_per_set", 1),
                        "quantity_unit": arguments.get("quantity_unit", "piece"),
                        "specifications": arguments.get("specifications", {}),
                    }
                    blockers = quote_blockers(
                        {"production_set_count": 1, "items": [proposed_item]}
                    )
                    missing_specifications = [
                        blocker
                        for blocker in blockers
                        if blocker["field"] in required_specifications
                    ]
                    if missing_specifications:
                        return {
                            "error": "required_component_specifications_missing",
                            "blocking_fields": missing_specifications,
                        }, False

            field_sources = arguments.get("field_sources")
            current_bom = project_bom(project)
            validation = validate_chat_field_sources(
                name, arguments, field_sources, current_bom
            )
            if validation["error"]:
                return {
                    "error": validation["error"],
                    "provenance_issues": validation.get("provenance_issues", {}),
                }, False
            if validation["pending"]:
                candidate_fields = {
                    path: chat_candidate_field_value(arguments, path)
                    for path in validation["pending_paths"]
                }
                return {
                    "pending": {
                        "tool": name,
                        "fields": candidate_fields,
                        "arguments": deepcopy(arguments),
                        "inferred_fields": validation["pending_paths"],
                        "target": validation["target"],
                    },
                    "type": "confirmation",
                    "fields": validation["pending"],
                }, False
            if not isinstance(field_sources, dict):
                return {"error": "invalid_provenance"}, False
            arguments = {key: value for key, value in arguments.items() if key != "field_sources"}

            expected_version = payload.expected_version + tool_write_count
            tool_step_id = _chat_tool_step_id(step_id, tool_index)
            if name == "add_component":
                component_payload = ComponentInput.model_validate(
                    {"expected_version": expected_version, **arguments}
                )
                request_body = component_payload.model_dump()
                request_body["field_sources"] = field_sources
                method = "POST"
                tool_path = f"/projects/{project_id}/components"
            elif name == "update_component":
                entry_id = arguments.get("entry_id", "")
                changes = {
                    key: value for key, value in arguments.items() if key != "entry_id"
                }
                component_payload = ComponentPatch.model_validate(
                    {"expected_version": expected_version, **changes}
                )
                if not changes or any(value is None for value in changes.values()):
                    return {"error": "component_update_required"}, False
                request_body = component_payload.model_dump(exclude_unset=True)
                request_body["field_sources"] = field_sources
                method = "PATCH"
                tool_path = f"/projects/{project_id}/components/{entry_id}"
            elif name == "remove_component":
                entry_id = arguments.get("entry_id", "")
                if not entry_id:
                    return {"error": "component_target_required"}, False
                request_body = {"field_sources": field_sources}
                method = "DELETE"
                tool_path = f"/projects/{project_id}/components/{entry_id}"
            else:
                return {"error": "tool_not_available"}, False

            tool_request_hash = request_fingerprint(
                method, tool_path, expected_version, request_body
            )
            tool_replay = replay_operation_receipt(
                session,
                subject_id=subject.id,
                project_id=project_id,
                operation_id=operation_id,
                step_id=tool_step_id,
                request_hash=tool_request_hash,
            )
            if tool_replay is not None:
                tool_write_count += 1
                if isinstance(tool_replay, JSONResponse):
                    return json.loads(tool_replay.body), True
                return {"status": "already_committed"}, True

            try:
                bom = deepcopy(current_bom)
                if name == "add_component":
                    item = normalized_component(
                        component_payload, bom["production_set_count"]
                    )
                    item["entry_id"] = str(uuid4())
                    item["field_sources"] = field_sources
                    item["assumed_fields"] = validation["assumed"]
                    bom["items"].append(item)
                elif name == "update_component":
                    item_index = next(
                        (
                            index
                            for index, item in enumerate(bom["items"])
                            if item["entry_id"] == entry_id
                        ),
                        None,
                    )
                    if item_index is None:
                        return {"error": "component_not_found"}, False
                    current_item = bom["items"][item_index]
                    patch_values = component_payload.model_dump(
                        exclude_unset=True, exclude={"expected_version"}
                    )
                    updated = normalized_component_patch(
                        current_item, patch_values, bom["production_set_count"]
                    )
                    updated["entry_id"] = current_item["entry_id"]
                    current_sources = current_item.get("field_sources") or {}
                    updated["field_sources"] = {**current_sources, **field_sources}
                    assumed_fields = set(current_item.get("assumed_fields") or [])
                    for path, source in field_sources.items():
                        if source == "assumed":
                            assumed_fields.add(path)
                        else:
                            assumed_fields.discard(path)
                    updated["assumed_fields"] = sorted(assumed_fields)
                    bom["items"][item_index] = updated
                    item = updated
                else:
                    remaining = [
                        item for item in bom["items"] if item["entry_id"] != entry_id
                    ]
                    if len(remaining) == len(bom["items"]):
                        return {"error": "component_not_found"}, False
                    bom["items"] = remaining

                new_content = content_with_bom(project.content, bom)
                response_body = {"removed": entry_id} if name == "remove_component" else item
                saved, _ = commit_project_change(
                    session,
                    project=project,
                    expected_version=expected_version,
                    operation_id=operation_id,
                    step_id=tool_step_id,
                    request_hash=tool_request_hash,
                    new_name=project.name,
                    new_content=new_content,
                    response_factory=lambda version: {
                        **response_body,
                        "project_version": version,
                        "operation_id": operation_id,
                        "step_id": tool_step_id,
                    },
                )
                tool_write_count += 1
                return saved, True
            except ValidationError as error:
                return {
                    "error": "invalid_component_specification",
                    "field_errors": safe_validation_field_errors(error),
                }, False
            except ValueError:
                return {"error": "invalid_component_specification"}, False
            except HTTPException as error:
                detail: dict[str, Any] = error.detail if isinstance(error.detail, dict) else {}
                return {
                    "error": detail.get("code", "tool_operation_failed"),
                    "project_version": detail.get("current_version", project.version),
                }, False

        started = time.perf_counter()
        if waiting_for_confirmation and existing_candidate is not None:
            pending = existing_candidate.candidate
            fields = list(dict.fromkeys(
                "target_component" if path.rsplit(".", 1)[-1] == "entry_id"
                else path.rsplit(".", 1)[-1]
                for path in pending["fields"]
            ))
            response_body = turn.question("confirmation", fields, pending)
            response_body["answer"] += "请回复“确认”或“取消候选操作”。"
            response_body["response"]["answer"] = response_body["answer"]
            status_code = status.HTTP_200_OK
        elif cancelling_candidate:
            response_body = turn.response("result", "候选操作已取消，未更改配置。")
            status_code = status.HTTP_200_OK
        elif confirmed_candidate is None:
            model_factory = request.app.state.chat_model_factory
            response_body = run_chat_turn(model_factory, context, execute_chat_tool, turn)
            error_code = response_body["error_code"]
            status_code = 200
            if error_code:
                status_code = 503 if error_code in {"model_unavailable", "tool_operation_failed"} else 502
        else:
            def confirmed_model_factory() -> ConfirmedCandidateModel:
                return ConfirmedCandidateModel(confirmed_candidate)

            response_body = run_chat_turn(confirmed_model_factory, context, execute_chat_tool, turn)
            error_code = response_body["error_code"]
            status_code = 200
            if error_code:
                status_code = 503 if error_code in {"model_unavailable", "tool_operation_failed"} else 502
        error_code = response_body["error_code"]
        diagnostic_steps = list(turn.steps)
        if not diagnostic_steps or error_code:
            diagnostic_steps.append({
                "tool": None, "status": "failed" if error_code else "completed",
                "round": turn.steps[-1]["round"] if turn.steps else 0,
                "project_version": turn.version,
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
                "error_code": error_code,
            })

        pending_response = response_body["response"].get("pending")
        if (
            response_body["response"]["type"] == "confirmation"
            and isinstance(pending_response, dict)
            and isinstance(pending_response.get("arguments"), dict)
        ):
            session.merge(PendingChatCandidate(
                project_id=project_id,
                subject_id=subject.id,
                project_version=project.version,
                candidate=pending_response,
                created_at=utc_now(),
            ))
        elif (
            confirming_candidate
            and response_body["response"]["type"] == "committed"
            and existing_candidate is not None
        ):
            session.delete(existing_candidate)
        if isinstance(pending_response, dict):
            public_fields = {
                path: value
                for path, value in pending_response.get("fields", {}).items()
                if path != "entry_id"
            }
            target = pending_response.get("target")
            if target is not None:
                public_fields["target_component"] = target
            response_body["response"]["pending"] = {
                "tool": pending_response.get("tool"),
                "fields": public_fields,
            }

        assistant_record = ConversationMessage(
            id=str(uuid4()),
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            role="assistant",
            content=response_body["answer"],
            created_at=utc_now(),
        )
        session.add(assistant_record)
        session.add(
            OperationReceipt(
                id=str(uuid4()),
                subject_id=subject.id,
                project_id=project_id,
                operation_id=operation_id,
                step_id=step_id,
                request_hash=request_hash,
                status_code=status_code,
                response=response_body,
                created_at=assistant_record.created_at,
            )
        )
        model_name = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")[:80]
        for diagnostic_step in diagnostic_steps:
            session.add(
                AdminDiagnostic(
                    id=str(uuid4()),
                    subject_id=subject.id,
                    project_id=project_id,
                    operation_id=operation_id,
                    step_id=(_chat_tool_step_id(step_id, diagnostic_step["round"])
                             if diagnostic_step["tool"] else step_id),
                    model_name=model_name,
                    tool_name=diagnostic_step["tool"],
                    step_status=diagnostic_step["status"],
                    project_version=diagnostic_step["project_version"],
                    round_number=diagnostic_step["round"],
                    elapsed_ms=diagnostic_step["elapsed_ms"],
                    error_code=diagnostic_step["error_code"],
                    created_at=assistant_record.created_at,
                )
            )
        session.commit()
        return JSONResponse(content=response_body, status_code=status_code)

    @app.get("/projects/{project_id}/changes")
    def list_project_changes(
        project_id: str,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
    ):
        project = owned_project(session, subject.id, project_id)
        records = session.scalars(
            select(ConfigurationChange)
            .where(ConfigurationChange.project_id == project.id)
            .order_by(ConfigurationChange.version.desc())
        )
        return [
            {
                "change_id": record.id,
                "version": record.version,
                "operation_id": record.operation_id,
                "step_id": record.step_id,
                "changes": record.changes,
                "undo_of": record.undo_of,
                "created_at": record.created_at.isoformat(),
            }
            for record in records
        ]

    @app.post("/projects/{project_id}/changes/{change_version}/undo")
    def undo_project_change(
        project_id: str,
        change_version: int,
        payload: UndoRequest,
        subject: Subject = Depends(current_subject),
        session: Session = Depends(session_dependency),
        operation_id: str = Header(min_length=1, max_length=128, alias="X-Operation-Id"),
        step_id: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ):
        project = owned_project(session, subject.id, project_id)
        request_hash = request_fingerprint(
            "POST",
            f"/projects/{project_id}/changes/{change_version}/undo",
            payload.expected_version,
            payload.model_dump(),
        )
        replay = replay_operation_receipt(
            session,
            subject_id=subject.id,
            project_id=project_id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
        )
        if replay is not None:
            return replay
        original = session.scalar(
            select(ConfigurationChange).where(
                ConfigurationChange.project_id == project.id,
                ConfigurationChange.version == change_version,
            )
        )
        if original is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "change_not_found"},
            )

        new_snapshot = {
            "name": project.name,
            "content": deepcopy(project.content) if isinstance(project.content, dict) else {},
        }
        later_paths = configuration_change_paths_after(
            session, project.id, change_version
        )
        conflict_fields = []
        current_values = {}
        for change in original.changes:
            path = change["path"]
            current_value, current_exists = value_at_path(new_snapshot, path)
            if (
                not any(paths_overlap(path, later_path) for later_path in later_paths)
                and current_exists == change["after_exists"]
                and current_value == change["after"]
            ):
                set_value_at_path(
                    new_snapshot,
                    path,
                    change["before"],
                    change["before_exists"],
                    change.get("before_index"),
                )
                continue
            conflict_fields.append(path)
            current_values[path] = current_value if current_exists else None
        if conflict_fields:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "project_version_conflict",
                    "expected_version": payload.expected_version,
                    "current_version": project.version,
                    "current_values": current_values,
                    "conflict_fields": sorted(set(conflict_fields)),
                },
            )

        response, response_status = commit_project_change(
            session,
            project=project,
            expected_version=payload.expected_version,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            new_name=new_snapshot["name"],
            new_content=new_snapshot["content"],
            response_factory=lambda _version: project_view(project).model_dump(),
            undo_of=change_version,
        )
        return JSONResponse(content=response, status_code=response_status)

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

    @app.get("/admin/quote-rules")
    def read_quote_rules(
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        state = ensure_quote_rule_state(session)
        current_version = session.get(QuoteRuleVersion, state.current_version)
        draft = session.get(QuoteRuleDraft, 1)
        versions = session.scalars(
            select(QuoteRuleVersion).order_by(QuoteRuleVersion.published_at.desc())
        )
        return {
            "current_version": current_version.version,
            "current_rules": current_version.rules,
            "draft_rules": draft.rules,
            "draft_based_on_version": draft.based_on_version,
            "versions": [quote_rule_version_view(version) for version in versions],
        }

    @app.put("/admin/quote-rules/draft")
    def update_quote_rule_draft(
        payload: QuoteRuleDraftUpdate,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        state = ensure_quote_rule_state(session)
        try:
            rules = normalize_quote_rules(payload.rules)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "quote_rules_invalid", "reason": str(error)},
            ) from error
        draft = session.get(QuoteRuleDraft, 1)
        ensure_current_quote_rule_draft(state, draft)
        draft.rules = rules
        draft.updated_at = utc_now()
        draft.preview_hash = None
        draft.previewed_at = None
        session.commit()
        return {
            "draft_rules": draft.rules,
            "draft_based_on_version": draft.based_on_version,
        }

    @app.post("/admin/quote-rules/preview")
    def preview_quote_rule_draft(
        payload: QuoteRulePreviewRequest,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        state = ensure_quote_rule_state(session)
        draft = session.get(QuoteRuleDraft, 1)
        ensure_current_quote_rule_draft(state, draft)
        current_version = session.get(QuoteRuleVersion, state.current_version)
        examples = payload.examples or [default_quote_preview_example()]
        previews = []
        for index, example in enumerate(examples):
            try:
                current_quote = calculate_quote(
                    example,
                    rules=current_version.rules,
                    rule_version=current_version.version,
                )
                draft_quote = calculate_quote(
                    example,
                    rules=draft.rules,
                    rule_version="draft",
                )
            except (KeyError, TypeError, ValueError) as error:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "code": "quote_rule_preview_invalid_example",
                        "example_index": index,
                    },
                ) from error
            previews.append(
                {
                    "example_index": index,
                    "current_quote": current_quote,
                    "draft_quote": draft_quote,
                    "difference_fen": draft_quote["total_fen"] - current_quote["total_fen"],
                }
            )
        draft.preview_hash = quote_rule_preview_fingerprint(
            draft.rules, state.current_version
        )
        draft.previewed_at = utc_now()
        session.commit()
        return {
            "current_version": current_version.version,
            "example_count": len(previews),
            "previews": previews,
        }

    @app.post("/admin/quote-rules/publish", status_code=status.HTTP_201_CREATED)
    def publish_quote_rule_draft(
        payload: QuoteRuleRollbackRequest,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        admin, _ = current
        state = ensure_quote_rule_state(session)
        draft = session.get(QuoteRuleDraft, 1)
        ensure_current_quote_rule_draft(state, draft)
        if draft.preview_hash != quote_rule_preview_fingerprint(
            draft.rules, state.current_version
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "quote_rule_preview_required"},
            )
        version = publish_quote_rules(
            session,
            state=state,
            rules=draft.rules,
            admin_id=admin.id,
            source_version=None,
        )
        return quote_rule_version_view(version)

    @app.post(
        "/admin/quote-rules/versions/{source_version}/rollback",
        status_code=status.HTTP_201_CREATED,
    )
    def rollback_quote_rule_version(
        source_version: str,
        payload: QuoteRuleRollbackRequest,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        admin, _ = current
        state = ensure_quote_rule_state(session)
        source = session.get(QuoteRuleVersion, source_version)
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "quote_rule_version_not_found"},
            )
        version = publish_quote_rules(
            session,
            state=state,
            rules=source.rules,
            admin_id=admin.id,
            source_version=source.version,
        )
        return quote_rule_version_view(version)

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
        rows = session.execute(
            select(Subject, AccessKey, SubjectAccess)
            .outerjoin(AccessKey, AccessKey.subject_id == Subject.id)
            .outerjoin(SubjectAccess, SubjectAccess.subject_id == Subject.id)
            .order_by(Subject.created_at.desc())
        )
        result = []
        for subject, access_key, access_state in rows:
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
                    status=access_state.status if access_state else "active",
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
        ).all()
        if not projects:
            return []

        rule_state = ensure_quote_rule_state(session)
        quote_ids = {
            project.content.get("current_quote_id")
            for project in projects
            if isinstance(project.content, dict)
            and isinstance(project.content.get("current_quote_id"), str)
        }
        quotes = session.scalars(select(Quote).where(Quote.id.in_(quote_ids))).all()
        quotes_by_id = {quote.id: quote for quote in quotes}
        summaries = []
        for project in projects:
            content = project.content if isinstance(project.content, dict) else {}
            referenced_quote = quotes_by_id.get(content.get("current_quote_id"))
            current_quote = (
                referenced_quote
                if referenced_quote is not None and referenced_quote.project_id == project.id
                else None
            )
            if referenced_quote is None:
                quote_status = "none"
            elif current_quote is None:
                quote_status = "outdated"
            else:
                bom = project_bom(project)
                quote_status = (
                    "current"
                    if quote_is_current(
                        current_quote,
                        project.id,
                        rule_state.current_version,
                        quote_input_snapshot(bom),
                        quote_blockers(bom),
                    )
                    else "outdated"
                )
            summaries.append(
                AdminProjectSummary(
                    project_id=project.id,
                    subject_id=project.subject_id,
                    created_at=project.created_at.isoformat(),
                    updated_at=project.updated_at.isoformat(),
                    quote_status=quote_status,
                    quote_rule_version=current_quote.rule_version if current_quote else None,
                    quote_total_fen=current_quote.total_fen if current_quote else None,
                )
            )
        return summaries

    @app.get("/admin/diagnostics", response_model=list[AdminDiagnosticView])
    def list_admin_diagnostics(
        limit: int = Query(default=100, ge=1, le=500),
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        cleanup_expired_diagnostics(session)
        diagnostics = session.scalars(
            select(AdminDiagnostic)
            .order_by(AdminDiagnostic.created_at.desc())
            .limit(limit)
        )
        return [
            AdminDiagnosticView(
                diagnostic_id=diagnostic.id,
                subject_id=diagnostic.subject_id,
                project_id=diagnostic.project_id,
                operation_id=diagnostic.operation_id,
                step_id=diagnostic.step_id,
                model_name=diagnostic.model_name,
                tool_name=diagnostic.tool_name,
                step_status=diagnostic.step_status,
                project_version=diagnostic.project_version,
                round_number=diagnostic.round_number,
                elapsed_ms=diagnostic.elapsed_ms,
                error_code=diagnostic.error_code,
                created_at=diagnostic.created_at.isoformat(),
            )
            for diagnostic in diagnostics
        ]

    @app.delete("/admin/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_admin_project(
        project_id: str,
        current: tuple[AdminAccount, AdminSession] = Depends(changed_admin),
        session: Session = Depends(session_dependency),
    ):
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "project_not_found"},
            )
        delete_project_data(session, project.id)
        session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.delete("/admin/subjects/{subject_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_admin_subject(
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
        project_ids = session.scalars(
            select(Project.id).where(Project.subject_id == subject_id)
        ).all()
        for project_id in project_ids:
            delete_project_data(session, project_id)
        session.execute(
            delete(AdminDiagnostic).where(AdminDiagnostic.subject_id == subject_id)
        )
        session.execute(
            delete(OperationReceipt).where(OperationReceipt.subject_id == subject_id)
        )
        session.execute(
            delete(CustomerSession).where(CustomerSession.subject_id == subject_id)
        )
        session.execute(delete(AccessKey).where(AccessKey.subject_id == subject_id))
        session.execute(
            delete(SubjectAccess).where(SubjectAccess.subject_id == subject_id)
        )
        session.delete(subject)
        session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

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


def initialize_quote_rules(session: Session) -> None:
    if session.get(QuoteRuleState, 1) is not None:
        return
    initial_rules = default_quote_rules()
    if session.get(QuoteRuleVersion, DEFAULT_RULE_VERSION) is None:
        session.add(
            QuoteRuleVersion(
                version=DEFAULT_RULE_VERSION,
                rules=initial_rules,
                published_by=None,
                published_at=utc_now(),
                source_version=None,
            )
        )
        session.flush()
    session.add(QuoteRuleState(id=1, current_version=DEFAULT_RULE_VERSION))
    session.add(
        QuoteRuleDraft(
            id=1,
            rules=initial_rules,
            based_on_version=DEFAULT_RULE_VERSION,
            updated_at=utc_now(),
        )
    )


def ensure_quote_rule_state(session: Session) -> QuoteRuleState:
    state = session.get(QuoteRuleState, 1)
    if state is None:
        initialize_quote_rules(session)
        session.flush()
        state = session.get(QuoteRuleState, 1)
    return state


def publish_quote_rules(
    session: Session,
    *,
    state: QuoteRuleState,
    rules: dict[str, Any],
    admin_id: str,
    source_version: str | None,
) -> QuoteRuleVersion:
    versions = session.scalars(select(QuoteRuleVersion.version)).all()
    version_numbers = [
        int(match.group(1))
        for version_name in versions
        if (match := re.fullmatch(r"simulated-v(\d+)", version_name)) is not None
    ]
    next_version = f"simulated-v{max(version_numbers, default=0) + 1}"
    published = QuoteRuleVersion(
        version=next_version,
        rules=deepcopy(rules),
        published_by=admin_id,
        published_at=utc_now(),
        source_version=source_version,
    )
    session.add(published)
    session.flush()
    state.current_version = next_version
    draft = session.get(QuoteRuleDraft, 1)
    if draft is None:
        draft = QuoteRuleDraft(
            id=1,
            rules=deepcopy(rules),
            based_on_version=next_version,
            updated_at=utc_now(),
        )
        session.add(draft)
    else:
        draft.rules = deepcopy(rules)
        draft.based_on_version = next_version
        draft.updated_at = utc_now()
        draft.preview_hash = None
        draft.previewed_at = None
    session.commit()
    session.refresh(published)
    return published


def quote_rule_preview_fingerprint(rules: dict[str, Any], current_version: str) -> str:
    serialized = json.dumps(
        {"rules": rules, "current_version": current_version},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def quote_rule_version_view(version: QuoteRuleVersion) -> dict[str, Any]:
    return {
        "version": version.version,
        "rules": version.rules,
        "published_by": version.published_by,
        "published_at": version.published_at.isoformat(),
        "source_version": version.source_version,
    }


def default_quote_preview_example() -> dict[str, Any]:
    return {
        "production_set_count": 1_000,
        "items": [
            {
                "entry_id": "sample-card-deck",
                "category": "card",
                "name": "标准示例卡牌",
                "quantity_per_set": 100,
                "total_quantity": 100_000,
                "specifications": {"size": "standard", "material": "paper"},
                "unpriced_attributes": {},
            }
        ],
    }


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
        version=project.version,
    )


def project_view(project: Project) -> ProjectView:
    summary = project_summary(project)
    return ProjectView(**summary.model_dump(), content=project.content)


def quote_record(
    quote_id: str,
    project_id: str,
    project_version: int,
    calculated: dict[str, Any],
    created_at: datetime,
) -> Quote:
    return Quote(
        id=quote_id,
        project_id=project_id,
        project_version=project_version,
        rule_version=calculated["rule_version"],
        currency=calculated["currency"],
        total_fen=calculated["total_fen"],
        per_set_fen=calculated["per_set_fen"],
        input_snapshot=calculated["input_snapshot"],
        line_items=calculated["line_items"],
        created_at=created_at,
    )


def quote_is_current(
    quote: Quote | None,
    project_id: str,
    rule_version: str,
    input_snapshot: dict[str, Any],
    blocking_fields: list[dict[str, str]],
) -> bool:
    return (
        quote is not None
        and quote.project_id == project_id
        and quote.rule_version == rule_version
        and quote.input_snapshot == input_snapshot
        and not blocking_fields
    )


def quote_view(quote: Quote, is_current: bool) -> dict[str, Any]:
    production_set_count = quote.input_snapshot["production_set_count"]
    excluded_items = [
        excluded_quote_item_view(item, production_set_count)
        for item in quote.input_snapshot.get("items", [])
        if item.get("excluded_from_quote", False)
    ]
    return {
        "quote_id": quote.id,
        "project_version": quote.project_version,
        "rule_version": quote.rule_version,
        "currency": quote.currency,
        "scope": "partial" if excluded_items else "complete",
        "is_partial": bool(excluded_items),
        "excluded_items": excluded_items,
        "total_fen": quote.total_fen,
        "per_set_fen": quote.per_set_fen,
        "input_snapshot": quote.input_snapshot,
        "line_items": quote.line_items,
        "created_at": quote.created_at.isoformat(),
        "is_current": is_current,
    }


def conversation_message_view(
    message: ConversationMessage, steps: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Expose only tool names and outcomes from the matching assistant receipt."""
    view: dict[str, Any] = {
        "message_id": message.id,
        "role": message.role,
        "content": message.content,
        "created_at": message.created_at.isoformat(),
    }
    if message.role == "assistant" and steps:
        view["tool_steps"] = [
            {"tool": step["tool"], "status": step["status"]}
            for step in steps
            if isinstance(step, dict) and isinstance(step.get("tool"), str)
            and step.get("status") in ("committed", "completed", "pending", "failed")
        ]
    return view


def _chat_tool_step_id(step_id: str, tool_index: int) -> str:
    digest = hashlib.sha256(f"{step_id}:{tool_index}".encode("utf-8")).hexdigest()
    return f"chat-{digest[:56]}"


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


def content_with_bom(content: dict | None, bom: dict) -> dict:
    updated_content = dict(content) if isinstance(content, dict) else {}
    items = [
        {key: value for key, value in item.items() if key != "total_quantity"}
        for item in bom["items"]
    ]
    updated_content["bom"] = {
        "production_set_count": bom["production_set_count"],
        "items": items,
    }
    return updated_content


def merge_content(existing: dict, patch: dict) -> dict:
    merged = deepcopy(existing)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_content(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def request_fingerprint(
    method: str, path: str, expected_version: int, payload: Any
) -> str:
    request = {
        "method": method,
        "path": path,
        "expected_version": expected_version,
        "payload": payload,
    }
    serialized = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def replay_operation_receipt(
    session: Session,
    *,
    subject_id: str,
    project_id: str | None,
    operation_id: str,
    step_id: str,
    request_hash: str,
) -> Response | None:
    receipt = session.scalar(
        select(OperationReceipt).where(
            OperationReceipt.subject_id == subject_id,
            OperationReceipt.operation_id == operation_id,
            OperationReceipt.step_id == step_id,
        )
    )
    if receipt is None:
        return None
    if receipt.request_hash != request_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "idempotency_conflict"},
        )
    if project_id is not None and receipt.project_id is not None and receipt.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "idempotency_conflict"},
        )
    if receipt.status_code == status.HTTP_204_NO_CONTENT:
        return Response(status_code=receipt.status_code)
    return JSONResponse(content=receipt.response, status_code=receipt.status_code)


def commit_project_change(
    session: Session,
    *,
    project: Project,
    expected_version: int,
    operation_id: str,
    step_id: str,
    request_hash: str,
    new_name: str,
    new_content: dict,
    response_factory: Callable[[int], Any],
    response_status: int = status.HTTP_200_OK,
    undo_of: int | None = None,
    extra_write: Callable[[Session, int], None] | None = None,
) -> tuple[Any, int]:
    new_snapshot = {"name": new_name, "content": deepcopy(new_content)}
    previous_snapshot = {
        "name": project.name,
        "content": deepcopy(project.content) if isinstance(project.content, dict) else {},
    }
    changes = diff_project_values(previous_snapshot, new_snapshot)
    if expected_version != project.version:
        raise build_version_conflict(session, project, expected_version, new_snapshot)

    write_project = bool(changes) or extra_write is not None
    next_version = project.version + 1 if write_project else project.version
    next_updated_at = utc_now() if write_project else project.updated_at
    if write_project:
        result = session.execute(
            update(Project)
            .where(Project.id == project.id, Project.version == project.version)
            .values(
                name=new_name,
                content=new_content,
                version=next_version,
                updated_at=next_updated_at,
            ),
            execution_options={"synchronize_session": False},
        )
        if result.rowcount != 1:
            session.rollback()
            session.expire_all()
            receipt = session.scalar(
                select(OperationReceipt).where(
                    OperationReceipt.subject_id == project.subject_id,
                    OperationReceipt.operation_id == operation_id,
                    OperationReceipt.step_id == step_id,
                )
            )
            if receipt is not None:
                if receipt.request_hash != request_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={"code": "idempotency_conflict"},
                    )
                return receipt.response, receipt.status_code
            current_project = session.get(Project, project.id)
            if current_project is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"code": "project_not_found"},
                )
            raise build_version_conflict(
                session, current_project, expected_version, new_snapshot
            )

    project.name = new_name
    project.content = new_content
    project.version = next_version
    project.updated_at = next_updated_at
    if extra_write is not None:
        extra_write(session, next_version)
    response_payload = response_factory(next_version)
    if write_project:
        session.add(
            ConfigurationChange(
                id=str(uuid4()),
                project_id=project.id,
                version=next_version,
                operation_id=operation_id,
                step_id=step_id,
                changes=changes,
                undo_of=undo_of,
                created_at=next_updated_at,
            )
        )
    session.add(
        OperationReceipt(
            id=str(uuid4()),
            subject_id=project.subject_id,
            project_id=project.id,
            operation_id=operation_id,
            step_id=step_id,
            request_hash=request_hash,
            status_code=response_status,
            response=response_payload,
            created_at=next_updated_at,
        )
    )
    session.commit()
    session.refresh(project)
    return response_payload, response_status


def build_version_conflict(
    session: Session,
    project: Project,
    expected_version: int,
    proposed_snapshot: dict,
) -> HTTPException:
    current_snapshot = {
        "name": project.name,
        "content": project.content if isinstance(project.content, dict) else {},
    }
    requested_changes = diff_project_values(current_snapshot, proposed_snapshot)
    requested_paths = [change["path"] for change in requested_changes]
    later_paths = (
        configuration_change_paths_after(session, project.id, expected_version)
        if requested_paths and expected_version < project.version
        else []
    )
    conflicts = sorted(
        path
        for path in requested_paths
        if any(paths_overlap(path, later_path) for later_path in later_paths)
    )
    if expected_version > project.version:
        conflicts = sorted(set(requested_paths))
    current_values = {}
    for path in requested_paths:
        value, exists = value_at_path(current_snapshot, path)
        current_values[path] = value if exists else None
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "project_version_conflict",
            "expected_version": expected_version,
            "current_version": project.version,
            "current_values": current_values,
            "conflict_fields": conflicts,
        },
    )


def configuration_change_paths_after(
    session: Session, project_id: str, version: int
) -> list[str]:
    change_sets = session.scalars(
        select(ConfigurationChange.changes).where(
            ConfigurationChange.project_id == project_id,
            ConfigurationChange.version > version,
        )
    )
    return [change["path"] for changes in change_sets for change in changes]


def diff_project_values(before: Any, after: Any, path: str = "") -> list[dict]:
    if isinstance(before, dict) and isinstance(after, dict):
        changes = []
        for key in sorted(set(before) | set(after)):
            child_path = f"{path}/{escape_path_part(str(key))}"
            before_exists = key in before
            after_exists = key in after
            if not before_exists or not after_exists:
                changes.append(
                    {
                        "path": child_path,
                        "before": before.get(key),
                        "after": after.get(key),
                        "before_exists": before_exists,
                        "after_exists": after_exists,
                    }
                )
            else:
                changes.extend(diff_project_values(before[key], after[key], child_path))
        return changes
    if isinstance(before, list) and isinstance(after, list) and path.endswith("/items"):
        before_items = {item["entry_id"]: item for item in before if isinstance(item, dict)}
        after_items = {item["entry_id"]: item for item in after if isinstance(item, dict)}
        if len(before_items) == len(before) and len(after_items) == len(after):
            changes = []
            before_indices = {item["entry_id"]: index for index, item in enumerate(before)}
            after_indices = {item["entry_id"]: index for index, item in enumerate(after)}
            for entry_id in sorted(set(before_items) | set(after_items)):
                item_path = f"{path}/{escape_path_part(entry_id)}"
                before_exists = entry_id in before_items
                after_exists = entry_id in after_items
                if not before_exists or not after_exists:
                    changes.append(
                        {
                            "path": item_path,
                            "before": before_items.get(entry_id),
                            "after": after_items.get(entry_id),
                            "before_exists": before_exists,
                            "after_exists": after_exists,
                            "before_index": before_indices.get(entry_id),
                            "after_index": after_indices.get(entry_id),
                        }
                    )
                else:
                    changes.extend(
                        diff_project_values(before_items[entry_id], after_items[entry_id], item_path)
                    )
            return changes
    if before != after:
        return [
            {
                "path": path or "/",
                "before": before,
                "after": after,
                "before_exists": True,
                "after_exists": True,
            }
        ]
    return []


def paths_overlap(first: str, second: str) -> bool:
    return (
        first == second
        or first.startswith(f"{second}/")
        or second.startswith(f"{first}/")
    )


def value_at_path(snapshot: Any, path: str) -> tuple[Any, bool]:
    value = snapshot
    for part in (unescape_path_part(part) for part in path.strip("/").split("/")):
        if isinstance(value, list):
            value = next(
                (item for item in value if isinstance(item, dict) and item.get("entry_id") == part),
                None,
            )
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return None, False
        if value is None:
            return None, False
    return value, True


def set_value_at_path(
    snapshot: dict, path: str, value: Any, exists: bool, list_index: int | None = None
) -> None:
    parts = [unescape_path_part(part) for part in path.strip("/").split("/")]
    parent = snapshot
    for part in parts[:-1]:
        if isinstance(parent, list):
            parent = next(item for item in parent if item["entry_id"] == part)
        else:
            parent = parent[part]
    key = parts[-1]
    if isinstance(parent, list):
        found_index = next(
            (index for index, item in enumerate(parent) if item.get("entry_id") == key),
            None,
        )
        if exists:
            if found_index is None:
                insert_at = len(parent) if list_index is None else min(list_index, len(parent))
                parent.insert(insert_at, deepcopy(value))
            else:
                parent[found_index] = deepcopy(value)
        elif found_index is not None:
            parent.pop(found_index)
    elif exists:
        parent[key] = deepcopy(value)
    else:
        parent.pop(key, None)


def escape_path_part(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def unescape_path_part(value: str) -> str:
    return value.replace("~1", "/").replace("~0", "~")


app = create_app()
