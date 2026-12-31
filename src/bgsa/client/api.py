from typing import Any
from uuid import uuid4

import httpx

from bgsa.api_contract import CLIENT_API_VERSION_HEADER
from bgsa.client.settings import CLIENT_API_VERSION


class ApiError(RuntimeError):
    def __init__(self, status_code: int, code: str, detail: dict[str, Any] | None = None):
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.detail = detail or {}


class BgsaApiClient:
    def __init__(
        self,
        base_url: str,
        transport: Any | None = None,
        client_api_version: int = CLIENT_API_VERSION,
    ):
        self.access_token: str | None = None
        self.api_compatible: bool | None = None
        self.client_api_version = client_api_version
        self._transport = transport or httpx.Client(base_url=base_url.rstrip("/"), timeout=15)
        self._owns_transport = transport is None

    def check_compatibility(self, client_api_version: int) -> dict[str, Any]:
        self.client_api_version = client_api_version
        try:
            version = self._request("GET", "/version")
        except ApiError as error:
            self.api_compatible = False
            if error.status_code == 404:
                raise ApiError(426, "client_api_incompatible") from error
            raise
        supported = (
            version.get("minimum_client_api_version", client_api_version + 1)
            <= client_api_version
            <= version.get("maximum_client_api_version", 0)
        )
        self.api_compatible = supported
        if not supported:
            raise ApiError(426, "client_api_incompatible", version)
        return version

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

    def create_project(
        self,
        name: str,
        content: dict[str, Any],
        operation_ids: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST", "/projects", {"name": name, "content": content}, operation_ids
        )

    def get_project(self, project_id: str) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}")

    def get_operation(self, operation_id: str) -> dict[str, Any]:
        return self._request("GET", f"/operations/{operation_id}")

    def update_project(
        self,
        project_id: str,
        expected_version: int,
        changes: dict[str, Any],
        operation_ids: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "PATCH",
            f"/projects/{project_id}",
            {"expected_version": expected_version, **changes},
            operation_ids,
        )

    def get_bom(self, project_id: str) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}/bom")

    def get_quotes(self, project_id: str) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}/quotes")

    def get_chat(self, project_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/projects/{project_id}/chat")

    def send_chat_message(
        self,
        project_id: str,
        message: str,
        expected_version: int,
        operation_ids: tuple[str, str],
    ) -> dict[str, Any]:
        try:
            return self._request(
                "POST",
                f"/projects/{project_id}/chat",
                {"message": message, "expected_version": expected_version},
                operation_ids,
            )
        except ApiError as error:
            if error.detail.get("failed") and "answer" in error.detail:
                return error.detail
            raise

    def preview_quote(self, project_id: str, expected_version: int) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/projects/{project_id}/quotes/preview",
            {"expected_version": expected_version},
        )

    def create_quote(
        self,
        project_id: str,
        expected_version: int,
        operation_id: str,
        step_id: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/projects/{project_id}/quotes",
            {"expected_version": expected_version},
            (operation_id, step_id),
        )

    def preview_quote_options(
        self,
        project_id: str,
        expected_version: int,
        hard_constraints: dict[str, dict[str, Any]],
        budget_total_fen: int | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/projects/{project_id}/quote-options/preview",
            {
                "expected_version": expected_version,
                "hard_constraints": hard_constraints,
                "budget_total_fen": budget_total_fen,
            },
        )

    def apply_quote_option(
        self,
        project_id: str,
        level: str,
        rule_version: str,
        expected_version: int,
        hard_constraints: dict[str, dict[str, Any]],
        budget_total_fen: int | None,
        accept_budget_conflict: bool,
        operation_id: str,
        step_id: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/projects/{project_id}/quote-options/{level}/apply",
            {
                "rule_version": rule_version,
                "expected_version": expected_version,
                "hard_constraints": hard_constraints,
                "budget_total_fen": budget_total_fen,
                "accept_budget_conflict": accept_budget_conflict,
            },
            (operation_id, step_id),
        )

    def update_bom(
        self,
        project_id: str,
        production_set_count: int,
        expected_version: int,
        operation_ids: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "PATCH",
            f"/projects/{project_id}/bom",
            {
                "expected_version": expected_version,
                "production_set_count": production_set_count,
            },
            operation_ids,
        )

    def create_component(
        self,
        project_id: str,
        component: dict[str, Any],
        expected_version: int,
        operation_ids: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        payload = {"expected_version": expected_version, **component}
        return self._request(
            "POST", f"/projects/{project_id}/components", payload, operation_ids
        )

    def update_component(
        self,
        project_id: str,
        entry_id: str,
        component: dict[str, Any],
        expected_version: int,
        operation_ids: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        payload = {"expected_version": expected_version, **component}
        return self._request(
            "PATCH",
            f"/projects/{project_id}/components/{entry_id}",
            payload,
            operation_ids,
        )

    def remove_component(
        self,
        project_id: str,
        entry_id: str,
        expected_version: int,
        operation_ids: tuple[str, str] | None = None,
    ) -> None:
        self._request(
            "DELETE",
            f"/projects/{project_id}/components/{entry_id}?expected_version={expected_version}",
            operation_ids=operation_ids,
        )

    def list_changes(self, project_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/projects/{project_id}/changes")

    def undo_change(
        self,
        project_id: str,
        change_version: int,
        expected_version: int,
        operation_ids: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/projects/{project_id}/changes/{change_version}/undo",
            {"expected_version": expected_version},
            operation_ids,
        )

    def close(self) -> None:
        if self._owns_transport:
            self._transport.close()

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        operation_ids: tuple[str, str] | None = None,
    ) -> Any:
        if method in {"POST", "PATCH", "PUT", "DELETE"} and self.api_compatible is False:
            raise ApiError(426, "client_api_incompatible")
        headers = {}
        if method in {"POST", "PATCH", "PUT", "DELETE"}:
            headers[CLIENT_API_VERSION_HEADER] = str(self.client_api_version)
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if method in {"POST", "PATCH", "PUT", "DELETE"}:
            operation_id, step_id = operation_ids or (str(uuid4()), str(uuid4()))
            headers["X-Operation-Id"] = operation_id
            headers["Idempotency-Key"] = step_id
        try:
            response = self._transport.request(method, path, json=payload, headers=headers)
        except httpx.TimeoutException as error:
            raise ApiError(0, "request_timeout") from error
        except httpx.ConnectError as error:
            raise ApiError(0, "service_unavailable") from error
        except httpx.TransportError as error:
            raise ApiError(0, "network_unavailable") from error
        if response.is_error:
            try:
                body = response.json()
                detail = body.get("detail", body) if isinstance(body, dict) else {}
                code = (
                    detail.get("code", "request_failed")
                    if isinstance(detail, dict)
                    else "request_failed"
                )
            except (KeyError, TypeError, ValueError):
                detail = {}
                code = "request_failed"
            if response.status_code >= 500:
                code = "service_unavailable"
            if response.status_code == 426 and code == "client_api_incompatible":
                self.api_compatible = False
            raise ApiError(response.status_code, code, detail)
        if response.status_code == 204:
            return None
        return response.json()
