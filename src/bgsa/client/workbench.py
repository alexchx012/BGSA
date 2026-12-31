from typing import Any
from uuid import uuid4

from bgsa.client.api import ApiError, BgsaApiClient
from bgsa.client.credentials import SubjectCredentialStore


class SubjectCredentialRequired(RuntimeError):
    pass


class ProjectWorkspace:
    def __init__(self, api: BgsaApiClient, credentials: SubjectCredentialStore):
        self.api = api
        self.credentials = credentials
        self.subject: dict[str, Any] | None = None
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
        if token is None:
            if nickname is None and access_key is None:
                raise SubjectCredentialRequired
            started = self.api.start_session(nickname, access_key)
            self.credentials.save(started["access_token"])
        else:
            self.api.access_token = token

        self.subject = self.api.get_subject()
        self.refresh_projects()
        if self.projects:
            self.select_project(self.projects[0]["project_id"])

    def authorize_with_key(self, access_key: str) -> None:
        started = self.api.start_session(access_key=access_key)
        self.credentials.save(started["access_token"])
        self.subject = self.api.get_subject()
        self.current_project = None
        self._pending_chat = None
        self.refresh_projects()
        if self.projects:
            self.select_project(self.projects[0]["project_id"])

    def refresh_projects(self) -> list[dict[str, Any]]:
        self.projects = self.api.list_projects()
        current_id = self.current_project["project_id"] if self.current_project else None
        if not any(project["project_id"] == current_id for project in self.projects):
            self.current_project = None
        return self.projects

    def create_project(self, name: str, brief: str = "") -> dict[str, Any]:
        project = self.api.create_project(name, {"brief": brief})
        self.refresh_projects()
        self.current_project = project
        self.reload_bom()
        return project

    def select_project(self, project_id: str) -> dict[str, Any]:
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
        try:
            result = self.api.send_chat_message(
                self.current_project["project_id"],
                message,
                expected_version,
                (operation_id, step_id),
            )
        except ApiError as error:
            if error.status_code != 0:
                self._pending_chat = None
            raise
        self._pending_chat = None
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
        quote = self.api.create_quote(
            project_id,
            self.quote_preview["project_version"],
            self._quote_operation_id,
            self._quote_step_id,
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
        self.bom = self.api.update_bom(
            self.current_project["project_id"], count, version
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
        created = self.api.create_component(
            self.current_project["project_id"], component, version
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
        updated = self.api.update_component(
            self.current_project["project_id"], entry_id, component, version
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
        self.api.remove_component(self.current_project["project_id"], entry_id, version)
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
        self.current_project = self.api.update_project(
            self.current_project["project_id"],
            version,
            changes,
        )
        self.refresh_projects()
        return self.current_project

    def reload_current_project(self) -> dict[str, Any] | None:
        if self.current_project is None:
            return None
        project_id = self.current_project["project_id"]
        self.current_project = self.api.get_project(project_id)
        self.reload_bom()
        self.refresh_projects()
        return self.current_project

    def list_changes(self) -> list[dict[str, Any]]:
        if self.current_project is None:
            return []
        return self.api.list_changes(self.current_project["project_id"])

    def undo_change(
        self, change_version: int, expected_version: int | None = None
    ) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        version = (
            self.current_project["version"] if expected_version is None else expected_version
        )
        self.current_project = self.api.undo_change(
            self.current_project["project_id"], change_version, version
        )
        self.reload_bom()
        self.refresh_projects()
        return self.current_project
