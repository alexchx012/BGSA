from datetime import datetime
import html
from typing import Any, Literal, NamedTuple

import fluentqt
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from fluentqt import (
    Button,
    Card,
    ContentDialog,
    ContentDialogButton,
    LineEdit,
    PasswordBox,
    RadioButton,
    SelectorBar,
    SelectorBarItem,
)

from bgsa.client.theme import PALETTE

SPECIFICATION_LABELS: dict[str, str] = {
    "size": "尺寸",
    "material": "材质",
    "finish": "表面工艺",
    "face_count": "面数",
    "shape": "形状",
    "color": "颜色",
    "thickness": "厚度",
    "fold_type": "折叠方式",
    "box_type": "盒型",
    "page_count": "页数",
    "binding": "装订方式",
    "description": "描述",
}

CATEGORY_SPEC_FIELDS: dict[str, tuple[str, ...]] = {
    "card": ("size", "material", "finish"),
    "die": ("face_count", "size", "material"),
    "wooden_piece": ("shape", "size", "color"),
    "game_board": ("size", "thickness", "fold_type"),
    "box": ("size", "box_type", "material"),
    "rulebook": ("size", "page_count", "binding"),
    "other": ("description",),
}

CATEGORY_BLOCKING_FIELDS: dict[str, tuple[str, ...]] = {
    "card": ("size", "material"),
    "die": ("face_count", "size", "material"),
    "wooden_piece": ("shape", "size"),
    "game_board": ("size", "thickness", "fold_type"),
    "box": ("size", "box_type", "material"),
    "rulebook": ("size", "page_count", "binding"),
    "other": (),
}

INTEGER_SPEC_FIELDS: frozenset[str] = frozenset({"face_count", "page_count"})

SPEC_PLACEHOLDERS: dict[str, str] = {
    "size": "例如 standard / 63×88mm / a5",
    "material": "例如 paper / linen / plastic",
    "finish": "例如 matte / gloss / foil",
    "face_count": "正整数，例如 6",
    "shape": "例如 disc / cube / meeple",
    "color": "例如 natural / red",
    "thickness": "例如 2 mm",
    "fold_type": "例如 flat / two-panel / four-panel",
    "box_type": "例如 regular / magnetic / drawer",
    "page_count": "正整数，例如 24",
    "binding": "例如 saddle stitch / perfect / case",
    "description": "配件尺寸、材质或工艺说明",
}


class BomCompleteness(NamedTuple):
    """Structured BOM completeness result with percentage, confirmed count, and missing count."""

    percent: int
    confirmed_count: int
    missing_count: int


def compute_bom_completeness(
    bom: dict[str, Any] | None, quote_state: dict[str, Any] | None
) -> BomCompleteness:
    """Compute blocking-field completeness from BOM items and server quote blockers."""
    items = (bom or {}).get("items") or []
    blockers = (quote_state or {}).get("blocking_fields") or []
    missing_count = len(blockers)
    if not items:
        return BomCompleteness(0, 0, missing_count)

    confirmed_count = 0
    for item in items:
        if item.get("excluded_from_quote"):
            confirmed_count += 1
            continue
        category = str(item.get("category", ""))
        if category == "other":
            if item.get("customer_unit_price"):
                confirmed_count += 1
            continue
        specifications = item.get("specifications") or {}
        for field in CATEGORY_BLOCKING_FIELDS.get(category, ()):
            if _has_spec_value(specifications.get(field)):
                confirmed_count += 1

    if missing_count == 0:
        return BomCompleteness(100, confirmed_count, 0)
    total = confirmed_count + missing_count
    if total == 0:
        return BomCompleteness(0, 0, 0)
    percent = min(99, round(confirmed_count * 100 / total))
    return BomCompleteness(percent, confirmed_count, missing_count)


def format_specifications_summary(
    specifications: dict[str, Any] | None,
    unpriced_attributes: dict[str, Any] | None,
    labels: dict[str, str],
) -> str:
    """Format BOM fixed specifications and unpriced custom attributes into readable Chinese."""
    parts: list[str] = []
    for key, value in (specifications or {}).items():
        if _has_spec_value(value):
            parts.append(f"{labels.get(key, key)} {str(value).strip()}")

    custom_count = sum(
        1 for value in (unpriced_attributes or {}).values() if _has_spec_value(value)
    )
    if custom_count > 0:
        parts.append(f"+{custom_count} 项自定义")

    return " · ".join(parts) if parts else "待补充"


def format_timestamp_short(raw: str | None) -> str:
    """Convert an ISO-8601 timestamp string into tabular YYYY-MM-DD HH:MM format."""
    if raw is None:
        return "—"
    text = str(raw).strip()
    if not text:
        return "—"
    try:
        normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return text
    return parsed.strftime("%Y-%m-%d %H:%M")


def _format_tool_steps_summary(tool_steps: list[dict[str, Any]]) -> str:
    """Group known tool outcomes without counting pending work as completed."""
    committed_names: list[str] = []
    completed_names: list[str] = []
    pending_names: list[str] = []
    failed_names: list[str] = []
    for step in tool_steps:
        tool_name = str(step.get("tool") or step.get("tool_name") or "unknown").strip() or "unknown"
        status = step.get("status")
        if status == "failed":
            failed_names.append(tool_name)
        elif status == "committed":
            committed_names.append(tool_name)
        elif status == "pending":
            pending_names.append(tool_name)
        elif status == "completed":
            completed_names.append(tool_name)
    parts: list[str] = []
    if committed_names:
        parts.append(f"已提交 {len(committed_names)} 项（{', '.join(committed_names)}）")
    if completed_names:
        parts.append(f"已完成 {len(completed_names)} 项（{', '.join(completed_names)}）")
    if pending_names:
        parts.append(f"待确认 {len(pending_names)} 项（{', '.join(pending_names)}）")
    if failed_names:
        parts.append(f"失败 {len(failed_names)} 项（{', '.join(failed_names)}）")
    return "工具执行：" + " · ".join(parts) if parts else ""


def format_chat_transcript_html(messages: list[dict[str, Any]]) -> str:
    """Render user and AI messages as editorial press-proof HTML for QTextEdit."""
    if not messages:
        return ""
    p = PALETTE
    blocks: list[str] = []
    for message in messages:
        role = message.get("role", "assistant")
        content = str(message.get("content", ""))
        escaped = html.escape(content).replace("\r\n", "\n").replace("\n", "<br/>")
        tool_steps = message.get("tool_steps")
        tool_summary_html = ""
        if isinstance(tool_steps, list) and tool_steps:
            summary_text = _format_tool_steps_summary(tool_steps)
            if summary_text:
                tool_summary_html = (
                    f'<div style="font-size:11px;color:{p["ink_muted"]};margin-top:4px;">'
                    f'{html.escape(summary_text)}</div>'
                )
        if role == "user":
            blocks.append(
                f'<table width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:8px;">'
                f'<tr><td width="16%"></td>'
                f'<td style="background-color:{p["surface_alt"]};border:1px solid {p["border"]};'
                f'padding:7px 10px;">'
                f'<div style="font-size:12px;font-weight:700;color:{p["ink_secondary"]};'
                f'margin-bottom:4px;">你</div>'
                f'<div style="font-size:13px;color:{p["ink"]};line-height:1.5;">{escaped}</div>'
                f'{tool_summary_html}'
                f'</td></tr></table>'
            )
        else:
            blocks.append(
                f'<table width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:8px;">'
                f'<tr><td style="background-color:{p["surface"]};border:1px solid {p["border_subtle"]};'
                f'border-left:3px solid {p["accent"]};padding:7px 10px;">'
                f'<div style="font-size:12px;font-weight:700;color:{p["accent"]};'
                f'margin-bottom:4px;">AI</div>'
                f'<div style="font-size:13px;color:{p["ink"]};line-height:1.5;">{escaped}</div>'
                f'{tool_summary_html}'
                f'</td><td width="10%"></td></tr></table>'
            )
    return "<div style='margin:0;padding:0;'>" + "".join(blocks) + "</div>"


def _has_spec_value(value: Any) -> bool:
    """Return whether a specification value is non-null and non-blank."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


class ConstraintsStripWidget(Card):
    """Pinned header strip above chat displaying production set count and locked hard constraints."""

    def __init__(self, parent: QWidget | None = None) -> None:
        """Initialize the constraints strip layout and empty-state indicators."""
        super().__init__(parent)
        self.setObjectName("ConstraintsStrip")
        self.setAppearance(Card.Appearance.LayerAlt)
        self.chip_labels: list[QLabel] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title = QLabel("硬性约束", self)
        title.setObjectName("FieldLabel")
        self.production_count_label = QLabel("生产套数：1 套", self)
        self.production_count_label.setObjectName("MetaTag")
        self.empty_label = QLabel("无锁定规格", self)
        self.empty_label.setObjectName("MutedLabel")
        header.addWidget(title)
        header.addWidget(self.production_count_label)
        header.addStretch(1)
        header.addWidget(self.empty_label)
        root.addLayout(header)

        self._chips_container = QWidget(self)
        self._chips_layout = QGridLayout(self._chips_container)
        self._chips_layout.setContentsMargins(0, 0, 0, 0)
        self._chips_layout.setHorizontalSpacing(6)
        self._chips_layout.setVerticalSpacing(6)
        self._chips_container.setVisible(False)
        root.addWidget(self._chips_container)

    def set_constraints(
        self,
        production_set_count: int | None,
        hard_constraints: dict[str, dict[str, Any]] | None,
        bom_items: list[dict[str, Any]] | None = None,
    ) -> None:
        """Refresh the displayed production set count and locked specification chips."""
        count_text = f"{production_set_count:,} 套" if production_set_count else "未设置"
        self.production_count_label.setText(f"生产套数：{count_text}")
        self._clear_chips()

        name_by_id = {
            item["entry_id"]: item.get("name", "未命名配件")
            for item in (bom_items or [])
            if "entry_id" in item
        }
        chip_texts: list[str] = []
        for entry_id, fields in (hard_constraints or {}).items():
            component_name = name_by_id.get(entry_id, entry_id)
            for field, value in (fields or {}).items():
                if _has_spec_value(value):
                    field_label = SPECIFICATION_LABELS.get(field, field)
                    chip_texts.append(f"{component_name} · {field_label}: {value}")

        for index, text in enumerate(chip_texts):
            chip = QLabel(text, self._chips_container)
            chip.setObjectName("ConstraintChip")
            chip.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self._chips_layout.addWidget(chip, index // 2, index % 2)
            self.chip_labels.append(chip)

        has_chips = bool(self.chip_labels)
        self.empty_label.setVisible(not has_chips)
        self._chips_container.setVisible(has_chips)

    def chip_texts(self) -> list[str]:
        """Return the rendered text of all currently visible constraint chips."""
        return [chip.text() for chip in self.chip_labels]

    def _clear_chips(self) -> None:
        """Remove and schedule deletion for all existing constraint chip labels."""
        for chip in self.chip_labels:
            self._chips_layout.removeWidget(chip)
            chip.deleteLater()
        self.chip_labels.clear()


def format_money_fen(amount_fen: int) -> str:
    """Format an integer CNY amount in fen into tabular yuan text."""
    sign = "-" if amount_fen < 0 else ""
    yuan, fen = divmod(abs(amount_fen), 100)
    return f"{sign}¥{yuan:,}.{fen:02d}"


def format_price_delta_fen(difference_fen: int) -> str:
    """Format a signed whole-batch price delta relative to the standard quote option."""
    if difference_fen == 0:
        return "基准"
    if difference_fen > 0:
        return f"+{format_money_fen(difference_fen)}"
    return f"−{format_money_fen(abs(difference_fen))}"


def repolish(widget: QWidget) -> None:
    """Re-evaluate dynamic QSS properties on a Qt widget."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _format_quote_option_summary(changes: list[dict[str, Any]], difference_fen: int) -> str:
    """Generate a concise quote option summary directly from structured diff and delta fields."""
    if not changes:
        return "保持当前配置规格"
    if difference_fen < 0:
        return f"较标准型减少 {format_money_fen(abs(difference_fen))}"
    if difference_fen > 0:
        return f"较标准型增加 {format_money_fen(difference_fen)}"
    return "与标准型总价相同"


class QuoteOptionCardWidget(Card):
    """Single clickable quote option card displaying price, budget status, summary, and spec diffs."""

    clicked = Signal(str)

    def __init__(self, option: dict[str, Any], parent: QWidget | None = None) -> None:
        """Build a press-proof quote option card from a server quote option payload."""
        super().__init__(parent)
        self.level: str = str(option.get("level", ""))
        self.setObjectName("QuoteOptionCard")
        self.setProperty("selected", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.diff_labels: list[QLabel] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        self.title_label = QLabel(str(option.get("label", self.level)), self)
        self.title_label.setObjectName("PanelTitle")
        self.budget_badge = QLabel(self)
        self.budget_badge.setObjectName("StatusBadge")
        if option.get("budget_conflict"):
            self.budget_badge.setText(str(option.get("budget_message") or "超出预算"))
            self.budget_badge.setProperty("state", "danger")
        elif option.get("budget_total_fen") is not None:
            self.budget_badge.setText("预算内")
            self.budget_badge.setProperty("state", "ok")
        else:
            self.budget_badge.setText("未设预算")
            self.budget_badge.setProperty("state", "ok")
        repolish(self.budget_badge)
        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.budget_badge)
        layout.addLayout(header)

        per_set_fen = int(option.get("per_set_fen", 0))
        self.price_hero_label = QLabel(f"{format_money_fen(per_set_fen)} / 套", self)
        self.price_hero_label.setObjectName("PriceHero")
        layout.addWidget(self.price_hero_label)

        total_fen = int(option.get("total_fen", 0))
        difference = int(option.get("difference_from_standard_fen", 0))
        delta_text = format_price_delta_fen(difference)
        self.batch_summary_label = QLabel(
            f"整批 {format_money_fen(total_fen)} · {delta_text}", self
        )
        self.batch_summary_label.setObjectName("PriceSub")
        layout.addWidget(self.batch_summary_label)

        changes = list(option.get("changes") or [])
        rationale_text = _format_quote_option_summary(changes, difference)

        self.rationale_label = QLabel(rationale_text, self)
        self.rationale_label.setObjectName("MutedLabel")
        self.rationale_label.setWordWrap(True)
        layout.addWidget(self.rationale_label)

        for change in changes[:4]:
            field_label = change.get("field_label") or SPECIFICATION_LABELS.get(
                str(change.get("field", "")), str(change.get("field", ""))
            )
            diff_text = f"{field_label}: {change.get('from', '')} → {change.get('to', '')}"
            diff_label = QLabel(diff_text, self)
            diff_label.setObjectName("SpecChip")
            diff_label.setWordWrap(True)
            layout.addWidget(diff_label)
            self.diff_labels.append(diff_label)

        self.overflow_label: QLabel | None = None
        if len(changes) > 4:
            self.overflow_label = QLabel(f"另有 {len(changes) - 4} 项调整", self)
            self.overflow_label.setObjectName("MutedLabel")
            layout.addWidget(self.overflow_label)

        layout.addStretch(1)

    def set_selected(self, selected: bool) -> None:
        """Toggle the card visual selection state using Fluent-Qt widget theme overrides."""
        self.setProperty("selected", "true" if selected else "false")
        if selected:
            fluentqt.set_widget_theme_overrides(
                self,
                {
                    "light": {
                        "bgLayer": PALETTE["accent_soft"],
                        "strokeCard": PALETTE["accent"],
                    }
                },
            )
        else:
            fluentqt.set_widget_theme_overrides(self, {})
        repolish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Emit the quote option level when the user clicks the card with the left mouse button."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.level)
        super().mousePressEvent(event)


class QuoteOptionCardsRowWidget(QWidget):
    """Side-by-side container rendering economy, standard, and premium quote option cards."""

    option_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """Initialize the horizontal quote option card layout and selection state."""
        super().__init__(parent)
        self.cards: dict[str, QuoteOptionCardWidget] = {}
        self.selected_level: str | None = None
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

    def set_options(self, options: list[dict[str, Any]]) -> None:
        """Rebuild the quote option cards from the provided preview options list."""
        self.clear()
        for option in options:
            card = QuoteOptionCardWidget(option, self)
            card.clicked.connect(self._handle_card_clicked)
            self._layout.addWidget(card, 1)
            self.cards[card.level] = card

    def set_selected_level(self, level: str | None) -> None:
        """Select the card matching the given option level without emitting option_selected."""
        self.selected_level = level if level in self.cards else None
        for card_level, card in self.cards.items():
            card.set_selected(card_level == self.selected_level)

    def clear(self) -> None:
        """Remove all rendered quote option cards and reset the selection state."""
        for card in self.cards.values():
            self._layout.removeWidget(card)
            card.deleteLater()
        self.cards.clear()
        self.selected_level = None

    def _handle_card_clicked(self, level: str) -> None:
        """Update visual selection and notify listeners when a card is clicked."""
        self.set_selected_level(level)
        self.option_selected.emit(level)


class StructuredSpecEditor(QWidget):
    """Dynamic form editor rendering labeled LineEdit fields for the active BOM category."""

    specs_changed = Signal(dict)

    def __init__(self, category: str = "card", parent: QWidget | None = None) -> None:
        """Initialize the structured specification editor for the given initial category."""
        super().__init__(parent)
        self._category: str = ""
        self._syncing: bool = False
        self.field_inputs: dict[str, LineEdit] = {}
        self._form_layout = QFormLayout(self)
        self._form_layout.setContentsMargins(0, 0, 0, 0)
        self._form_layout.setHorizontalSpacing(10)
        self._form_layout.setVerticalSpacing(6)
        self.set_category(category)

    def set_category(self, category_key: str) -> None:
        """Rebuild the labeled input fields for the specified BOM category without emitting signals."""
        normalized = category_key if category_key in CATEGORY_SPEC_FIELDS else "other"
        if normalized == self._category and self.field_inputs:
            return
        self._syncing = True
        try:
            self._category = normalized
            self.field_inputs.clear()
            while self._form_layout.rowCount() > 0:
                self._form_layout.removeRow(0)
            for field in CATEGORY_SPEC_FIELDS[normalized]:
                label = QLabel(SPECIFICATION_LABELS.get(field, field), self)
                label.setObjectName("FieldLabel")
                line_edit = LineEdit(self)
                line_edit.setPlaceholderText(SPEC_PLACEHOLDERS.get(field, ""))
                line_edit.textChanged.connect(self._handle_field_edited)
                self._form_layout.addRow(label, line_edit)
                self.field_inputs[field] = line_edit
        finally:
            self._syncing = False

    def set_values(self, specs: dict[str, Any] | None) -> None:
        """Populate the current category inputs from a specification mapping without emitting signals."""
        data = specs or {}
        self._syncing = True
        try:
            for field, line_edit in self.field_inputs.items():
                value = data.get(field)
                text = "" if value is None else str(value)
                if line_edit.text() != text:
                    line_edit.setText(text)
        finally:
            self._syncing = False

    def values(self) -> dict[str, Any]:
        """Collect non-blank specification values from the active inputs."""
        result: dict[str, Any] = {}
        for field, line_edit in self.field_inputs.items():
            text = line_edit.text().strip()
            if not text:
                continue
            if field in INTEGER_SPEC_FIELDS:
                try:
                    result[field] = int(text)
                except ValueError:
                    result[field] = text
            else:
                result[field] = text
        return result

    def _handle_field_edited(self) -> None:
        """Emit the updated specification dictionary when the user edits any field."""
        if self._syncing:
            return
        self.specs_changed.emit(self.values())


class SubjectSwitchSubmission(NamedTuple):
    """Validated submission payload returned by SubjectDialog."""

    mode: Literal["access_key", "trial"]
    value: str
    draft_decision: Literal["save", "discard"]


class SubjectDialog(ContentDialog):
    """Unified Fluent-Qt dialog showing current subject info, quota, switch modes, and draft choice."""

    ACCESS_KEY_TAB_INDEX = 0
    TRIAL_TAB_INDEX = 1

    def __init__(
        self,
        subject: dict[str, Any] | None,
        has_current_project: bool,
        parent: QWidget | None = None,
    ) -> None:
        """Build the subject management dialog with access-key and trial-nickname switching."""
        super().__init__(parent)
        self.setTitle("访问主体管理")
        self.setPrimaryButtonText("确认切换")
        self.setCloseButtonText("取消")
        self.setDefaultButton(ContentDialogButton.Primary)
        self.setMinimumWidth(460)

        body = QWidget(self)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(12)

        layout.addWidget(self._build_summary_card(subject, body))

        self.mode_selector = SelectorBar(body)
        for text in ("客户访问密钥", "新建试用访问主体"):
            item = SelectorBarItem()
            item.text = text
            self.mode_selector.addItem(item)
        self.mode_selector.currentChanged.connect(self._on_mode_changed)
        layout.addWidget(self.mode_selector)

        self.mode_stack = QStackedWidget(body)
        self.mode_stack.addWidget(self._build_access_key_page(self.mode_stack))
        self.mode_stack.addWidget(self._build_trial_page(self.mode_stack))
        layout.addWidget(self.mode_stack)

        self.draft_card = self._build_draft_card(body, has_current_project)
        layout.addWidget(self.draft_card)

        self.setContent(body)
        self._primary_button = next(
            (btn for btn in self.findChildren(Button) if btn.text() == "确认切换"),
            None,
        )
        self.access_key_input.textChanged.connect(self._sync_primary_button_state)
        self.nickname_input.textChanged.connect(self._sync_primary_button_state)
        self.access_key_input.returnPressed.connect(self._submit_if_ready)
        self.nickname_input.returnPressed.connect(self._submit_if_ready)
        self._sync_primary_button_state()

    def _build_summary_card(self, subject: dict[str, Any] | None, parent: QWidget) -> Card:
        """Build the summary card showing current access subject identity and project quota."""
        summary_card = Card(parent)
        summary_card.setAppearance(Card.Appearance.LayerAlt)
        summary_layout = QFormLayout(summary_card)
        summary_layout.setContentsMargins(14, 12, 14, 12)
        summary_layout.setHorizontalSpacing(14)
        summary_layout.setVerticalSpacing(6)

        raw_nickname = subject.get("nickname") if isinstance(subject, dict) else None
        nickname = raw_nickname.strip() if isinstance(raw_nickname, str) and raw_nickname.strip() else "未设置"
        subject_id = str(subject.get("subject_id", "—")) if isinstance(subject, dict) else "—"
        projects_created = subject.get("projects_created") if isinstance(subject, dict) else None
        project_limit = subject.get("project_limit") if isinstance(subject, dict) else None
        if isinstance(projects_created, int) and isinstance(project_limit, int):
            quota_text = f"已创建 {projects_created} / 额度 {project_limit}"
        else:
            quota_text = "—"

        self.subject_name_label = QLabel(nickname, summary_card)
        self.subject_name_label.setObjectName("PanelTitle")
        self.subject_id_label = QLabel(subject_id, summary_card)
        self.subject_id_label.setObjectName("MutedLabel")
        self.quota_label = QLabel(quota_text, summary_card)
        self.quota_label.setObjectName("FieldLabel")

        summary_layout.addRow(self._label("当前访问主体", summary_card), self.subject_name_label)
        summary_layout.addRow(self._label("访问主体标识", summary_card), self.subject_id_label)
        summary_layout.addRow(self._label("项目额度", summary_card), self.quota_label)
        return summary_card

    def _build_draft_card(self, parent: QWidget, has_current_project: bool) -> Card:
        """Build the local draft retention choice card displayed when a project is active."""
        draft_card = Card(parent)
        draft_card.setAppearance(Card.Appearance.LayerAlt)
        draft_layout = QVBoxLayout(draft_card)
        draft_layout.setContentsMargins(14, 10, 14, 10)
        draft_layout.setSpacing(6)
        draft_hint = QLabel(
            "切换访问主体后会清空当前界面内存数据，请选择本机草稿的处理方式：",
            draft_card,
        )
        draft_hint.setObjectName("FieldLabel")
        draft_hint.setWordWrap(True)
        self.keep_draft_radio = RadioButton("保留加密草稿（推荐，切回原访问主体可继续）", draft_card)
        self.keep_draft_radio.setChecked(True)
        self.discard_draft_radio = RadioButton("丢弃当前本机草稿", draft_card)
        draft_layout.addWidget(draft_hint)
        draft_layout.addWidget(self.keep_draft_radio)
        draft_layout.addWidget(self.discard_draft_radio)
        draft_card.setVisible(has_current_project)
        return draft_card

    @staticmethod
    def _label(text: str, parent: QWidget) -> QLabel:
        """Create a muted form label inside the dialog."""
        label = QLabel(text, parent)
        label.setObjectName("FieldLabel")
        return label

    def _build_access_key_page(self, parent: QWidget) -> QWidget:
        """Build the customer access-key redemption input page."""
        page = QWidget(parent)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)
        hint = QLabel(
            "输入管理员发放的客户访问密钥以兑换访问主体会话。密钥不会保存在本机。",
            page,
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        self.access_key_input = PasswordBox(page)
        self.access_key_input.setPlaceholderText("输入客户访问密钥")
        layout.addWidget(hint)
        layout.addWidget(self.access_key_input)
        return page

    def _build_trial_page(self, parent: QWidget) -> QWidget:
        """Build the new trial subject nickname input page."""
        page = QWidget(parent)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)
        hint = QLabel(
            "输入展示昵称创建并切换到新的访问主体（是否允许免密钥建项取决于一次性试用模式）。",
            page,
        )
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        self.nickname_input = LineEdit(page)
        self.nickname_input.setPlaceholderText("例如：桌面设计团队")
        layout.addWidget(hint)
        layout.addWidget(self.nickname_input)
        return page

    def _on_mode_changed(self, index: int) -> None:
        """Sync the stacked input form with the selected subject-switch mode."""
        if 0 <= index < self.mode_stack.count():
            self.mode_stack.setCurrentIndex(index)
            self._sync_primary_button_state()

    def _sync_primary_button_state(self) -> None:
        """Enable the primary confirmation button only when the active input is non-empty."""
        if self._primary_button is None:
            return
        self._primary_button.setEnabled(bool(self.submission().value))

    def _submit_if_ready(self) -> None:
        """Accept the dialog via Enter key when the active input is non-empty."""
        if self.submission().value:
            self.done(ContentDialog.ResultPrimary)

    def clear_sensitive_inputs(self) -> None:
        """Clear sensitive access-key text from memory before tearing down the dialog."""
        self.access_key_input.clear()

    def submission(self) -> SubjectSwitchSubmission:
        """Return the selected mode ('access_key' or 'trial'), trimmed input, and draft decision."""
        draft_decision: Literal["save", "discard"] = (
            "discard" if self.discard_draft_radio.isChecked() else "save"
        )
        if self.mode_stack.currentIndex() == self.TRIAL_TAB_INDEX:
            return SubjectSwitchSubmission(
                "trial", self.nickname_input.text().strip(), draft_decision
            )
        return SubjectSwitchSubmission(
            "access_key", self.access_key_input.text().strip(), draft_decision
        )
