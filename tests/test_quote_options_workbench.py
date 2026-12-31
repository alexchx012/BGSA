import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fastapi.testclient import TestClient
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from bgsa.client.api import BgsaApiClient
from bgsa.client.window import WorkbenchWindow
from bgsa.client.workbench import ProjectWorkspace
from bgsa.server.app import create_app


def test_customer_can_lock_requirements_compare_and_apply_a_quote_option(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'quote-options-workbench.db'}", trial_mode=True)

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), MemoryCredentialStore()
        )
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands")
        workspace.create_component(
            {
                "category": "card",
                "name": "Character cards",
                "quantity_per_set": 40,
                "specifications": {
                    "size": "standard",
                    "material": "linen",
                    "finish": "matte",
                },
            }
        )
        window = WorkbenchWindow(workspace)
        size_row = next(
            row
            for row in range(window.option_constraints_table.rowCount())
            if window.option_constraints_table.item(row, 2).data(Qt.ItemDataRole.UserRole)
            == "size"
        )
        window.option_constraints_table.item(size_row, 4).setCheckState(
            Qt.CheckState.Checked
        )
        window.option_budget_input.setText("0.01")
        version_before_preview = workspace.current_project["version"]

        window.preview_options_button.click()

        version_after_preview = workspace.api.get_project(project["project_id"])["version"]
        assert window.quote_options_table.rowCount() == 3
        assert "size" not in {
            change["field"]
            for change in workspace.quote_options["options"][0]["changes"]
        }
        assert version_after_preview == version_before_preview
        assert window.accept_budget_conflict_checkbox.isEnabled()

        window.apply_quote_option_button.click()
        assert "请勾选确认" in window.statusBar().currentMessage()
        window.accept_budget_conflict_checkbox.setChecked(True)
        window.apply_quote_option_button.click()

        applied_project = workspace.api.get_project(project["project_id"])
        applied_bom = workspace.api.get_bom(project["project_id"])
        quote_state = workspace.api.get_quotes(project["project_id"])

    assert applied_project["version"] == version_before_preview + 1
    assert applied_bom["items"][0]["specifications"]["size"] == "standard"
    assert applied_bom["items"][0]["specifications"]["material"] == "paper"
    locked_row = next(
        row
        for row in range(window.option_constraints_table.rowCount())
        if window.option_constraints_table.item(row, 2).data(Qt.ItemDataRole.UserRole)
        == "size"
    )
    assert (
        window.option_constraints_table.item(locked_row, 4).checkState()
        == Qt.CheckState.Checked
    )
    assert quote_state["current_quote"] is not None
    assert window.statusBar().currentMessage().startswith("已应用经济型方案")
    window.close()
    application.processEvents()


def test_rule_change_after_preview_requires_customer_to_preview_again(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(
        f"sqlite:///{tmp_path / 'quote-options-rule-change.db'}",
        trial_mode=True,
        admin_username="admin",
        admin_initial_password="initial-password-options-ui",
    )

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(
            BgsaApiClient("http://testserver", transport), MemoryCredentialStore()
        )
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands")
        workspace.create_component(
            {
                "category": "card",
                "name": "Character cards",
                "quantity_per_set": 40,
                "specifications": {"size": "standard", "material": "linen"},
            }
        )
        window = WorkbenchWindow(workspace)
        window.preview_options_button.click()
        version_after_preview = workspace.current_project["version"]

        admin_login = transport.post(
            "/admin/auth/session",
            json={"username": "admin", "password": "initial-password-options-ui"},
        ).json()
        admin_headers = {"Authorization": f"Bearer {admin_login['access_token']}"}
        password_change = transport.post(
            "/admin/auth/password",
            headers=admin_headers,
            json={
                "current_password": "initial-password-options-ui",
                "new_password": "new-secure-password-options-ui",
            },
        )
        assert password_change.status_code == 204
        rules = transport.get("/admin/quote-rules", headers=admin_headers).json()
        draft = rules["draft_rules"]
        draft["base_unit_price_fen"]["card"] *= 2
        assert transport.put(
            "/admin/quote-rules/draft",
            headers=admin_headers,
            json={"rules": draft},
        ).status_code == 200
        assert transport.post(
            "/admin/quote-rules/preview", headers=admin_headers, json={}
        ).status_code == 200
        assert transport.post(
            "/admin/quote-rules/publish", headers=admin_headers, json={}
        ).status_code == 201

        window.apply_quote_option_button.click()
        project_after_conflict = workspace.api.get_project(project["project_id"])
        quote_state = workspace.api.get_quotes(project["project_id"])

    assert "报价规则已更新" in window.statusBar().currentMessage()
    assert workspace.quote_options is None
    assert window.quote_options_table.rowCount() == 0
    assert project_after_conflict["version"] == version_after_preview
    assert quote_state["history"] == []
    window.close()
    application.processEvents()


class MemoryCredentialStore:
    def load(self):
        return None

    def save(self, token):
        pass
