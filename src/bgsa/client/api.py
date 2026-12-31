from typing import Any

import httpx


class ApiError(RuntimeError):
    def __init__(self, status_code: int, code: str):
        super().__init__(code)
        self.status_code = status_code
        self.code = code


class BgsaApiClient:
    def __init__(self, base_url: str, transport: Any | None = None):
        self.access_token: str | None = None
        self._transport = transport or httpx.Client(base_url=base_url.rstrip("/"), timeout=15)
        self._owns_transport = transport is None

    def start_session(
        self, nickname: str | None = None, access_key: str | None = None
    ) -> dict[str, Any]:
        payload = {}
        if nickname is not None:
            payload["nickname"] = nickname
        if access_key is not None:
            payload["access_key"] = access_key
        session = self._request("POST", "/auth/session", payload)
        self.access_token = session["access_token"]
        return session

    def get_subject(self) -> dict[str, Any]:
        return self._request("GET", "/me")

    def list_projects(self) -> list[dict[str, Any]]:
        return self._request("GET", "/projects")

    def create_project(self, name: str, content: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/projects", {"name": name, "content": content})

    def get_project(self, project_id: str) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}")

    def update_project(
        self, project_id: str, name: str, content: dict[str, Any]
    ) -> dict[str, Any]:
        return self._request(
            "PATCH",
            f"/projects/{project_id}",
            {"name": name, "content": content},
        )

    def close(self) -> None:
        if self._owns_transport:
            self._transport.close()

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        headers = {}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        response = self._transport.request(method, path, json=payload, headers=headers)
        if response.is_error:
            try:
                code = response.json()["detail"]["code"]
            except (KeyError, TypeError, ValueError):
                code = "request_failed"
            raise ApiError(response.status_code, code)
        return response.json()
