import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from bgsa.client.workbench import ProjectWorkspace
from bgsa.client.window import WorkbenchWindow


def test_customer_can_preview_confirm_and_view_quote_history():
    application = QApplication.instance() or QApplication([])
    api = MemoryQuoteApi()
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    workspace.current_project = api.project
    workspace.projects = [api.project]
    workspace.bom = {"production_set_count": 1000, "items": []}
    window = WorkbenchWindow(workspace)

    window.preview_quote_button.click()

    assert "报价预览" in window.quote_status_label.text()
    assert window.confirm_quote_button.isEnabled()
    assert window.quote_history_table.rowCount() == 0

    window.confirm_quote_button.click()

    assert window.quote_history_table.rowCount() == 1
    assert window.quote_history_table.item(0, 2).text() == "¥1,234.56"
    assert window.quote_history_table.item(0, 4).text() == "当前报价"
    assert "当前报价规则版本：simulated-v1" in window.quote_rule_version_label.text()
    assert window.quote_detail_table.rowCount() == 1
    assert window.quote_detail_table.item(0, 6).text() == "¥1,234.56"
    assert window.statusBar().currentMessage() == "报价版本已保存到服务端"
    assert api.create_request["operation_id"]
    assert api.create_request["step_id"]
    window.close()
    application.processEvents()


class MemoryCredentialStore:
    def load(self):
        return None

    def save(self, token):
        pass


class MemoryQuoteApi:
    def __init__(self):
        self.project = {
            "project_id": "project-1",
            "name": "Clockwork Islands",
            "version": 5,
            "content": {},
        }
        self.quote = {
            "quote_id": "quote-1",
            "rule_version": "simulated-v1",
            "currency": "CNY",
            "total_fen": 123456,
            "per_set_fen": 123,
            "created_at": "2026-12-31T00:00:00+00:00",
            "project_version": 6,
            "line_items": [
                {
                    "name": "Character deck",
                    "total_quantity": 12000,
                    "base_unit_price_fen": 18,
                    "specification_factor": "1.15",
                    "average_unit_price_fen": 20,
                    "quantity_tiers": [
                        {"first_set": 1, "last_set": 999, "factor": "1"},
                        {"first_set": 1000, "last_set": 1000, "factor": "0.96"},
                    ],
                    "setup_fee_fen": 15000,
                    "line_total_fen": 123456,
                    "assumptions": [],
                }
            ],
        }
        self.create_request = None

    def get_project(self, project_id):
        return self.project

    def list_changes(self, project_id):
        return []

    def get_quotes(self, project_id):
        history = [] if self.create_request is None else [{**self.quote, "is_current": True}]
        return {
            "project_version": self.project["version"],
            "current_rule_version": "simulated-v1",
            "current_quote": history[0] if history else None,
            "history": history,
            "blocking_fields": [],
            "needs_recalculation": not history,
        }

    def preview_quote(self, project_id, expected_version):
        return {**self.quote, "project_version": expected_version, "is_preview": True}

    def create_quote(self, project_id, expected_version, operation_id, step_id):
        self.create_request = {
            "operation_id": operation_id,
            "step_id": step_id,
            "expected_version": expected_version,
        }
        self.project["version"] = expected_version + 1
        return {**self.quote, "project_version": self.project["version"], "is_current": True}
