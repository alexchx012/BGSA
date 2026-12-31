import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fastapi.testclient import TestClient
from PySide6.QtWidgets import QApplication

from bgsa.client.api import BgsaApiClient
from bgsa.client.workbench import ProjectWorkspace
from bgsa.client.window import WorkbenchWindow
from bgsa.server.app import create_app


class MemoryCredentialStore:
    def __init__(self):
        self.token = None

    def load(self):
        return self.token

    def save(self, token):
        self.token = token


def test_customer_can_edit_reload_and_remove_server_authoritative_bom(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'bom-workbench.db'}", trial_mode=True, project_limit=1)
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        project = workspace.create_project("Clockwork Islands")
        window = WorkbenchWindow(workspace)

        window.production_set_count_input.setText("50")
        window.save_production_count_button.click()
        window.component_category.setCurrentIndex(window.component_category.findText("卡牌"))
        window.component_name_input.setText("Character deck")
        window.component_quantity_input.setText("1")
        window.component_unit.setCurrentIndex(window.component_unit.findText("打"))
        window.component_specifications_input.setPlainText('{"size": "standard"}')
        window.add_component_button.click()

        assert window.bom_table.rowCount() == 1
        assert window.bom_table.item(0, 5).text() == "600 piece"
        assert window.bom_table.item(0, 6).text() == "标准报价规则"
        entry_id = workspace.bom["items"][0]["entry_id"]

        window.name_input.setText("Clockwork Islands revised")
        window.save_button.click()
        assert workspace.api.get_bom(project["project_id"])["items"][0]["entry_id"] == entry_id

        window.component_category.setCurrentIndex(window.component_category.findText("骰子"))
        window.component_name_input.setText("Six-sided die")
        window.component_quantity_input.setText("1")
        window.component_unit.setCurrentIndex(window.component_unit.findText("个"))
        window.component_specifications_input.setPlainText('{"face_count": 6}')
        window.add_component_button.click()
        assert window.bom_table.rowCount() == 2
        window.bom_table.selectRow(1)
        window.remove_component_button.click()
        assert window.bom_table.rowCount() == 1

        window.production_set_count_input.setText("100")
        window.save_production_count_button.click()
        assert workspace.bom["production_set_count"] == 100
        assert window.bom_table.item(0, 5).text() == "1200 piece"

        window.bom_table.selectRow(0)
        window.component_name_input.setText("Main character deck")
        window.component_quantity_input.setText("2")
        window.component_unit.setCurrentIndex(window.component_unit.findText("个"))
        window.save_component_button.click()
        assert workspace.bom["items"][0]["name"] == "Main character deck"
        assert workspace.bom["items"][0]["total_quantity"] == 200

        window.component_name_input.setText("Unsaved draft")
        window.reload_bom_button.click()
        assert window.component_name_input.text() == "Main character deck"
        assert workspace.api.get_bom(project["project_id"])["items"][0]["entry_id"] == entry_id

        window.bom_table.selectRow(0)
        window.remove_component_button.click()
        assert workspace.bom["items"] == []
        window.close()

    application.processEvents()
