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

    assert window.confirm_quote_button.text() == "保存本次报价"
    assert window.quote_history_table.columnCount() == 4
    assert [
        window.quote_history_table.horizontalHeaderItem(index).text()
        for index in range(window.quote_history_table.columnCount())
    ] == ["报价时间", "整批总价", "平均单套价", "状态"]

    window.preview_quote_button.click()

    assert "报价预览" in window.quote_status_label.text()
    assert "模拟" not in window.quote_status_label.text()
    assert "simulated-v1" not in window.quote_status_label.text()
    assert window.confirm_quote_button.isEnabled()
    assert window.quote_history_table.rowCount() == 0
    assert window.statusBar().currentMessage() == "报价预览已生成，保存本次报价后会写入历史"

    window.confirm_quote_button.click()

    assert window.quote_history_table.rowCount() == 1
    assert window.quote_history_table.item(0, 1).text() == "¥1,234.56"
    assert window.quote_history_table.item(0, 3).text() == "当前报价"
    assert "模拟" not in window.quote_status_label.text()
    assert "simulated-v1" not in window.quote_status_label.text()
    assert window.quote_detail_table.rowCount() == 1
    assert window.quote_detail_table.item(0, 6).text() == "¥1,234.56"
    assert window.statusBar().currentMessage() == "报价已保存到服务端"
    assert api.create_request["operation_id"]
    assert api.create_request["step_id"]
    window.close()
    application.processEvents()


def test_other_component_form_collects_unit_customer_price_and_explicit_exclusion():
    application = QApplication.instance() or QApplication([])
    workspace = ProjectWorkspace(MemoryQuoteApi(), MemoryCredentialStore())
    workspace.current_project = workspace.api.project
    workspace.bom = {
        "production_set_count": 1,
        "items": [
            {
                "entry_id": "other-1",
                "category": "other",
                "name": "Insert tray",
                "quantity_per_set": 2,
                "quantity_unit": "box",
                "total_quantity": 2,
                "specifications": {"description": "Molded plastic"},
                "unpriced_attributes": {},
                "customer_unit_price": {
                    "amount": "0.08",
                    "currency": "CNY",
                    "unit": "box",
                    "source": "customer",
                },
                "excluded_from_quote": False,
            }
        ],
    }
    workspace.quote_state = {
        "current_quote": None,
        "history": [
            {
                "quote_id": "partial-quote",
                "created_at": "2026-12-31T00:00:00+00:00",
                "rule_version": "simulated-v1",
                "total_fen": 100,
                "per_set_fen": 100,
                "is_current": False,
                "is_partial": True,
                "line_items": [
                    {
                        "name": "Insert tray",
                        "total_quantity": 2,
                        "quantity_unit": "box",
                        "line_total_fen": 0,
                        "included_in_quote": False,
                        "pricing_status": "excluded_by_customer",
                        "reason": "客户明确排除于本次报价",
                        "assumptions": [],
                    }
                ],
            }
        ],
        "blocking_fields": [],
    }
    window = WorkbenchWindow(workspace)
    assert window.bom_table.item(0, 6).text() == "客户提供 0.08 CNY/box"
    assert window.quote_history_table.item(0, 3).text() == "历史部分报价"
    assert "已排除" in window.quote_detail_table.item(0, 7).text()

    window.component_category.setCurrentText("其他配件")
    window.component_name_input.setText("Insert tray")
    window.component_quantity_input.setText("2")
    window.component_unit_input.setText("box")
    window.customer_price_input.setText("0.08")
    window.customer_price_currency.setCurrentText("CNY")
    window.quote_unit_input.setText("box")
    window.exclude_from_quote_input.setChecked(True)

    payload = window._component_payload(2)

    assert payload["category"] == "other"
    assert payload["quantity_unit"] == "box"
    assert payload["customer_unit_price"] == {
        "amount": "0.08",
        "currency": "CNY",
        "unit": "box",
    }
    assert payload["excluded_from_quote"] is True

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
