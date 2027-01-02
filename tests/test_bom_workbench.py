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


def test_refresh_preserves_unsaved_count_and_ignores_unchanged_legacy_fields(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'legacy-draft.db'}", trial_mode=True)
    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), MemoryCredentialStore())
        workspace.open("Milo")
        project = workspace.create_project("星际贸易")
        workspace.save_draft(project["project_id"], {
            "name": project["name"],
            "brief": "",
            "production_set_count": str(workspace.bom["production_set_count"]),
            "chat_message": "",
        })
        window = WorkbenchWindow(workspace)
        assert window.local_draft_label.text() == "已同步"
        window.production_set_count_input.setText("1234")
        window.reload_bom_button.click()
        assert window.production_set_count_input.text() == "1234"
        assert workspace.bom["production_set_count"] != 1234
        window.chat_input.setPlainText("待确认")
        window.name_input.setText("星际贸易二版")
        window.save_button.click()
        assert workspace.draft_for() == {"chat_message": "待确认", "production_set_count": "1234"}
        window.close()
    application.processEvents()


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
        window.add_component_button.click()
        window.component_category.setCurrentIndex(window.component_category.findText("卡牌"))
        window.component_name_input.setText("Character deck")
        window.component_quantity_input.setText("1")
        window.component_unit.setCurrentIndex(window.component_unit.findText("打"))
        window.component_specifications_input.setPlainText('{"size": "standard"}')
        window.save_component_button.click()

        assert window.bom_table.rowCount() == 1
        assert window.bom_table.item(0, 5).text() == "600 piece"
        assert window.bom_table.item(0, 6).text() == "标准报价规则"
        entry_id = workspace.bom["items"][0]["entry_id"]

        window.name_input.setText("Clockwork Islands revised")
        window.save_button.click()
        assert workspace.api.get_bom(project["project_id"])["items"][0]["entry_id"] == entry_id

        window.add_component_button.click()
        window.component_category.setCurrentIndex(window.component_category.findText("骰子"))
        window.component_name_input.setText("Six-sided die")
        window.component_quantity_input.setText("1")
        window.component_unit.setCurrentIndex(window.component_unit.findText("个"))
        window.component_specifications_input.setPlainText('{"face_count": 6}')
        window.save_component_button.click()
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
        assert window.component_name_input.text() == "Unsaved draft"
        assert workspace.draft_for()["component"]["entry_id"] == entry_id
        assert workspace.api.get_bom(project["project_id"])["items"][0]["entry_id"] == entry_id

        window.bom_table.selectRow(0)
        window.remove_component_button.click()
        assert workspace.bom["items"] == []
        window.close()


def test_new_component_opens_a_blank_form_without_writing_to_the_bom(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'bom-custom-attributes.db'}", trial_mode=True, project_limit=1)
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        workspace.create_project("Clockwork Islands")
        window = WorkbenchWindow(workspace)

        window.component_category.setCurrentText("卡牌")
        window.component_name_input.setText("Character deck")
        window.component_quantity_input.setText("48")
        window.component_specifications_input.setPlainText('{"size": "standard"}')
        window.component_attributes_input.setPlainText('{"thickness": "300gsm"}')
        window.save_component_button.click()

        assert not window.component_name_input.text()
        assert window.bom_table.currentRow() == -1
        window.bom_table.selectRow(0)
        assert "300gsm" in window.component_attributes_input.toPlainText()

        original_version = workspace.current_project["version"]
        window.add_component_button.click()
        assert workspace.current_project["version"] == original_version
        assert window.bom_table.rowCount() == 1
        assert window.bom_table.currentRow() == -1
        assert not window.component_name_input.text()
        assert window.component_specifications_input.toPlainText() == "{}"
        assert window.component_attributes_input.toPlainText() == "{}"

        window.component_specifications_input.setPlainText('{"size": "standard"}')
        window.component_attributes_input.setPlainText('{"thickness": "300gsm"}')
        window.component_category.setCurrentText("骰子")
        assert window.component_specifications_input.toPlainText() == "{}"
        assert window.component_attributes_input.toPlainText() == "{}"
        window.component_name_input.setText("Six-sided die")
        window.component_quantity_input.setText("6")
        window.component_specifications_input.setPlainText('{"face_count": 6, "size": "16 mm", "material": "plastic"}')
        window.save_component_button.click()

        die = next(item for item in workspace.bom["items"] if item["category"] == "die")
        assert die["unpriced_attributes"] == {}
        window.close()

    application.processEvents()


def test_component_draft_targets_original_entry_and_can_clear_saved_values(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'bom-draft-target.db'}", trial_mode=True, project_limit=1)
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        workspace.create_project("Clockwork Islands")
        window = WorkbenchWindow(workspace)

        for name in ("Character deck", "Event deck"):
            window.add_component_button.click()
            window.component_name_input.setText(name)
            window.component_quantity_input.setText("48")
            window.component_specifications_input.setPlainText('{"size": "standard"}')
            window.customer_price_input.setText("0.12")
            window.save_component_button.click()

        first, second = workspace.bom["items"]
        window.bom_table.selectRow(1)
        window.component_name_input.setText("Revised events")
        window.component_specifications_input.setPlainText("{}")
        window.customer_price_input.clear()
        window.close()

        reopened = WorkbenchWindow(workspace)
        assert reopened.bom_table.currentRow() == 1
        assert reopened.component_name_input.text() == "Revised events"
        reopened.save_component_button.click()

        saved_first, saved_second = workspace.bom["items"]
        assert saved_first == first
        assert saved_second["entry_id"] == second["entry_id"]
        assert saved_second["name"] == "Revised events"
        assert saved_second["specifications"] == {}
        assert saved_second["customer_unit_price"] is None
        assert reopened.bom_table.currentRow() == 1
        assert reopened.component_name_input.text() == "Revised events"
        assert workspace.draft_for() == {}
        assert reopened.local_draft_label.text() == "已同步"

        reopened.reload_bom_button.click()
        assert reopened.bom_table.currentRow() == 1
        assert reopened.component_name_input.text() == "Revised events"
        reopened.close()

    application.processEvents()


def test_refresh_keeps_new_component_draft_in_create_mode(tmp_path):
    application = QApplication.instance() or QApplication([])
    app = create_app(f"sqlite:///{tmp_path / 'bom-new-draft-refresh.db'}", trial_mode=True, project_limit=1)
    credentials = MemoryCredentialStore()

    with TestClient(app) as transport:
        workspace = ProjectWorkspace(BgsaApiClient("http://testserver", transport), credentials)
        workspace.open("Milo")
        workspace.create_project("Clockwork Islands")
        window = WorkbenchWindow(workspace)

        window.component_name_input.setText("Character deck")
        window.component_quantity_input.setText("48")
        window.component_specifications_input.setPlainText('{"size": "standard"}')
        window.save_component_button.click()

        window.add_component_button.click()
        window.component_category.setCurrentText("骰子")
        window.component_name_input.setText("Six-sided die")
        window.component_quantity_input.setText("2")
        window.component_specifications_input.setPlainText(
            '{"face_count": 6, "size": "16 mm", "material": "plastic"}'
        )
        window.reload_bom_button.click()

        assert window.bom_table.currentRow() == -1
        assert window.component_inspector_title.text() == "新增条目"
        assert window.component_name_input.text() == "Six-sided die"
        assert workspace.draft_for()["component"]["entry_id"] is None

        window.bom_table.selectRow(0)
        assert window.component_name_input.text() == "Character deck"
        window.production_set_count_input.setText("25")
        window.save_production_count_button.click()

        assert window.bom_table.currentRow() == -1
        assert window.component_inspector_title.text() == "新增条目"
        assert window.component_name_input.text() == "Six-sided die"
        assert workspace.draft_for()["component"]["entry_id"] is None

        window.save_component_button.click()

        assert workspace.bom["items"][0]["category"] == "card"
        assert workspace.bom["items"][0]["name"] == "Character deck"
        assert workspace.bom["items"][0]["quantity_per_set"] == 48
        assert [item["name"] for item in workspace.bom["items"]] == [
            "Character deck",
            "Six-sided die",
        ]
        window.close()

    application.processEvents()
