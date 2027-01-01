from datetime import datetime
import html
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import LineEdit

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


def compute_bom_completeness(
    bom: dict[str, Any] | None, quote_state: dict[str, Any] | None
) -> tuple[int, int, int]:
    """Compute (percent, confirmed_count, missing_blocking_count) from BOM items and quote blockers."""
    items = (bom or {}).get("items") or []
    blockers = (quote_state or {}).get("blocking_fields") or []
    missing_count = len(blockers)
    if not items:
        return (0, 0, missing_count)

    confirmed_count = 0
    for item in items:
        if item.get("excluded_from_quote"):
            confirmed_count += 1
            continue
        if item.get("category") == "other" and item.get("customer_unit_price"):
            confirmed_count += 1
        specifications = item.get("specifications") or {}
        for value in specifications.values():
            if _has_spec_value(value):
                confirmed_count += 1

    total = confirmed_count + missing_count
    if total == 0:
        return (0, 0, 0)
    if missing_count == 0:
        return (100, confirmed_count, 0)
    percent = min(99, round(confirmed_count * 100 / total))
    return (percent, confirmed_count, missing_count)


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
        if role == "user":
            blocks.append(
                f'<table width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:8px;">'
                f'<tr><td width="16%"></td>'
                f'<td style="background-color:{p["surface_alt"]};border:1px solid {p["border"]};'
                f'padding:7px 10px;">'
                f'<div style="font-size:12px;font-weight:700;color:{p["ink_secondary"]};'
                f'margin-bottom:4px;">你</div>'
                f'<div style="font-size:13px;color:{p["ink"]};line-height:1.5;">{escaped}</div>'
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


class ConstraintsStripWidget(QFrame):
    """Pinned header strip above chat displaying production set count and locked hard constraints."""

    def __init__(self, parent: QWidget | None = None) -> None:
        """Initialize the constraints strip layout and empty-state indicators."""
        super().__init__(parent)
        self.setObjectName("ConstraintsStrip")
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
        self.production_count_label.setObjectName("VersionTag")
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


def _format_money_fen(amount_fen: int) -> str:
    """Format an integer CNY amount in fen into tabular yuan text."""
    sign = "-" if amount_fen < 0 else ""
    yuan, fen = divmod(abs(amount_fen), 100)
    return f"{sign}¥{yuan:,}.{fen:02d}"


def _repolish(widget: QWidget) -> None:
    """Re-evaluate dynamic QSS properties on a Qt widget."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class TierCardWidget(QFrame):
    """Single clickable tier comparison card displaying price, budget status, rationale, and spec diffs."""

    clicked = Signal(str)

    def __init__(self, option: dict[str, Any], parent: QWidget | None = None) -> None:
        """Build a press-proof tier card from a server quote option payload."""
        super().__init__(parent)
        self.level: str = str(option.get("level", ""))
        self.setObjectName("TierCard")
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
        self.budget_badge.setObjectName("ConnectionBadge")
        if option.get("budget_conflict"):
            self.budget_badge.setText(str(option.get("budget_message") or "超出预算"))
            self.budget_badge.setProperty("state", "danger")
        elif option.get("budget_total_fen") is not None:
            self.budget_badge.setText("预算内")
            self.budget_badge.setProperty("state", "ok")
        else:
            self.budget_badge.setText("未设预算")
            self.budget_badge.setProperty("state", "ok")
        _repolish(self.budget_badge)
        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.budget_badge)
        layout.addLayout(header)

        per_set_fen = int(option.get("per_set_fen", 0))
        self.price_hero_label = QLabel(f"{_format_money_fen(per_set_fen)} / 套", self)
        self.price_hero_label.setObjectName("PriceHero")
        layout.addWidget(self.price_hero_label)

        total_fen = int(option.get("total_fen", 0))
        difference = int(option.get("difference_from_standard_fen", 0))
        if difference == 0:
            delta_text = "基准"
        elif difference > 0:
            delta_text = f"+{_format_money_fen(difference)}"
        else:
            delta_text = f"−{_format_money_fen(abs(difference))}"
        self.batch_summary_label = QLabel(
            f"整批 {_format_money_fen(total_fen)} · {delta_text}", self
        )
        self.batch_summary_label.setObjectName("PriceSub")
        layout.addWidget(self.batch_summary_label)

        changes = list(option.get("changes") or [])
        raw_reason = str(option.get("difference_reason", "")).strip()
        if changes:
            rationale_text = raw_reason.split("，原因是", 1)[0].strip()
        else:
            rationale_text = "保持当前配置规格"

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
        """Toggle the card visual selection state and repolish its stylesheet."""
        self.setProperty("selected", "true" if selected else "false")
        _repolish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Emit the tier level when the user clicks the card with the left mouse button."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.level)
        super().mousePressEvent(event)


class TierCardsRowWidget(QWidget):
    """Side-by-side container rendering economy, standard, and premium tier cards."""

    tier_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """Initialize the horizontal tier card layout and selection state."""
        super().__init__(parent)
        self.cards: dict[str, TierCardWidget] = {}
        self.selected_level: str | None = None
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

    def set_options(self, options: list[dict[str, Any]]) -> None:
        """Rebuild the tier cards from the provided preview options list."""
        self.clear()
        for option in options:
            card = TierCardWidget(option, self)
            card.clicked.connect(self._handle_card_clicked)
            self._layout.addWidget(card, 1)
            self.cards[card.level] = card

    def set_selected_level(self, level: str | None) -> None:
        """Select the card matching the given tier level without emitting tier_selected."""
        self.selected_level = level if level in self.cards else None
        for card_level, card in self.cards.items():
            card.set_selected(card_level == self.selected_level)

    def clear(self) -> None:
        """Remove all rendered tier cards and reset the selection state."""
        for card in self.cards.values():
            self._layout.removeWidget(card)
            card.deleteLater()
        self.cards.clear()
        self.selected_level = None

    def _handle_card_clicked(self, level: str) -> None:
        """Update visual selection and notify listeners when a card is clicked."""
        self.set_selected_level(level)
        self.tier_selected.emit(level)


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
