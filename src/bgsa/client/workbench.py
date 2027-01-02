from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from bgsa.client.api import ApiError, BgsaApiClient
from bgsa.client.credentials import SubjectCredentialStore
from bgsa.client.local_state import InMemoryLocalStateStore, LocalStateStore
from bgsa.client.settings import CLIENT_API_VERSION


class SubjectCredentialRequired(RuntimeError):
    pass


class ProjectWorkspace:
    def __init__(
        self,
        api: BgsaApiClient,
        credentials: SubjectCredentialStore,
        local_state: LocalStateStore | None = None,
    ):
        self.api = api
        self.credentials = credentials
        self.local_state_store = local_state or InMemoryLocalStateStore()
        self.local_state: dict[str, Any] = {}
        self.subject: dict[str, Any] | None = None
        self.offline = False
        self.offline_reason: str | None = None
        self.write_block_reason: str | None = None
        self.projects: list[dict[str, Any]] = []
        self.current_project: dict[str, Any] | None = None
        self.bom: dict[str, Any] = {"production_set_count": 1, "items": []}
        self.quote_state: dict[str, Any] = {
            "current_rule_version": "simulated-v1",
            "current_quote": None,
            "history": [],
            "blocking_fields": [],
            "needs_recalculation": True,
        }
        self.quote_preview: dict[str, Any] | None = None
        self._quote_operation_id: str | None = None
        self._quote_step_id: str | None = None
        self.quote_options: dict[str, Any] | None = None
        self._quote_option_operation_ids: dict[str, tuple[str, str]] = {}
        self.chat_messages: list[dict[str, Any]] = []
        self._pending_chat: tuple[str, str, str, str, int] | None = None

    def open(self, nickname: str | None = None, access_key: str | None = None) -> None:
        token = self.credentials.load()
        if token is not None:
            self.api.access_token = token
        try:
            version = self.api.check_compatibility(CLIENT_API_VERSION)
            self.write_block_reason = None
            if token is None:
                if nickname is None and access_key is None:
                    raise SubjectCredentialRequired
                started = self.api.start_session(nickname, access_key)
                token = started["access_token"]
                self.credentials.save(token)
                self.subject = self.api.get_subject()
            else:
                self.subject = self.api.get_subject()
            self.offline = False
            self.offline_reason = None
            self.local_state_store.set_active_subject_id(self.subject["subject_id"])
            self.local_state = self.local_state_store.load_subject(self.subject["subject_id"])
        except SubjectCredentialRequired:
            raise
        except ApiError as error:
            self._use_offline_state(error)
            if not self.offline:
                raise
            return
        self.local_state["api_version"] = version["api_version"]
        self.local_state["cached_subject"] = deepcopy(self.subject)
        self.refresh_projects()
        if self.projects:
            self.select_project(self.projects[0]["project_id"])
        self.reconcile_pending_operations()
        self._save_local_state()

    def authorize_with_key(self, access_key: str) -> None:
        """Exchange a customer access key for a subject session and switch active workspace state."""
        self._start_and_switch_session(access_key=access_key)

    def switch_to_trial_subject(self, nickname: str) -> None:
        """Create a new trial subject session with the given display nickname and switch to it."""
        self._start_and_switch_session(nickname=nickname)

    def refresh_subject(self) -> dict[str, Any] | None:
        """Reload current subject metadata and project quota from the server when online."""
        if self.offline or self.subject is None or not hasattr(self.api, "get_subject"):
            return self.subject
        try:
            self.subject = self.api.get_subject()
        except ApiError:
            return self.subject
        self.local_state["cached_subject"] = deepcopy(self.subject)
        self._save_local_state()
        return self.subject

    def clear_subject_drafts(self, subject_id: str) -> bool:
        """Clear subject drafts and report whether the result reached persistent storage."""
        subject_state = self.local_state_store.load_subject(subject_id)
        subject_state["drafts"] = {}
        self.local_state_store.save_subject(subject_id, subject_state)
        if self.subject and self.subject["subject_id"] == subject_id:
            self.local_state["drafts"] = {}
        return not getattr(self.local_state_store, "using_memory_fallback", False)

    def _start_and_switch_session(
        self, nickname: str | None = None, access_key: str | None = None
    ) -> None:
        """Start a server session, verify compatibility, and replace in-memory workspace state."""
        old_token = self.api.access_token
        self.api.start_session(nickname=nickname, access_key=access_key)
        try:
            new_subject = self.api.get_subject()
            self.api.check_compatibility(CLIENT_API_VERSION)
        except ApiError:
            self.api.access_token = old_token
            raise
        self._clear_memory()
        self.subject = new_subject
        self.local_state_store.set_active_subject_id(new_subject["subject_id"])
        self.local_state = self.local_state_store.load_subject(new_subject["subject_id"])
        self.credentials.save(self.api.access_token)
        self.offline = False
        self.offline_reason = None
        self.write_block_reason = None
        self.local_state["cached_subject"] = deepcopy(self.subject)
        self.refresh_projects()
        if self.projects:
            self.select_project(self.projects[0]["project_id"])
        self.reconcile_pending_operations()
        self._save_local_state()

    def refresh_projects(self) -> list[dict[str, Any]]:
        if self.offline:
            return self.projects
        self.projects = self.api.list_projects()
        current_id = self.current_project["project_id"] if self.current_project else None
        if not any(project["project_id"] == current_id for project in self.projects):
            self.current_project = None
        return self.projects

    def create_project(self, name: str, brief: str = "") -> dict[str, Any]:
        payload = {"name": name, "content": {"brief": brief}}
        project = self._perform_write(
            "create_project",
            None,
            payload,
            lambda operation_ids: self.api.create_project(name, payload["content"], operation_ids),
        )
        self._refresh_after_write("create_project", None, project)
        return project

    def select_project(self, project_id: str) -> dict[str, Any]:
        if self.offline:
            cached_project = self.local_state.get("last_project")
            if not cached_project or cached_project.get("project_id") != project_id:
                raise ApiError(0, self.offline_reason or "network_unavailable")
            self.current_project = deepcopy(cached_project)
            self.bom = deepcopy(self.local_state.get("cached_bom", self.bom))
            self.chat_messages = deepcopy(self.local_state.get("cached_chat", []))
            self.quote_state = deepcopy(self.local_state.get("cached_quotes", self.quote_state))
            return self.current_project
        self.current_project = self.api.get_project(project_id)
        self.reload_bom()
        return self.current_project

    def reload_bom(self) -> dict[str, Any]:
        if self.current_project is None:
            self.bom = {"production_set_count": 1, "items": []}
            self.quote_state = {
                "current_rule_version": "simulated-v1",
                "current_quote": None,
                "history": [],
                "blocking_fields": [],
                "needs_recalculation": True,
            }
            self.quote_preview = None
            self._quote_operation_id = None
            self._quote_step_id = None
            self.quote_options = None
            self._quote_option_operation_ids = {}
            self.chat_messages = []
        else:
            self.bom = self.api.get_bom(self.current_project["project_id"])
            self.current_project["version"] = self.bom["project_version"]
            self.reload_quotes()
            self.reload_chat()
            self._cache_project_context()
        return self.bom

    def reload_chat(self) -> list[dict[str, Any]]:
        if self.current_project is None:
            self.chat_messages = []
        else:
            self.chat_messages = self.api.get_chat(self.current_project["project_id"])
        return self.chat_messages

    def send_chat_message(self, message: str) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        if self._pending_chat is not None:
            pending_project_id, pending_message, operation_id, step_id, expected_version = (
                self._pending_chat
            )
            if (
                message != pending_message
                or self.current_project["project_id"] != pending_project_id
            ):
                raise ApiError(0, "chat_operation_pending")
        else:
            operation_id, step_id = str(uuid4()), str(uuid4())
            expected_version = self.current_project["version"]
            self._pending_chat = (
                self.current_project["project_id"],
                message,
                operation_id,
                step_id,
                expected_version,
            )
        record = {
            "kind": "chat",
            "project_id": self.current_project["project_id"],
            "payload": {"message": message, "expected_version": expected_version},
            "operation_id": operation_id,
            "step_id": step_id,
        }
        try:
            result = self._perform_write(
                "chat",
                self.current_project["project_id"],
                record["payload"],
                lambda ids: self.api.send_chat_message(
                    self.current_project["project_id"], message, expected_version, ids
                ),
                (operation_id, step_id),
            )
        except ApiError:
            raise
        self._pending_chat = None
        self.clear_draft_field("chat_message")
        self.reload_current_project()
        return result

    def reload_quotes(self) -> dict[str, Any]:
        if self.current_project is None:
            self.quote_state = {
                "current_rule_version": "simulated-v1",
                "current_quote": None,
                "history": [],
                "blocking_fields": [],
                "needs_recalculation": True,
            }
        else:
            self.quote_state = self.api.get_quotes(self.current_project["project_id"])
        self.quote_preview = None
        self._quote_operation_id = None
        self._quote_step_id = None
        self.quote_options = None
        self._quote_option_operation_ids = {}
        return self.quote_state

    def preview_quote(self) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        project_id = self.current_project["project_id"]
        self.quote_preview = None
        self._quote_operation_id = None
        self._quote_step_id = None
        self.current_project = self.api.get_project(project_id)
        self.quote_preview = self.api.preview_quote(
            project_id, self.current_project.get("version", 0)
        )
        self._quote_operation_id = str(uuid4())
        self._quote_step_id = str(uuid4())
        return self.quote_preview

    def confirm_quote(self) -> dict[str, Any]:
        if self.current_project is None or self.quote_preview is None:
            raise RuntimeError("A current quote preview is required")
        if self._quote_operation_id is None or self._quote_step_id is None:
            raise RuntimeError("Quote confirmation identifiers are unavailable")
        project_id = self.current_project["project_id"]
        quote = self._perform_write(
            "quote_create",
            project_id,
            {"expected_version": self.quote_preview["project_version"]},
            lambda ids: self.api.create_quote(project_id, self.quote_preview["project_version"], *ids),
            (self._quote_operation_id, self._quote_step_id),
        )
        self.current_project = self.api.get_project(project_id)
        self.quote_state = self.api.get_quotes(project_id)
        self.quote_preview = None
        self._quote_operation_id = None
        self._quote_step_id = None
        return quote

    def preview_quote_options(
        self,
        hard_constraints: dict[str, dict[str, Any]],
        budget_total_fen: int | None = None,
    ) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        project_id = self.current_project["project_id"]
        self.quote_options = None
        self._quote_option_operation_ids = {}
        self.current_project = self.api.get_project(project_id)
        options = self.api.preview_quote_options(
            project_id,
            self.current_project["version"],
            hard_constraints,
            budget_total_fen,
        )
        options["hard_constraints"] = hard_constraints
        self.quote_options = options
        self._quote_option_operation_ids = {
            option["level"]: (str(uuid4()), str(uuid4()))
            for option in options["options"]
        }
        return options

    def clear_quote_options(self) -> None:
        self.quote_options = None
        self._quote_option_operation_ids = {}

    def apply_quote_option(
        self, level: str, accept_budget_conflict: bool = False
    ) -> dict[str, Any]:
        if self.current_project is None or self.quote_options is None:
            raise RuntimeError("Quote options must be previewed before applying one")
        option_ids = self._quote_option_operation_ids.get(level)
        if option_ids is None:
            raise RuntimeError("The selected quote option has no operation identifiers")
        selected_option = next(
            (item for item in self.quote_options["options"] if item["level"] == level), None
        )
        if selected_option is None:
            raise ValueError("Unknown quote option")
        project_id = self.current_project["project_id"]
        quote = self.api.apply_quote_option(
            project_id,
            level,
            self.quote_options["rule_version"],
            self.quote_options["project_version"],
            self.quote_options.get("hard_constraints", {}),
            selected_option.get("budget_total_fen"),
            accept_budget_conflict,
            *option_ids,
        )
        self.current_project = self.api.get_project(project_id)
        self.bom = self.api.get_bom(project_id)
        self.quote_state = self.api.get_quotes(project_id)
        self.quote_options = None
        self._quote_option_operation_ids = {}
        self.refresh_projects()
        return quote

    def update_production_set_count(
        self, count: int, expected_version: int | None = None
    ) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        version = (
            self.current_project["version"] if expected_version is None else expected_version
        )
        self.bom = self._perform_write(
            "bom_update",
            self.current_project["project_id"],
            {"production_set_count": count, "expected_version": version},
            lambda ids: self.api.update_bom(
                self.current_project["project_id"], count, version, ids
            ),
        )
        self.current_project["version"] = self.bom["project_version"]
        self.reload_bom()
        return self.bom

    def create_component(
        self, component: dict[str, Any], expected_version: int | None = None
    ) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        version = (
            self.current_project["version"] if expected_version is None else expected_version
        )
        created = self._perform_write(
            "component_create",
            self.current_project["project_id"],
            {**component, "expected_version": version},
            lambda ids: self.api.create_component(
                self.current_project["project_id"], component, version, ids
            ),
        )
        self.reload_bom()
        return created

    def update_component(
        self,
        entry_id: str,
        component: dict[str, Any],
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        version = (
            self.current_project["version"] if expected_version is None else expected_version
        )
        updated = self._perform_write(
            "component_update",
            self.current_project["project_id"],
            {"entry_id": entry_id, **component, "expected_version": version},
            lambda ids: self.api.update_component(
                self.current_project["project_id"], entry_id, component, version, ids
            ),
        )
        self.reload_bom()
        return updated

    def remove_component(
        self, entry_id: str, expected_version: int | None = None
    ) -> None:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        version = (
            self.current_project["version"] if expected_version is None else expected_version
        )
        self._perform_write(
            "component_remove",
            self.current_project["project_id"],
            {"entry_id": entry_id, "expected_version": version},
            lambda ids: self.api.remove_component(
                self.current_project["project_id"], entry_id, version, ids
            ),
        )
        self.current_project["version"] = version + 1
        self.reload_bom()

    def save_project(
        self,
        name: str,
        content: dict[str, Any],
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        current_content = self.current_project.get("content", {})
        changes = {}
        if name != self.current_project["name"]:
            changes["name"] = name
        content_patch = {
            key: value for key, value in content.items() if current_content.get(key) != value
        }
        if content_patch:
            changes["content"] = content_patch
        if not changes:
            return self.current_project
        version = (
            self.current_project["version"] if expected_version is None else expected_version
        )
        project_id = self.current_project["project_id"]
        self.current_project = self._perform_write(
            "project_update",
            project_id,
            {"expected_version": version, **changes},
            lambda ids: self.api.update_project(project_id, version, changes, ids),
        )
        self.refresh_projects()
        self.list_changes()
        self.clear_project_metadata_draft(project_id)
        return self.current_project

    def reload_current_project(self) -> dict[str, Any] | None:
        if self.current_project is None:
            return None
        project_id = self.current_project["project_id"]
        self.current_project = self.api.get_project(project_id)
        self.reload_bom()
        self.refresh_projects()
        return self.current_project

    def list_changes(self, use_cache: bool = False) -> list[dict[str, Any]]:
        if self.current_project is None:
            return []
        if self.offline:
            return deepcopy(self.local_state.get("cached_changes", []))
        if use_cache:
            return deepcopy(self.local_state.get("cached_changes", []))
        records = self.api.list_changes(self.current_project["project_id"])
        self.local_state["cached_changes"] = deepcopy(records)
        self._save_local_state()
        return records

    def undo_change(
        self, change_version: int, expected_version: int | None = None
    ) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        version = (
            self.current_project["version"] if expected_version is None else expected_version
        )
        project_id = self.current_project["project_id"]
        self.current_project = self._perform_write(
            "undo_change",
            project_id,
            {"change_version": change_version, "expected_version": version},
            lambda ids: self.api.undo_change(project_id, change_version, version, ids),
        )
        self.reload_bom()
        self.refresh_projects()
        return self.current_project

    @property
    def pending_operations(self) -> list[dict[str, Any]]:
        return deepcopy(self.local_state.get("pending_operations", []))

    def save_draft(self, project_id: str, draft: dict[str, Any]) -> None:
        drafts = self.local_state.setdefault("drafts", {})
        drafts[project_id] = deepcopy(draft)
        self._save_local_state()

    def draft_for(self, project_id: str | None = None) -> dict[str, Any]:
        if project_id is None and self.current_project is not None:
            project_id = self.current_project["project_id"]
        if project_id is None:
            return {}
        draft = deepcopy(self.local_state.get("drafts", {}).get(project_id, {}))
        project = self.current_project
        if draft and project and project_id == project["project_id"]:
            saved = {
                "name": project["name"],
                "brief": project.get("content", {}).get("brief", ""),
                "chat_message": "",
                "production_set_count": str(self.bom["production_set_count"]),
            }
            return {key: value for key, value in draft.items() if key not in saved or value != saved[key]}
        return draft

    def clear_project_metadata_draft(self, project_id: str) -> None:
        """Keep unrelated chat, count and component edits when submitting project details."""
        draft = self.draft_for(project_id)
        draft.pop("name", None)
        draft.pop("brief", None)
        if draft:
            self.save_draft(project_id, draft)
        else:
            self.clear_draft(project_id)

    def clear_draft(self, project_id: str) -> None:
        self.local_state.get("drafts", {}).pop(project_id, None)
        self._save_local_state()

    def discard_drafts(self) -> None:
        self.local_state["drafts"] = {}
        self._save_local_state()

    def clear_draft_field(self, field: str) -> None:
        if self.current_project is None:
            return
        draft = self.local_state.get("drafts", {}).get(self.current_project["project_id"])
        if not draft:
            return
        draft.pop(field, None)
        if not draft:
            self.local_state.get("drafts", {}).pop(self.current_project["project_id"], None)
        self._save_local_state()

    def discard_subject_local_data(self) -> None:
        if self.subject is None:
            return
        subject_id = self.subject["subject_id"]
        self.local_state_store.clear_subject(subject_id)
        self.local_state = {}

    def reconcile_pending_operations(self) -> list[dict[str, Any]]:
        if self.offline:
            return self.pending_operations
        pending = self.local_state.get("pending_operations", [])
        for record in list(pending):
            try:
                result = self.api.get_operation(record["operation_id"])
            except ApiError as error:
                if error.status_code == 401:
                    self.write_block_reason = "subject_session_revoked"
                continue
            if result.get("status") == "completed":
                pending.remove(record)
                record["recovery_status"] = "completed"
                record["server_result"] = deepcopy(result)
                self.local_state.setdefault("recovered_operations", []).append(record)
                recovered_project_id = next(
                    (
                        step.get("response", {}).get("project_id")
                        for step in result.get("steps", [])
                        if isinstance(step.get("response"), dict)
                        and step["response"].get("project_id")
                    ),
                    None,
                )
                self.refresh_projects()
                if recovered_project_id and any(
                    project["project_id"] == recovered_project_id for project in self.projects
                ):
                    self.select_project(recovered_project_id)
                elif self.current_project is not None:
                    self.reload_current_project()
            else:
                record["recovery_status"] = "not_found"
        self._save_local_state()
        return self.pending_operations

    def retry_pending_operation(self, operation_id: str, step_id: str) -> Any:
        record = next(
            (
                pending
                for pending in self.local_state.get("pending_operations", [])
                if pending["operation_id"] == operation_id and pending["step_id"] == step_id
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "pending_operation_not_found")
        payload = record["payload"]
        project_id = record.get("project_id")
        operation_ids = (operation_id, step_id)
        kind = record["kind"]
        if kind == "create_project":
            action = lambda ids: self.api.create_project(
                payload["name"], payload["content"], ids
            )
        elif kind == "project_update":
            changes = {key: value for key, value in payload.items() if key != "expected_version"}
            action = lambda ids: self.api.update_project(
                project_id, payload["expected_version"], changes, ids
            )
        elif kind == "bom_update":
            action = lambda ids: self.api.update_bom(
                project_id,
                payload["production_set_count"],
                payload["expected_version"],
                ids,
            )
        elif kind == "component_create":
            component = {key: value for key, value in payload.items() if key != "expected_version"}
            action = lambda ids: self.api.create_component(
                project_id, component, payload["expected_version"], ids
            )
        elif kind == "component_update":
            component = {
                key: value
                for key, value in payload.items()
                if key not in {"entry_id", "expected_version"}
            }
            action = lambda ids: self.api.update_component(
                project_id,
                payload["entry_id"],
                component,
                payload["expected_version"],
                ids,
            )
        elif kind == "component_remove":
            action = lambda ids: self.api.remove_component(
                project_id,
                payload["entry_id"],
                payload["expected_version"],
                ids,
            )
        elif kind == "quote_create":
            action = lambda ids: self.api.create_quote(
                project_id, payload["expected_version"], *ids
            )
        elif kind == "chat":
            action = lambda ids: self.api.send_chat_message(
                project_id,
                payload["message"],
                payload["expected_version"],
                ids,
            )
        elif kind == "undo_change":
            action = lambda ids: self.api.undo_change(
                project_id,
                payload["change_version"],
                payload["expected_version"],
                ids,
            )
        else:
            raise ApiError(400, "pending_operation_type_unsupported")

        result = self._perform_write(
            kind, project_id, payload, action, operation_ids
        )
        self._refresh_after_write(kind, project_id, result)
        return result

    def _refresh_after_write(
        self, kind: str, project_id: str | None, result: dict[str, Any]
    ) -> None:
        if kind == "create_project":
            self.refresh_projects()
            self.current_project = result
            self.reload_bom()
        elif project_id == (
            self.current_project["project_id"] if self.current_project is not None else None
        ):
            self.reload_current_project()

    def discard_pending_operation(self, operation_id: str, step_id: str) -> None:
        self._remove_pending(operation_id, step_id)

    def _perform_write(
        self,
        kind: str,
        project_id: str | None,
        payload: dict[str, Any],
        action,
        operation_ids: tuple[str, str] | None = None,
    ) -> Any:
        self._ensure_writable()
        operation_id, step_id = operation_ids or (str(uuid4()), str(uuid4()))
        record = {
            "kind": kind,
            "project_id": project_id,
            "payload": deepcopy(payload),
            "operation_id": operation_id,
            "step_id": step_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        pending = self.local_state.setdefault("pending_operations", [])
        if not any(
            item["operation_id"] == operation_id and item["step_id"] == step_id
            for item in pending
        ):
            pending.append(record)
        self._save_local_state()
        try:
            result = action((operation_id, step_id))
        except ApiError as error:
            if error.code == "client_api_incompatible":
                self.write_block_reason = error.code
            if error.status_code != 0 and error.status_code < 500:
                self._remove_pending(operation_id, step_id)
            raise
        self._remove_pending(operation_id, step_id)
        return result

    def _remove_pending(self, operation_id: str, step_id: str) -> None:
        self.local_state["pending_operations"] = [
            item
            for item in self.local_state.get("pending_operations", [])
            if item["operation_id"] != operation_id or item["step_id"] != step_id
        ]
        self._save_local_state()

    def _ensure_writable(self) -> None:
        if self.offline:
            raise ApiError(0, self.offline_reason or "network_unavailable")
        if self.write_block_reason:
            raise ApiError(403, self.write_block_reason)

    def _save_local_state(self) -> None:
        if self.subject is None:
            return
        self.local_state_store.save_subject(self.subject["subject_id"], self.local_state)

    def _cache_project_context(self) -> None:
        if self.offline or self.current_project is None:
            return
        self.local_state["cached_subject"] = deepcopy(self.subject)
        self.local_state["last_project"] = deepcopy(self.current_project)
        self.local_state["cached_bom"] = deepcopy(self.bom)
        self.local_state["cached_chat"] = deepcopy(self.chat_messages)
        self.local_state["cached_quotes"] = deepcopy(self.quote_state)
        self.local_state["cached_changes"] = deepcopy(
            self.api.list_changes(self.current_project["project_id"])
        )
        self._save_local_state()

    def _clear_memory(self) -> None:
        self.subject = None
        self.projects = []
        self.current_project = None
        self.bom = {"production_set_count": 1, "items": []}
        self.chat_messages = []
        self.quote_state = {
            "current_rule_version": "simulated-v1",
            "current_quote": None,
            "history": [],
            "blocking_fields": [],
            "needs_recalculation": True,
        }
        self.quote_preview = None
        self.quote_options = None
        self._quote_option_operation_ids = {}
        self._pending_chat = None
        self._quote_operation_id = None
        self._quote_step_id = None

    def _use_offline_state(self, error: ApiError) -> None:
        if error.code == "client_api_incompatible":
            self.write_block_reason = error.code
        elif error.status_code != 0 and error.status_code < 500:
            return
        else:
            self.write_block_reason = "offline"
        subject_id = self.local_state_store.active_subject_id()
        if subject_id is None:
            return
        self.local_state_store.set_active_subject_id(subject_id)
        self.local_state = self.local_state_store.load_subject(subject_id)
        cached_subject = self.local_state.get("cached_subject")
        cached_project = self.local_state.get("last_project")
        if not cached_subject:
            return
        self.subject = cached_subject
        self.current_project = deepcopy(cached_project)
        self.projects = []
        if cached_project is not None:
            self.projects.append(
                {
                    "project_id": cached_project["project_id"],
                    "name": cached_project["name"],
                    "version": cached_project.get("version", 0),
                    "offline_cache": True,
                }
            )
        self.bom = deepcopy(self.local_state.get("cached_bom", self.bom))
        self.chat_messages = deepcopy(self.local_state.get("cached_chat", []))
        self.quote_state = deepcopy(self.local_state.get("cached_quotes", self.quote_state))
        self.offline = True
        self.offline_reason = error.code
