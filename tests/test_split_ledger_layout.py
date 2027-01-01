import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QLabel,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QToolBar,
)
from fluentqt import (
    Button,
    Card,
    CheckBox,
    ComboBox,
    LineEdit,
    ProgressBar,
    ScrollView,
    TextEdit,
    ToggleButton,
    Window,
)

from bgsa.client.local_state import InMemoryLocalStateStore
from bgsa.client.settings import SERVICE_URL, TEST_BUILD_LABEL
import bgsa.client.window as window_module
from bgsa.client.window import WorkbenchWindow
from bgsa.client.workbench import ProjectWorkspace


class MemoryCredentialStore:
    """In-memory credential store stub for offscreen window tests."""

    def load(self):
        """Return no stored token by default."""
        return None

    def save(self, token):
        """Accept saved tokens without touching disk."""
        pass


class StubWorkbenchApi:
    """Minimal API stub supporting project, BOM, chat, and quote state inspection."""

    def __init__(self):
        """Initialize a sample project and quote fixture."""
        self.project = {
            "project_id": "project-1",
            "name": "群岛探险",
            "version": 3,
            "content": {"brief": "2-4人海岛探索桌游"},
        }
        self.quote = {
            "quote_id": "quote-1",
            "rule_version": "simulated-v1",
            "currency": "CNY",
            "total_fen": 3833260,
            "per_set_fen": 3833,
            "created_at": "2026-12-31T08:30:00+00:00",
            "project_version": 3,
            "line_items": [
                {
                    "name": "主卡牌",
                    "total_quantity": 54000,
                    "base_unit_price_fen": 18,
                    "specification_factor": "1.15",
                    "average_unit_price_fen": 20,
                    "quantity_tiers": [
                        {"first_set": 1, "last_set": 999, "factor": "1"},
                    ],
                    "setup_fee_fen": 15000,
                    "line_total_fen": 3833260,
                    "assumptions": [],
                }
            ],
        }
        self.saved = False

    def get_project(self, project_id):
        """Return the active stub project."""
        return self.project

    def list_changes(self, project_id):
        """Return an empty change list."""
        return []

    def get_quotes(self, project_id):
        """Return current quote state reflecting whether a quote has been confirmed."""
        history = [{**self.quote, "is_current": True}] if self.saved else []
        return {
            "project_version": self.project["version"],
            "current_rule_version": "simulated-v1",
            "current_quote": history[0] if history else None,
            "history": history,
            "blocking_fields": [],
            "needs_recalculation": not history,
        }

    def preview_quote(self, project_id, expected_version):
        """Return an unsaved preview quote."""
        return {**self.quote, "project_version": expected_version, "is_preview": True}

    def create_quote(self, project_id, expected_version, operation_id, step_id):
        """Confirm the quote and increment the project version."""
        self.saved = True
        self.project["version"] = expected_version + 1
        return {**self.quote, "project_version": self.project["version"], "is_current": True}


def _ensure_app() -> QApplication:
    """Return the active QApplication instance."""
    return QApplication.instance() or QApplication([])


def _build_window() -> tuple[QApplication, WorkbenchWindow, ProjectWorkspace, StubWorkbenchApi]:
    """Create a WorkbenchWindow populated with a single project and BOM."""
    app = _ensure_app()
    api = StubWorkbenchApi()
    workspace = ProjectWorkspace(api, MemoryCredentialStore())
    workspace.subject = {"subject_id": "sub-1", "nickname": "Milo"}
    workspace.current_project = api.project
    workspace.projects = [api.project]
    workspace.bom = {
        "production_set_count": 1000,
        "items": [
            {
                "entry_id": "card-1",
                "category": "card",
                "name": "主卡牌",
                "quantity_per_set": 54,
                "quantity_unit": "piece",
                "total_quantity": 54000,
                "specifications": {"size": "standard", "material": "linen"},
                "unpriced_attributes": {"corner": "round"},
                "excluded_from_quote": False,
            }
        ],
    }
    workspace.quote_state = {
        "current_rule_version": "simulated-v1",
        "current_quote": None,
        "history": [],
        "blocking_fields": [],
        "needs_recalculation": True,
    }
    window = WorkbenchWindow(workspace)
    return app, window, workspace, api


def test_split_ledger_geometry_flat_tabs_drawer_and_chrome():
    """Verify Split Ledger two-pane geometry, four flat tabs, collapsible drawer, and status chrome."""
    app, window, _workspace, _api = _build_window()
    window.show()
    app.processEvents()

    assert window.width() == 1380
    assert window.height() == 840
    assert window.minimumWidth() == 1120
    assert window.minimumHeight() == 700

    assert isinstance(window.main_splitter, QSplitter)
    assert window.main_splitter.count() == 2
    left_size, right_size = window.main_splitter.sizes()
    ratio = left_size / (left_size + right_size)
    assert 0.38 <= ratio <= 0.46

    assert window.pages.objectName() == "LedgerTabs"
    assert window.pages.count() == 4
    tab_titles = [window.pages.tabText(i) for i in range(window.pages.count())]
    assert tab_titles == ["BOM 与规格", "三档方案", "报价明细与历史", "配置变更记录"]
    nested_tabs = window.pages.findChildren(QTabWidget)
    assert nested_tabs == []

    assert window.project_drawer.objectName() == "ProjectDrawer"
    assert window.project_drawer.isHidden() is True
    window.project_info_button.click()
    assert window.project_drawer.isHidden() is False
    window.project_info_button.click()
    assert window.project_drawer.isHidden() is True

    assert window.alert_bar.objectName() == "AlertBar"
    assert window.alert_bar.isHidden() is True
    assert window.connection_badge.objectName() == "ConnectionBadge"
    assert window.connection_badge.property("state") == "ok"
    assert window.beta_badge.objectName() == "BetaBadge"
    assert window.beta_badge.text() == TEST_BUILD_LABEL
    assert window.service_url_label.text() == SERVICE_URL
    assert isinstance(window, Window)
    assert window.top_bar.objectName() == "TopToolbar"
    assert window.findChildren(QToolBar) == []
    assert window.top_bar.height() >= 58
    assert isinstance(window.project_selector, ComboBox)
    assert isinstance(window.create_button, Button)
    assert isinstance(window.project_info_button, ToggleButton)
    assert isinstance(window.subject_button, Button)
    assert isinstance(window.quote_banner, Card)
    assert isinstance(window.completeness_bar, ProgressBar)
    assert isinstance(window.chat_privacy_acknowledgement, CheckBox)
    assert isinstance(window.chat_input, TextEdit)
    assert window.chat_input.isAutoResizeEnabled() is False
    assert window.chat_input.minimumHeight() == 64
    assert window.chat_input.maximumHeight() == 96
    assert window.completeness_bar.height() <= 12
    assert window.window_title_label.text() == window.windowTitle()
    assert isinstance(window.production_set_count_input, LineEdit)
    assert isinstance(window.pages.widget(1), ScrollView)
    assert window.pending_operation_button.isHidden() is True
    assert not hasattr(window, "rounds_tag")
    assert window.toolbar_undo_button.text() == "撤销"
    assert window.toolbar_undo_button.isEnabled() is False
    assert WorkbenchWindow.category_key_to_label["card"] == "卡牌"
    assert hasattr(window, "_build_workspace")
    assert hasattr(window, "_build_project_drawer")
    assert hasattr(window, "_build_chat_panel")
    assert hasattr(window, "_refresh_ledger_views")

    window.close()
    app.processEvents()


def test_chat_panel_header_uses_concise_title_without_rounds_tag():
    """Verify left chat panel title is 'AI 对话' and no '≤5 轮工具' tag is rendered."""
    app, window, _workspace, _api = _build_window()
    left_pane = window.main_splitter.widget(0)
    label_texts = [label.text() for label in left_pane.findChildren(QLabel)]

    assert "AI 对话" in label_texts
    assert "AI 配置对话" not in label_texts
    assert not any("5 轮工具" in text for text in label_texts)
    assert not hasattr(window, "rounds_tag")

    window.close()
    app.processEvents()


def test_top_bar_spacing_and_conditional_pending_button_visibility(monkeypatch):
    """Verify modern top bar spacing, conditional pending visibility, click recovery, and nickname fallback."""
    app, window, workspace, _api = _build_window()
    window.show()
    app.processEvents()

    layout = window.top_bar.layout()
    margins = layout.contentsMargins()
    assert margins.top() >= 10
    assert margins.bottom() >= 10
    assert margins.left() >= 16
    assert margins.right() >= 16
    assert layout.spacing() >= 10
    assert window.top_bar.minimumHeight() >= 58
    assert window.pending_operation_button.isHidden() is True
    assert window.subject_button.text() == "Milo"

    workspace.subject = {"subject_id": "sub-1", "nickname": None}
    window._update_connection_chrome()
    assert window.subject_button.text() == "访问主体"

    workspace.local_state["pending_operations"] = [
        {"operation_id": "op-1", "step_id": "step-1", "kind": "save_project"}
    ]
    window._update_connection_chrome()
    assert window.pending_operation_button.isHidden() is False
    assert window.pending_operation_button.text() == "待确认 (1)"

    recovered_calls: list[str] = []
    monkeypatch.setattr(
        workspace,
        "reconcile_pending_operations",
        lambda: recovered_calls.append("reconciled") or [],
    )
    window.pending_operation_button.click()
    assert recovered_calls == ["reconciled"]

    workspace.local_state["pending_operations"] = []
    window._update_connection_chrome()
    assert window.pending_operation_button.isHidden() is True

    window.close()
    app.processEvents()


def test_persistent_quote_banner_and_privacy_strip_collapse():
    """Verify QuoteBanner updates hero pricing and completeness, and privacy strip collapses on ack."""
    app, window, workspace, _api = _build_window()

    assert window.quote_banner.objectName() == "QuoteBanner"
    assert window.project_title_label.text() == "群岛探险"
    assert window.version_tag_label.text() == "v3"
    assert window.completeness_bar.value() == 100
    assert window.local_draft_label.text() == "已同步"

    window.preview_quote_button.click()
    assert window.price_hero_label.text() == "¥38.33 / 套"
    assert "¥38,332.60" in window.price_sub_label.text()

    window.confirm_quote_button.click()
    assert window.price_hero_label.text() == "¥38.33 / 套"
    assert "¥38,332.60" in window.price_sub_label.text()
    assert "1 版历史" in window.price_sub_label.text()

    workspace.quote_state = {
        "current_quote": None,
        "history": [],
        "blocking_fields": [{"component_name": "主卡牌", "field": "material", "label": "材质"}],
    }
    window._show_quotes()
    assert window.price_hero_label.text() == "待补齐"
    assert window.completeness_bar.value() < 100

    assert window.privacy_strip.objectName() == "PrivacyStrip"
    assert window.privacy_strip.property("acknowledged") == "false"
    assert window.chat_privacy_notice.isHidden() is False
    window.chat_privacy_acknowledgement.setChecked(True)
    assert window.privacy_strip.property("acknowledged") == "true"
    assert window.chat_privacy_notice.isHidden() is True
    window.chat_privacy_acknowledgement.setChecked(False)
    assert window.privacy_strip.property("acknowledged") == "false"
    assert window.chat_privacy_notice.isHidden() is False

    window.close()
    app.processEvents()


def test_constraints_strip_syncs_live_with_option_constraints_table_and_formatted_views():
    """Verify left ConstraintsStrip updates when toggling locks and tables/chat format cleanly."""
    app, window, workspace, _api = _build_window()
    workspace.chat_messages = [
        {"role": "user", "content": "请把卡牌改为亚麻材质"},
        {"role": "assistant", "content": "已记录 <b>亚麻</b> 材质需求"},
    ]
    window._show_chat()

    assert "请把卡牌改为亚麻材质" in window.chat_history.toPlainText()
    assert "已记录 <b>亚麻</b> 材质需求" in window.chat_history.toPlainText()
    assert "#b83b22" in window.chat_history.toHtml().lower()

    assert window.bom_table.item(0, 3).text() == "尺寸 standard · 材质 linen · +1 项自定义"

    assert window.constraints_strip.objectName() == "ConstraintsStrip"
    assert "1,000" in window.constraints_strip.production_count_label.text()
    assert window.constraints_strip.chip_texts() == []

    size_row = next(
        row
        for row in range(window.option_constraints_table.rowCount())
        if window.option_constraints_table.item(row, 2).data(Qt.ItemDataRole.UserRole) == "size"
    )
    window.option_constraints_table.item(size_row, 4).setCheckState(Qt.CheckState.Checked)
    assert window.constraints_strip.chip_texts() == ["主卡牌 · 尺寸: standard"]

    window.option_constraints_table.item(size_row, 4).setCheckState(Qt.CheckState.Unchecked)
    assert window.constraints_strip.chip_texts() == []

    window.preview_quote_button.click()
    window.confirm_quote_button.click()
    assert window.quote_history_table.item(0, 0).text() == "2026-12-31 08:30"

    window.close()
    app.processEvents()


def test_quote_option_cards_sync_bidirectionally_with_quote_options_table():
    """Verify QuoteOptionCardsRowWidget syncs on preview, click, table selection, summary, and apply."""
    app, window, workspace, api = _build_window()
    options_payload = {
        "project_version": 3,
        "rule_version": "simulated-v1",
        "options": [
            {
                "level": "economy",
                "label": "经济型",
                "per_set_fen": 3200,
                "total_fen": 320000,
                "difference_from_standard_fen": -63300,
                "difference_reason": "降低材质成本",
                "budget_total_fen": 350000,
                "budget_conflict": False,
                "budget_message": None,
                "changes": [
                    {
                        "component_name": "主卡牌",
                        "field": "material",
                        "field_label": "材质",
                        "from": "linen",
                        "to": "paper",
                        "reason": "改为普通铜版纸",
                    }
                ],
            },
            {
                "level": "standard",
                "label": "标准型",
                "per_set_fen": 3833,
                "total_fen": 383300,
                "difference_from_standard_fen": 0,
                "difference_reason": "当前基准",
                "budget_total_fen": 350000,
                "budget_conflict": True,
                "budget_message": "超出预算 ¥333.00",
                "changes": [],
            },
            {
                "level": "premium",
                "label": "精品型",
                "per_set_fen": 4600,
                "total_fen": 460000,
                "difference_from_standard_fen": 76700,
                "difference_reason": "升级烫金工艺",
                "budget_total_fen": 350000,
                "budget_conflict": True,
                "budget_message": "超出预算 ¥1,100.00",
                "changes": [],
            },
        ],
    }

    api.preview_quote_options = lambda *_args: dict(options_payload)
    api.get_bom = lambda _pid: workspace.bom
    api.list_projects = lambda: [api.project]

    def fake_apply(*_args):
        """Mark quote saved and return stub quote."""
        api.saved = True
        return api.quote

    api.apply_quote_option = fake_apply

    size_row = next(
        row
        for row in range(window.option_constraints_table.rowCount())
        if window.option_constraints_table.item(row, 2).data(Qt.ItemDataRole.UserRole) == "size"
    )
    window.option_constraints_table.item(size_row, 4).setCheckState(Qt.CheckState.Checked)

    window.option_budget_input.setText("3500.00")
    window.preview_options_button.click()

    assert list(window.quote_option_cards.cards.keys()) == ["economy", "standard", "premium"]
    assert window.quote_options_table.rowCount() == 3
    assert window.quote_option_cards.selected_level == "economy"
    assert window.accept_budget_conflict_checkbox.isEnabled() is False
    details_text = window.quote_option_details.toPlainText()
    assert "应用前确认" in details_text
    assert "¥3,200.00" in details_text
    assert "¥32.00 / 套" in details_text
    assert "已锁定 1 项硬性约束" in details_text

    QTest.mouseClick(window.quote_option_cards.cards["premium"], Qt.MouseButton.LeftButton)
    assert window.quote_options_table.currentRow() == 2
    assert window.quote_option_cards.selected_level == "premium"
    assert window.accept_budget_conflict_checkbox.isEnabled() is True

    window.quote_options_table.selectRow(1)
    assert window.quote_option_cards.selected_level == "standard"
    assert window.accept_budget_conflict_checkbox.isEnabled() is True

    window.accept_budget_conflict_checkbox.setChecked(True)
    window.apply_quote_option_button.click()
    assert window.quote_option_cards.cards == {}
    assert window.quote_options_table.rowCount() == 0

    window.close()
    app.processEvents()


def test_quote_detail_renders_specification_factor_not_raw_pricing_status():
    """Verify quote_detail_table column 3 displays formatted specification_factor instead of rule_priced."""
    app, window, _workspace, api = _build_window()
    api.quote["line_items"].append(
        {
            "name": "定制内衬",
            "total_quantity": 1000,
            "quantity_unit": "box",
            "line_total_fen": 0,
            "included_in_quote": False,
            "pricing_status": "excluded_by_customer",
            "reason": "客户明确排除",
            "assumptions": [],
        }
    )
    window.preview_quote_button.click()

    assert window.quote_detail_table.item(0, 3).text() == "×1.15"
    assert "rule_priced" not in window.quote_detail_table.item(0, 3).text()
    assert window.quote_detail_table.item(1, 3).text() == "—"
    assert "excluded_by_customer" not in window.quote_detail_table.item(1, 3).text()

    window.close()
    app.processEvents()


def test_component_category_draft_persists_and_restores_non_zero_category():
    """Verify component_category stores category keys via userData and restores drafts cleanly."""
    app = _ensure_app()
    api = StubWorkbenchApi()
    local_state = InMemoryLocalStateStore()
    local_state.set_active_subject_id("sub-1")
    workspace = ProjectWorkspace(api, MemoryCredentialStore(), local_state)
    workspace.subject = {"subject_id": "sub-1", "nickname": "Milo"}
    workspace.current_project = api.project
    workspace.projects = [api.project]
    workspace.bom = {"production_set_count": 100, "items": []}
    window = WorkbenchWindow(workspace)

    die_index = window.component_category.findText("骰子")
    assert die_index > 0
    window.component_category.setCurrentIndex(die_index)
    assert window.component_category.currentData() == "die"
    window.component_name_input.setText("二十面骰")
    assert workspace.draft_for("project-1")["component"]["category"] == "die"
    window.close()

    reopened_workspace = ProjectWorkspace(api, MemoryCredentialStore(), local_state)
    reopened_workspace.subject = {"subject_id": "sub-1", "nickname": "Milo"}
    reopened_workspace.local_state = local_state.load_subject("sub-1")
    reopened_workspace.current_project = api.project
    reopened_workspace.projects = [api.project]
    reopened_workspace.bom = {"production_set_count": 100, "items": []}
    reopened_window = WorkbenchWindow(reopened_workspace)

    assert reopened_window.component_category.currentText() == "骰子"
    assert reopened_window.component_category.currentData() == "die"
    assert reopened_window.component_name_input.text() == "二十面骰"
    assert reopened_window.local_draft_label.text() == "未提交草稿"
    reopened_window.close()
    app.processEvents()


def test_subject_button_opens_unified_dialog_supporting_access_key_and_trial_switch(monkeypatch):
    """Verify top-right subject button opens unified SubjectDialog supporting key and nickname switch."""
    app, window, workspace, _api = _build_window()
    workspace.subject = {
        "subject_id": "sub-1",
        "nickname": "Milo",
        "projects_created": 1,
        "project_limit": 3,
    }
    seen_calls: list[tuple[str, str, str]] = []
    dialog_payload = {
        "accepted": True,
        "mode": "access_key",
        "value": "secret-key-123",
        "draft_decision": "save",
    }

    class FakeSubjectDialog:
        ResultPrimary = 1

        def __init__(self, subject, has_current_project, parent=None):
            self.subject = subject
            self.has_current_project = has_current_project
            self.parent = parent

        def exec(self):
            return 1 if dialog_payload["accepted"] else 0

        def submission(self):
            return (
                dialog_payload["mode"],
                dialog_payload["value"],
                dialog_payload["draft_decision"],
            )

    monkeypatch.setattr(window_module, "SubjectDialog", FakeSubjectDialog)
    monkeypatch.setattr(
        workspace,
        "authorize_with_key",
        lambda key: seen_calls.append(("access_key", key, "")),
    )
    monkeypatch.setattr(
        workspace,
        "switch_to_trial_subject",
        lambda nickname: seen_calls.append(("trial", nickname, "")),
    )
    monkeypatch.setattr(window, "_refresh_projects", lambda: None)

    window.subject_button.click()
    assert seen_calls == [("access_key", "secret-key-123", "")]

    seen_calls.clear()
    dialog_payload.update({"mode": "trial", "value": "新体验客户", "draft_decision": "discard"})
    window.subject_button.click()
    assert seen_calls == [("trial", "新体验客户", "")]

    window.close()
    app.processEvents()


def test_structured_spec_editor_syncs_bidirectionally_with_collapsible_json_editor():
    """Verify StructuredSpecEditor and collapsed JSON editor stay synced without loops."""
    app, window, _workspace, _api = _build_window()

    assert window.advanced_spec_container.isHidden() is True
    window.advanced_spec_toggle_button.click()
    assert window.advanced_spec_container.isHidden() is False

    assert window.spec_editor.field_inputs["size"].text() == "standard"
    assert window.spec_editor.field_inputs["material"].text() == "linen"

    window.spec_editor.field_inputs["finish"].setText("foil")
    payload = window._component_payload(54)
    assert payload["specifications"] == {"size": "standard", "material": "linen", "finish": "foil"}

    window.component_specifications_input.setPlainText('{"size": "tarot", "material": "plastic"}')
    assert window.spec_editor.field_inputs["size"].text() == "tarot"
    assert window.spec_editor.field_inputs["material"].text() == "plastic"
    assert window.spec_editor.field_inputs["finish"].text() == ""

    window.component_category.setCurrentIndex(window.component_category.findText("骰子"))
    assert tuple(window.spec_editor.field_inputs.keys()) == ("face_count", "size", "material")
    window.spec_editor.field_inputs["face_count"].setText("12")
    payload_die = window._component_payload(2)
    assert payload_die["specifications"]["face_count"] == 12

    window.close()
    app.processEvents()


def test_ledger_tables_hide_vertical_headers_and_use_explicit_column_sizing():
    """Verify all six ledger tables hide row-number headers and configure readable column resize modes."""
    app, window, _workspace, _api = _build_window()
    all_tables = (
        window.bom_table,
        window.changes_table,
        window.quote_detail_table,
        window.quote_options_table,
        window.option_constraints_table,
        window.quote_history_table,
    )
    for table in all_tables:
        assert table.verticalHeader().isHidden() is True
        assert table.verticalHeader().defaultSectionSize() == 32
        assert table.showGrid() is True
        assert table.horizontalScrollMode() == QTableWidget.ScrollMode.ScrollPerPixel

    bom_header = window.bom_table.horizontalHeader()
    assert bom_header.stretchLastSection() is False
    for col in (1, 4, 5, 6):
        assert bom_header.sectionResizeMode(col) == QHeaderView.ResizeMode.ResizeToContents
    assert bom_header.sectionResizeMode(2) == QHeaderView.ResizeMode.Interactive
    assert window.bom_table.columnWidth(2) == 116
    assert bom_header.sectionResizeMode(3) == QHeaderView.ResizeMode.Stretch

    changes_header = window.changes_table.horizontalHeader()
    assert changes_header.stretchLastSection() is False
    for col in (0, 1, 3):
        assert changes_header.sectionResizeMode(col) == QHeaderView.ResizeMode.ResizeToContents
    assert changes_header.sectionResizeMode(2) == QHeaderView.ResizeMode.Stretch

    detail_header = window.quote_detail_table.horizontalHeader()
    assert detail_header.stretchLastSection() is False
    for col in (1, 3, 5, 6):
        assert detail_header.sectionResizeMode(col) == QHeaderView.ResizeMode.ResizeToContents
    for col, expected_width in ((0, 108), (2, 112), (4, 140)):
        assert detail_header.sectionResizeMode(col) == QHeaderView.ResizeMode.Interactive
        assert window.quote_detail_table.columnWidth(col) == expected_width
    assert detail_header.sectionResizeMode(7) == QHeaderView.ResizeMode.Stretch

    options_header = window.quote_options_table.horizontalHeader()
    assert options_header.stretchLastSection() is False
    for col in (0, 1, 2, 3, 5):
        assert options_header.sectionResizeMode(col) == QHeaderView.ResizeMode.ResizeToContents
    assert options_header.sectionResizeMode(4) == QHeaderView.ResizeMode.Stretch

    constraints_header = window.option_constraints_table.horizontalHeader()
    assert constraints_header.stretchLastSection() is False
    for col in (2, 4):
        assert constraints_header.sectionResizeMode(col) == QHeaderView.ResizeMode.ResizeToContents
    for col in (1, 3):
        assert constraints_header.sectionResizeMode(col) == QHeaderView.ResizeMode.Stretch

    history_header = window.quote_history_table.horizontalHeader()
    for col in range(4):
        assert history_header.sectionResizeMode(col) == QHeaderView.ResizeMode.Stretch

    assert window.chat_history.document().documentMargin() == 6

    window.close()
    app.processEvents()


def test_quote_banner_status_label_is_single_line_without_duplicate_batch_total():
    """Verify confirmed quote status shows concise single-line text without duplicating batch total."""
    app, window, workspace, api = _build_window()
    window.preview_quote_button.click()
    window.confirm_quote_button.click()

    status_text = window.quote_status_label.text()
    assert status_text == "当前完整报价 · 2026-12-31 08:30"
    assert "\n" not in status_text
    assert "¥38,332.60" not in status_text
    assert "模拟" not in status_text
    assert "simulated-v1" not in status_text
    assert "¥38,332.60" in window.price_sub_label.text()

    partial_quote = {**api.quote, "is_current": True, "is_partial": True}
    workspace.quote_state = {
        "current_rule_version": "simulated-v1",
        "current_quote": partial_quote,
        "history": [partial_quote],
        "blocking_fields": [],
        "needs_recalculation": False,
    }
    window._show_quotes()
    assert window.quote_status_label.text() == "当前部分报价 · 2026-12-31 08:30"
    assert "¥38,332.60" not in window.quote_status_label.text()

    window.close()
    app.processEvents()


def test_toolbar_undo_revoked_banner_component_unit_and_single_banner_refresh():
    """Verify toolbar undo, glossary revoked banner, dozen unit load/draft, and non-redundant banner refresh."""
    app = _ensure_app()
    api = StubWorkbenchApi()
    undone_versions: list[int] = []
    change_records = [
        {
            "version": 3,
            "created_at": "2026-12-31T08:30:00+00:00",
            "changes": [
                {
                    "path": "/name",
                    "before": "旧名称",
                    "before_exists": True,
                    "after": "群岛探险",
                    "after_exists": True,
                }
            ],
            "undo_of": None,
        }
    ]
    api.list_changes = lambda _pid: list(change_records)
    api.get_bom = lambda _pid: workspace.bom
    api.get_chat = lambda _pid: []
    api.list_projects = lambda: [api.project]

    def fake_undo(_pid, version, _expected_version, _operation_ids):
        """Record undone version and return updated project."""
        undone_versions.append(version)
        api.project["version"] += 1
        return api.project

    api.undo_change = fake_undo

    local_state = InMemoryLocalStateStore()
    local_state.set_active_subject_id("sub-1")
    workspace = ProjectWorkspace(api, MemoryCredentialStore(), local_state)
    workspace.subject = {"subject_id": "sub-1", "nickname": "Milo"}
    workspace.current_project = api.project
    workspace.projects = [api.project]
    workspace.local_state["cached_changes"] = list(change_records)
    workspace.bom = {
        "project_version": 4,
        "production_set_count": 100,
        "items": [
            {
                "entry_id": "card-1",
                "category": "card",
                "name": "主卡牌",
                "quantity_per_set": 2,
                "quantity_unit": "dozen",
                "total_quantity": 2400,
                "specifications": {"size": "standard", "material": "linen"},
                "unpriced_attributes": {},
                "excluded_from_quote": False,
            }
        ],
    }
    workspace.quote_state = {
        "current_rule_version": "simulated-v1",
        "current_quote": None,
        "history": [],
        "blocking_fields": [],
        "needs_recalculation": True,
    }
    window = WorkbenchWindow(workspace)

    assert window.component_unit.currentText() == "打"
    assert window.toolbar_undo_button.isEnabled() is True

    window.toolbar_undo_button.click()
    assert undone_versions == [3]

    workspace.write_block_reason = "subject_session_revoked"
    window._refresh_projects()
    assert "当前访问主体会话已失效" in window.connection_status_label.text()
    assert window.toolbar_undo_button.isEnabled() is False

    workspace.write_block_reason = None
    banner_calls = 0
    original_update_banner = window._update_banner_header

    def counting_update_banner():
        """Count banner header updates during a single refresh cycle."""
        nonlocal banner_calls
        banner_calls += 1
        original_update_banner()

    window._update_banner_header = counting_update_banner
    window._refresh_projects()
    assert banner_calls == 1

    window.component_unit.setCurrentText("个")
    window.component_unit.setCurrentText("打")
    assert workspace.draft_for("project-1")["component"]["component_unit"] == "打"
    window.close()

    reopened_workspace = ProjectWorkspace(api, MemoryCredentialStore(), local_state)
    reopened_workspace.subject = {"subject_id": "sub-1", "nickname": "Milo"}
    reopened_workspace.local_state = local_state.load_subject("sub-1")
    reopened_workspace.current_project = api.project
    reopened_workspace.projects = [api.project]
    reopened_workspace.bom = {"production_set_count": 100, "items": []}
    reopened_window = WorkbenchWindow(reopened_workspace)
    assert reopened_window.component_unit.currentText() == "打"
    reopened_window.close()
    app.processEvents()
