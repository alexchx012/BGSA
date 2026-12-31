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
        return project

    def select_project(self, project_id: str) -> dict[str, Any]:
        self.current_project = self.api.get_project(project_id)
        return self.current_project

    def save_project(self, name: str, content: dict[str, Any]) -> dict[str, Any]:
        if self.current_project is None:
            raise RuntimeError("No configuration project is selected")
        self.current_project = self.api.update_project(
            self.current_project["project_id"], name, content
        )
        self.refresh_projects()
        return self.current_project
