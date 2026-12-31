import httpx
import pytest

from bgsa.client.api import ApiError, BgsaApiClient
from bgsa.client.workbench import ProjectWorkspace


def test_quote_confirmation_sends_expected_version_and_stable_write_headers():
    transport = RecordingTransport()
    api = BgsaApiClient("https://example.test", transport)
    api.access_token = "subject-token"

    result = api.create_quote("project-1", 4, "operation-1", "step-1")

    assert result["quote_id"] == "quote-1"
    assert transport.method == "POST"
    assert transport.path == "/projects/project-1/quotes"
    assert transport.payload == {"expected_version": 4}
    assert transport.headers == {
        "Authorization": "Bearer subject-token",
        "X-Client-API-Version": "1",
        "X-Operation-Id": "operation-1",
        "Idempotency-Key": "step-1",
    }


def test_unknown_quote_result_keeps_identifiers_for_safe_retry():
    api = UncertainQuoteApi()
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    workspace.current_project = api.project

    workspace.preview_quote()
    with pytest.raises(ApiError, match="network_unavailable"):
        workspace.confirm_quote()
    first_operation = api.requests[0]

    workspace.confirm_quote()
    second_operation = api.requests[1]

    assert first_operation == second_operation


class RecordingTransport:
    def request(self, method, path, json=None, headers=None):
        self.method = method
        self.path = path
        self.payload = json
        self.headers = headers
        return httpx.Response(201, json={"quote_id": "quote-1"})


class MemoryCredentialStore:
    def load(self):
        return None

    def save(self, token):
        pass


class UncertainQuoteApi:
    def __init__(self):
        self.project = {"project_id": "project-1", "name": "Project", "version": 7}
        self.requests = []
        self.fail_once = True

    def get_project(self, project_id):
        return self.project

    def preview_quote(self, project_id, expected_version):
        return {"project_version": expected_version, "total_fen": 1000, "line_items": []}

    def create_quote(self, project_id, expected_version, operation_id, step_id):
        self.requests.append((expected_version, operation_id, step_id))
        if self.fail_once:
            self.fail_once = False
            raise ApiError(0, "network_unavailable")
        return {"quote_id": "quote-1"}

    def get_quotes(self, project_id):
        return {
            "project_version": self.project["version"],
            "current_quote": {"quote_id": "quote-1"},
            "history": [{"quote_id": "quote-1"}],
            "blocking_fields": [],
            "needs_recalculation": False,
        }
