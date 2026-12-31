from typing import Any

from bgsa.client.api import BgsaApiClient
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
        else:
            self.bom = self.api.get_bom(self.current_project["project_id"])
        return self.bom

    def update_production_set_count(self, count: int) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        self.bom = self.api.update_bom(self.current_project["project_id"], count)
        return self.bom

    def create_component(self, component: dict[str, Any]) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        created = self.api.create_component(self.current_project["project_id"], component)
        self.reload_bom()
        return created

    def update_component(self, entry_id: str, component: dict[str, Any]) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        updated = self.api.update_component(
            self.current_project["project_id"], entry_id, component
        )
        self.reload_bom()
        return updated

    def remove_component(self, entry_id: str) -> None:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        self.api.remove_component(self.current_project["project_id"], entry_id)
        self.reload_bom()

    def save_project(self, name: str, content: dict[str, Any]) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        latest_project = self.api.get_project(self.current_project["project_id"])
        updated_content = dict(latest_project.get("content", {}))
        updated_content.update(content)
        self.current_project = self.api.update_project(
            self.current_project["project_id"], name, updated_content
        )
        self.refresh_projects()
        return self.current_project
