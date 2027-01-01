import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTextEdit
import fluentqt
from fluentqt import Card, LineEdit

from bgsa.client import main as client_main
from bgsa.client.theme import PALETTE, apply_workbench_theme, build_workbench_qss
from bgsa.client.widgets import (
    BomCompleteness,
    CATEGORY_BLOCKING_FIELDS,
    CATEGORY_SPEC_FIELDS,
    ConstraintsStripWidget,
    QuoteOptionCardWidget,
    QuoteOptionCardsRowWidget,
    SPECIFICATION_LABELS,
    StructuredSpecEditor,
    SubjectDialog,
    compute_bom_completeness,
    format_chat_transcript_html,
    format_money_fen,
    format_price_delta_fen,
    format_specifications_summary,
    format_timestamp_short,
    repolish,
)


def _ensure_app() -> QApplication:
    """Return the active QApplication instance for offscreen widget tests."""
    return QApplication.instance() or QApplication([])


def test_theme_uses_carbon_primary_palette_table_selection_and_slim_scrollbars():
    """Verify theme enforces carbon primary fill, soft table selection palette/QSS, and slim scrollbars."""
    qss = build_workbench_qss()
    for snippet in (
        "outline: 0;",
        "QTableWidget::item:hover",
        "QTableWidget::item:selected",
        "QTableWidget::item:selected:active",
        "QTableWidget::item:selected:!active",
        "QScrollBar:vertical",
        "QScrollBar:horizontal",
        "QScrollBar::handle",
        "QScrollBar::add-line",
        "QScrollBar::sub-line",
        "QScrollBar::add-page",
        "QScrollBar::sub-page",
    ):
        assert snippet in qss

    app = _ensure_app()
    apply_workbench_theme(app)

    assert fluentqt.accent_color().name().upper() == PALETTE["primary_fill"]
    tokens = fluentqt.widget_theme_tokens(Card())
    assert tokens["colors"]["bgCanvas"].name().upper() == PALETTE["canvas"]
    assert tokens["colors"]["bgLayer"].name().upper() == PALETTE["surface"]
    assert tokens["colors"]["accentDefault"].name().upper() == PALETTE["primary_fill"]
    palette = app.palette()
    expected_highlight = QColor(PALETTE["accent_soft"]).name().upper()
    expected_text = QColor(PALETTE["ink"]).name().upper()
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        assert (
            palette.color(group, QPalette.ColorRole.Highlight).name().upper()
            == expected_highlight
        )
        assert (
            palette.color(group, QPalette.ColorRole.HighlightedText).name().upper()
            == expected_text
        )


def test_theme_palette_uses_press_proof_ledger_tokens_without_banned_cliches():
    """Verify the client palette matches the Heidelberg Press-Proof Ledger spec."""
    assert PALETTE["canvas"] == "#F2F0EB"
    assert PALETTE["surface"] == "#FCFBF8"
    assert PALETTE["surface_alt"] == "#EAE7DF"
    assert PALETTE["surface_hover"] == "#E3DFD5"
    assert PALETTE["border"] == "#D4CFC4"
    assert PALETTE["border_subtle"] == "#E6E2D8"
    assert PALETTE["border_strong"] == "#B5AEA0"
    assert PALETTE["ink"] == "#171614"
    assert PALETTE["ink_secondary"] == "#4A4741"
    assert PALETTE["ink_muted"] == "#605B53"
    assert PALETTE["primary_fill"] == "#1C1B18"
    assert PALETTE["accent"] == "#B83B22"
    assert PALETTE["accent_hover"] == "#992F1A"
    assert PALETTE["accent_soft"] == "#F8ECE9"
    assert PALETTE["accent_border"] == "#DFB3A8"
    assert PALETTE["success"] == "#24593B"
    assert PALETTE["warning"] == "#8C5412"
    assert PALETTE["danger"] == "#A4281D"

    qss = build_workbench_qss()
    lowered = qss.lower()
    for banned_color in ("#126b4e", "#10b981", "#4f46e5", "#6366f1", "#0078d4", "#2563eb"):
        assert banned_color not in lowered
    for banned_font in ("dm sans", "manrope", "inter", "poppins", "space grotesk"):
        assert banned_font not in lowered


def test_theme_qss_covers_all_split_ledger_selectors_and_applies_to_app():
    """Verify QSS defines every required object selector and applies cleanly to QApplication."""
    qss = build_workbench_qss()
    required_selectors = [
        "#TopToolbar",
        "#BrandMark",
        "#BetaBadge",
        "#ConnectionBadge",
        "#StatusBadge",
        "#MetaTag",
        'state="ok"',
        'state="warning"',
        'state="danger"',
        "#AlertBar",
        'severity="warning"',
        'severity="danger"',
        "#PanelCard",
        "#QuoteBanner",
        "#ProjectDrawer",
        "#ConstraintsStrip",
        "#PrivacyStrip",
        'acknowledged="true"',
        "#QuoteOptionCard",
        'selected="true"',
        "#CompletenessBar",
        "#LedgerTabs",
        "#ChatTranscript",
        "#MonoEditor",
        "#CleanScroll",
        "#PriceHero",
        "#PriceSub",
        "#VersionTag",
        "#ConstraintChip",
        "#SpecChip",
        "QSplitter::handle",
    ]
    for selector in required_selectors:
        assert selector in qss
    assert "#PrimaryAction" not in qss
    assert "#TierCard" not in qss

    app = _ensure_app()
    apply_workbench_theme(app)

    assert "#F2F0EB" in app.styleSheet()
    assert "#B83B22" in app.styleSheet()
    assert app.font().family() == "Microsoft YaHei UI"


def test_main_smoke_test_applies_theme_and_exits_cleanly(monkeypatch):
    """Verify client main --smoke-test applies the workbench theme and returns cleanly."""
    app = _ensure_app()
    app.setStyleSheet("")
    monkeypatch.setattr(sys, "argv", ["bgsa-client", "--smoke-test"])

    client_main.main()

    assert "#F2F0EB" in app.styleSheet()


def test_compute_bom_completeness_handles_empty_partial_and_complete_boms():
    """Verify completeness uses BomCompleteness and counts only blocking fields per category."""
    empty_result = compute_bom_completeness(
        {"production_set_count": 100, "items": []},
        {"blocking_fields": [{"component_name": "项目", "field": "items", "label": "至少添加一项配件"}]},
    )
    assert isinstance(empty_result, BomCompleteness)
    assert empty_result == BomCompleteness(0, 0, 1)
    assert empty_result == (0, 0, 1)

    partial_bom = {
        "production_set_count": 500,
        "items": [
            {
                "entry_id": "e1",
                "category": "card",
                "name": "主卡牌",
                "specifications": {"size": "standard", "material": "", "finish": "foil"},
            }
        ],
    }
    partial_quote = {
        "blocking_fields": [{"component_name": "主卡牌", "field": "material", "label": "材质"}]
    }
    partial_result = compute_bom_completeness(partial_bom, partial_quote)
    assert partial_result == BomCompleteness(50, 1, 1)
    assert partial_result.percent == 50
    assert partial_result.confirmed_count == 1
    assert partial_result.missing_count == 1

    complete_bom = {
        "production_set_count": 500,
        "items": [
            {
                "entry_id": "e1",
                "category": "card",
                "name": "主卡牌",
                "specifications": {"size": "standard", "material": "linen", "finish": "matte"},
            },
            {
                "entry_id": "e2",
                "category": "other",
                "name": "吸塑内衬",
                "specifications": {},
                "excluded_from_quote": True,
            },
        ],
    }
    assert compute_bom_completeness(complete_bom, {"blocking_fields": []}) == BomCompleteness(100, 3, 0)
    assert CATEGORY_BLOCKING_FIELDS["card"] == ("size", "material")
    assert CATEGORY_BLOCKING_FIELDS["wooden_piece"] == ("shape", "size")
    assert compute_bom_completeness(
        {"items": [{"entry_id": "o1", "category": "other", "name": "特制徽章", "specifications": {}}]},
        {"blocking_fields": []},
    ) == BomCompleteness(100, 0, 0)


def test_shared_money_and_repolish_helpers_format_consistently():
    """Verify exported currency, delta, and repolish helpers behave consistently."""
    assert format_money_fen(0) == "¥0.00"
    assert format_money_fen(123456) == "¥1,234.56"
    assert format_money_fen(-505) == "-¥5.05"
    assert format_price_delta_fen(0) == "基准"
    assert format_price_delta_fen(76700) == "+¥767.00"
    assert format_price_delta_fen(-63300) == "−¥633.00"

    app = _ensure_app()
    strip = ConstraintsStripWidget()
    repolish(strip)
    strip.close()
    app.processEvents()


def test_format_specifications_summary_outputs_readable_chinese_and_custom_count():
    """Verify specification formatter replaces raw JSON with clean Chinese labels and counts."""
    summary = format_specifications_summary(
        {"size": "63×88mm", "material": "300g铜版纸", "finish": ""},
        {"foil": "gold", "corner": "round"},
        SPECIFICATION_LABELS,
    )
    assert summary == "尺寸 63×88mm · 材质 300g铜版纸 · +2 项自定义"

    only_custom = format_specifications_summary({}, {"note": "手工装盒"}, SPECIFICATION_LABELS)
    assert only_custom == "+1 项自定义"

    empty = format_specifications_summary({"size": None}, {}, SPECIFICATION_LABELS)
    assert empty == "待补充"


def test_format_timestamp_short_normalizes_iso_and_preserves_non_iso():
    """Verify ISO timestamps become tabular YYYY-MM-DD HH:MM and non-ISO strings pass safely."""
    assert format_timestamp_short("2026-12-31T08:30:45+00:00") == "2026-12-31 08:30"
    assert format_timestamp_short("2026-12-31T08:30:00Z") == "2026-12-31 08:30"
    assert format_timestamp_short("今天 14:20") == "今天 14:20"
    assert format_timestamp_short(None) == "—"
    assert format_timestamp_short("   ") == "—"


def test_format_chat_transcript_html_escapes_html_and_preserves_plain_text():
    """Verify rendered chat HTML escapes markup, styles both roles, and preserves toPlainText()."""
    app = _ensure_app()
    messages = [
        {"role": "user", "content": "Add <script>alert(1)</script> & 100 cards\nLine 2"},
        {"role": "assistant", "content": "Please confirm <b>material</b> for the deck."},
    ]
    rendered = format_chat_transcript_html(messages)

    assert "<script>" not in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "&lt;b&gt;material&lt;/b&gt;" in rendered
    assert "#B83B22" in rendered
    assert "padding:7px 10px;" in rendered
    assert "margin-bottom:8px;" in rendered

    editor = QTextEdit()
    editor.setHtml(rendered)
    plain = editor.toPlainText()
    assert "你" in plain
    assert "AI" in plain
    assert "Add <script>alert(1)</script> & 100 cards" in plain
    assert "Line 2" in plain
    assert "Please confirm <b>material</b> for the deck." in plain
    editor.close()
    app.processEvents()


def test_format_chat_transcript_html_renders_optional_tool_step_summary():
    """Verify non-empty tool_steps renders a compact muted summary while preserving plain text."""
    app = _ensure_app()
    messages = [
        {
            "role": "assistant",
            "content": "已添加主卡牌并尝试预览报价。",
            "tool_steps": [
                {"tool": "add_component", "status": "committed"},
                {"tool": "preview_quote", "status": "failed"},
            ],
        }
    ]
    rendered = format_chat_transcript_html(messages)
    assert PALETTE["ink_muted"] in rendered

    editor = QTextEdit()
    editor.setHtml(rendered)
    plain = editor.toPlainText()
    assert "已添加主卡牌并尝试预览报价。" in plain
    assert "已提交 1 项" in plain
    assert "失败 1 项" in plain
    assert "add_component" in plain
    assert "preview_quote" in plain
    editor.close()
    app.processEvents()


def test_constraints_strip_widget_displays_production_count_and_locked_chips():
    """Verify ConstraintsStripWidget renders set count, quiet empty state, and locked chips."""
    app = _ensure_app()
    strip = ConstraintsStripWidget()
    assert strip.objectName() == "ConstraintsStrip"
    assert strip.production_count_label.objectName() == "MetaTag"

    strip.set_constraints(500, {}, [])
    assert "500" in strip.production_count_label.text()
    assert strip.empty_label.isHidden() is False
    assert strip.empty_label.text() == "无锁定规格"
    assert strip.chip_texts() == []

    bom_items = [
        {"entry_id": "card-1", "name": "角色牌", "specifications": {"size": "standard", "material": "linen"}},
        {"entry_id": "box-1", "name": "外盒", "specifications": {"box_type": "magnetic"}},
    ]
    strip.set_constraints(
        1200,
        {"card-1": {"size": "standard"}, "box-1": {"box_type": "magnetic"}},
        bom_items,
    )
    assert "1,200" in strip.production_count_label.text()
    assert strip.empty_label.isHidden() is True
    chips = strip.chip_texts()
    assert len(chips) == 2
    assert "角色牌 · 尺寸: standard" in chips
    assert "外盒 · 盒型: magnetic" in chips
    assert all(label.objectName() == "ConstraintChip" for label in strip.chip_labels)

    strip.set_constraints(1200, {}, bom_items)
    assert strip.chip_texts() == []
    assert strip.empty_label.isHidden() is False
    strip.close()
    app.processEvents()


def test_quote_option_cards_row_renders_three_options_conflicts_diffs_and_selection():
    """Verify QuoteOptionCardsRowWidget renders prices, budget conflicts, max 4 diffs, and emits selection."""
    app = _ensure_app()
    row = QuoteOptionCardsRowWidget()
    options = [
        {
            "level": "economy",
            "label": "经济型",
            "per_set_fen": 3200,
            "total_fen": 320000,
            "difference_from_standard_fen": -63300,
            "difference_reason": "降低材质与表面工艺规格",
            "budget_total_fen": 350000,
            "budget_conflict": False,
            "budget_message": None,
            "changes": [
                {"field_label": "材质", "from": "linen", "to": "paper"},
                {"field_label": "表面工艺", "from": "gloss", "to": "matte"},
                {"field_label": "盒型", "from": "magnetic", "to": "regular"},
                {"field_label": "厚度", "from": "3 mm", "to": "1 mm"},
                {"field_label": "尺寸", "from": "large", "to": "small"},
            ],
        },
        {
            "level": "standard",
            "label": "标准型",
            "per_set_fen": 3833,
            "total_fen": 383300,
            "difference_from_standard_fen": 0,
            "difference_reason": "与标准型总价相同",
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
            "difference_reason": "升级材质与装订工艺",
            "budget_total_fen": 350000,
            "budget_conflict": True,
            "budget_message": "超出预算 ¥1,100.00",
            "changes": [
                {"field_label": "材质", "from": "linen", "to": "plastic"},
            ],
        },
    ]
    selected_events: list[str] = []
    row.option_selected.connect(selected_events.append)
    row.set_options(options)

    assert list(row.cards.keys()) == ["economy", "standard", "premium"]
    economy_card = row.cards["economy"]
    standard_card = row.cards["standard"]
    premium_card = row.cards["premium"]
    assert isinstance(economy_card, QuoteOptionCardWidget)
    assert economy_card.objectName() == "QuoteOptionCard"
    assert economy_card.budget_badge.objectName() == "StatusBadge"
    assert economy_card.price_hero_label.text() == "¥32.00 / 套"
    assert "¥3,200.00" in economy_card.batch_summary_label.text()
    assert "−¥633.00" in economy_card.batch_summary_label.text()
    assert economy_card.budget_badge.property("state") == "ok"
    assert len(economy_card.diff_labels) == 4
    assert economy_card.diff_labels[0].text() == "材质: linen → paper"

    assert "基准" in standard_card.batch_summary_label.text()
    assert standard_card.budget_badge.property("state") == "danger"
    assert "超出预算" in standard_card.budget_badge.text()

    assert "+¥767.00" in premium_card.batch_summary_label.text()

    row.set_selected_level("standard")
    assert standard_card.property("selected") == "true"
    assert economy_card.property("selected") == "false"
    selected_tokens = fluentqt.widget_theme_tokens(standard_card)["colors"]
    assert selected_tokens["bgLayer"].name().upper() == PALETTE["accent_soft"]
    assert selected_tokens["strokeCard"].name().upper() == PALETTE["accent"]
    assert selected_events == []

    QTest.mouseClick(premium_card, Qt.MouseButton.LeftButton)
    assert selected_events == ["premium"]
    assert row.selected_level == "premium"
    assert premium_card.property("selected") == "true"
    assert standard_card.property("selected") == "false"
    unselected_tokens = fluentqt.widget_theme_tokens(standard_card)["colors"]
    assert unselected_tokens["bgLayer"].name().upper() == PALETTE["surface"]

    row.clear()
    assert row.cards == {}
    assert row.selected_level is None
    row.close()
    app.processEvents()


def test_structured_spec_editor_switches_categories_and_syncs_without_signal_loops():
    """Verify StructuredSpecEditor renders category fields, syncs values quietly, and emits user edits."""
    app = _ensure_app()
    editor = StructuredSpecEditor()
    emitted: list[dict] = []
    editor.specs_changed.connect(emitted.append)

    expected_fields = {
        "card": ("size", "material", "finish"),
        "die": ("face_count", "size", "material"),
        "wooden_piece": ("shape", "size", "color"),
        "game_board": ("size", "thickness", "fold_type"),
        "box": ("size", "box_type", "material"),
        "rulebook": ("size", "page_count", "binding"),
        "other": ("description",),
    }
    assert CATEGORY_SPEC_FIELDS == expected_fields

    for category, fields in expected_fields.items():
        editor.set_category(category)
        assert tuple(editor.field_inputs.keys()) == fields
        assert all(isinstance(widget, LineEdit) for widget in editor.field_inputs.values())
    assert emitted == []

    editor.set_category("die")
    editor.set_values({"face_count": 6, "size": "16 mm", "material": "resin"})
    assert emitted == []
    assert editor.field_inputs["face_count"].text() == "6"
    assert editor.values() == {"face_count": 6, "size": "16 mm", "material": "resin"}

    editor.field_inputs["face_count"].setText("20")
    editor.field_inputs["material"].setText("   ")
    assert emitted[-1] == {"face_count": 20, "size": "16 mm"}

    editor.set_category("rulebook")
    editor.set_values({"size": "a5", "page_count": 24, "binding": "saddle stitch"})
    assert editor.values() == {"size": "a5", "page_count": 24, "binding": "saddle stitch"}

    editor.close()
    app.processEvents()


def test_quote_option_card_builds_structured_rationale_shows_overflow_and_avoids_duplication():
    """Verify QuoteOptionCardWidget formats rationale from structured fields without string splitting."""
    app = _ensure_app()
    economy_card = QuoteOptionCardWidget(
        {
            "level": "economy",
            "label": "经济型",
            "per_set_fen": 3060,
            "total_fen": 3060750,
            "difference_from_standard_fen": -772510,
            "difference_reason": "arbitrary server wording without delimiter",
            "budget_total_fen": None,
            "budget_conflict": False,
            "changes": [
                {"field_label": "材质", "from": "linen", "to": "paper"},
                {"field_label": "表面工艺", "from": "gloss", "to": "matte"},
                {"field_label": "盒型", "from": "magnetic", "to": "regular"},
                {"field_label": "厚度", "from": "3 mm", "to": "1 mm"},
                {"field_label": "尺寸", "from": "large", "to": "small"},
                {"field_label": "装订方式", "from": "case", "to": "saddle stitch"},
            ],
        }
    )
    assert economy_card.rationale_label.text() == "较标准型减少 ¥7,725.10"
    assert "，原因是" not in economy_card.rationale_label.text()
    assert len(economy_card.diff_labels) == 4
    assert economy_card.overflow_label is not None
    assert economy_card.overflow_label.objectName() == "MutedLabel"
    assert economy_card.overflow_label.text() == "另有 2 项调整"

    premium_card = QuoteOptionCardWidget(
        {
            "level": "premium",
            "label": "精品型",
            "per_set_fen": 4600,
            "total_fen": 460000,
            "difference_from_standard_fen": 76700,
            "difference_reason": "",
            "budget_total_fen": None,
            "budget_conflict": False,
            "changes": [{"field_label": "材质", "from": "linen", "to": "plastic"}],
        }
    )
    assert premium_card.rationale_label.text() == "较标准型增加 ¥767.00"

    same_price_changed_card = QuoteOptionCardWidget(
        {
            "level": "standard",
            "label": "标准型",
            "per_set_fen": 3833,
            "total_fen": 383300,
            "difference_from_standard_fen": 0,
            "difference_reason": "",
            "budget_total_fen": None,
            "budget_conflict": False,
            "changes": [{"field_label": "表面工艺", "from": "gloss", "to": "matte"}],
        }
    )
    assert same_price_changed_card.rationale_label.text() == "与标准型总价相同"

    standard_card = QuoteOptionCardWidget(
        {
            "level": "standard",
            "label": "标准型",
            "per_set_fen": 3833,
            "total_fen": 3833260,
            "difference_from_standard_fen": 0,
            "difference_reason": "与标准型总价相同，保持当前全部规格。",
            "budget_total_fen": None,
            "budget_conflict": False,
            "changes": [],
        }
    )
    assert standard_card.rationale_label.text() == "保持当前配置规格"
    assert standard_card.overflow_label is None
    label_texts = [
        label.text() for label in standard_card.findChildren(type(standard_card.rationale_label))
    ]
    assert "保留当前规格配置" not in label_texts
    assert not any("与标准型总价相同" in text for text in label_texts)

    economy_card.close()
    premium_card.close()
    same_price_changed_card.close()
    standard_card.close()
    app.processEvents()


def test_subject_dialog_shows_subject_quota_switches_modes_and_toggles_draft_options():
    """Verify SubjectDialog renders subject summary, switches key/trial tabs, and toggles draft controls."""
    app = _ensure_app()
    subject = {
        "subject_id": "sub-abc",
        "nickname": "Milo",
        "projects_created": 1,
        "project_limit": 3,
    }
    dialog = SubjectDialog(subject, has_current_project=True)

    assert "Milo" in dialog.subject_name_label.text()
    assert "sub-abc" in dialog.subject_id_label.text()
    assert "已创建 1 / 额度 3" in dialog.quota_label.text()
    assert dialog.draft_card.isHidden() is False
    assert dialog.keep_draft_radio.isChecked() is True
    assert dialog._primary_button is not None
    assert dialog._primary_button.isEnabled() is False

    dialog.access_key_input.setText("  key-xyz  ")
    assert dialog._primary_button.isEnabled() is True
    assert dialog.submission() == ("access_key", "key-xyz", "save")

    dialog.discard_draft_radio.setChecked(True)
    dialog.mode_selector.setSelectedIndex(1)
    assert dialog._primary_button.isEnabled() is False
    dialog.nickname_input.setText("  新客户  ")
    assert dialog._primary_button.isEnabled() is True
    assert dialog.mode_stack.currentIndex() == 1
    assert dialog.submission() == ("trial", "新客户", "discard")

    dialog.clear_sensitive_inputs()
    assert dialog.access_key_input.text() == ""

    dialog.close()
    dialog.deleteLater()

    no_project_dialog = SubjectDialog(subject, has_current_project=False)
    assert no_project_dialog.draft_card.isHidden() is True
    no_project_dialog.close()
    no_project_dialog.deleteLater()
    app.processEvents()
