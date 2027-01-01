import fluentqt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication
from fluentqt import Theme

PALETTE: dict[str, str] = {
    "canvas": "#F2F0EB",
    "surface": "#FCFBF8",
    "surface_alt": "#EAE7DF",
    "surface_hover": "#E3DFD5",
    "border": "#D4CFC4",
    "border_subtle": "#E6E2D8",
    "border_strong": "#B5AEA0",
    "ink": "#171614",
    "ink_secondary": "#4A4741",
    "ink_muted": "#605B53",
    "primary_fill": "#1C1B18",
    "primary_hover": "#302E2A",
    "primary_text": "#FCFBF8",
    "accent": "#B83B22",
    "accent_hover": "#992F1A",
    "accent_soft": "#F8ECE9",
    "accent_border": "#DFB3A8",
    "success": "#24593B",
    "success_soft": "#EAF2EC",
    "success_border": "#BBD4C3",
    "warning": "#8C5412",
    "warning_soft": "#F9EFE0",
    "warning_border": "#DFC59C",
    "danger": "#A4281D",
    "danger_soft": "#FAEAE7",
    "danger_border": "#E3B4AD",
}

UI_FONT_FAMILY = "Microsoft YaHei UI"
UI_FONT_STACK = '"Microsoft YaHei UI", "Segoe UI", sans-serif'
MONO_FONT_STACK = '"Cascadia Mono", "Consolas", "SFMono-Regular", monospace'


def build_workbench_qss() -> str:
    """Build the Heidelberg Press-Proof Ledger Qt stylesheet for the client workbench."""
    p = PALETTE
    return f"""
QMainWindow, QDialog {{
    background-color: {p['canvas']};
    color: {p['ink']};
    font-family: {UI_FONT_STACK};
    font-size: 13px;
}}

QWidget {{
    color: {p['ink']};
    font-family: {UI_FONT_STACK};
    font-size: 13px;
}}

QFrame#TopToolbar {{
    background-color: {p['surface']};
    border: none;
    border-bottom: 1px solid {p['border']};
}}

QLabel#BrandMark {{
    color: {p['primary_fill']};
    font-family: {MONO_FONT_STACK};
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 1.2px;
    padding: 3px 8px 3px 10px;
    border-left: 3px solid {p['accent']};
}}

QLabel#ToolbarDivider {{
    background-color: {p['border']};
    min-width: 1px;
    max-width: 1px;
    margin: 4px 4px;
}}

QStatusBar {{
    background-color: {p['surface']};
    border-top: 1px solid {p['border']};
    color: {p['ink_secondary']};
    font-size: 12px;
    padding: 2px 8px;
}}

QStatusBar::item {{
    border: none;
}}

QLabel#BetaBadge {{
    background-color: {p['warning_soft']};
    color: {p['warning']};
    border: 1px solid {p['warning_border']};
    border-radius: 2px;
    padding: 2px 7px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#ConnectionBadge,
QLabel#StatusBadge {{
    background-color: {p['success_soft']};
    color: {p['success']};
    border: 1px solid {p['success_border']};
    border-radius: 2px;
    padding: 2px 7px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#ConnectionBadge[state="ok"],
QLabel#StatusBadge[state="ok"] {{
    background-color: {p['success_soft']};
    color: {p['success']};
    border: 1px solid {p['success_border']};
}}

QLabel#ConnectionBadge[state="warning"],
QLabel#StatusBadge[state="warning"] {{
    background-color: {p['warning_soft']};
    color: {p['warning']};
    border: 1px solid {p['warning_border']};
}}

QLabel#ConnectionBadge[state="danger"],
QLabel#StatusBadge[state="danger"] {{
    background-color: {p['danger_soft']};
    color: {p['danger']};
    border: 1px solid {p['danger_border']};
}}

QFrame#AlertBar {{
    background-color: {p['warning_soft']};
    border: 1px solid {p['warning_border']};
    border-left: 3px solid {p['warning']};
    border-radius: 3px;
}}

QFrame#AlertBar[severity="warning"] {{
    background-color: {p['warning_soft']};
    border: 1px solid {p['warning_border']};
    border-left: 3px solid {p['warning']};
}}

QFrame#AlertBar[severity="danger"] {{
    background-color: {p['danger_soft']};
    border: 1px solid {p['danger_border']};
    border-left: 3px solid {p['danger']};
}}

QLabel#AlertText {{
    color: {p['ink']};
    font-size: 12px;
    font-weight: 600;
}}

QFrame#PanelCard {{
    background-color: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 4px;
}}

QFrame#QuoteBanner {{
    background-color: {p['surface']};
    border: 1px solid {p['border']};
    border-top: 2px solid {p['primary_fill']};
    border-radius: 4px;
}}

QFrame#ProjectDrawer {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['border']};
    border-radius: 4px;
}}

QFrame#ConstraintsStrip {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['border_subtle']};
    border-left: 3px solid {p['accent']};
    border-radius: 3px;
}}

QFrame#PrivacyStrip {{
    background-color: {p['warning_soft']};
    border: 1px solid {p['warning_border']};
    border-radius: 3px;
}}

QFrame#PrivacyStrip[acknowledged="true"] {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['border_subtle']};
}}

QFrame#QuoteOptionCard {{
    background-color: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 4px;
}}

QFrame#QuoteOptionCard:hover {{
    background-color: {p['surface_hover']};
    border: 1px solid {p['border_strong']};
}}

QFrame#QuoteOptionCard[selected="true"] {{
    background-color: {p['accent_soft']};
    border: 1px solid {p['accent']};
    border-top: 3px solid {p['accent']};
}}

QScrollArea#CleanScroll {{
    background-color: transparent;
    border: none;
}}

QScrollArea#CleanScroll > QWidget > QWidget {{
    background-color: transparent;
}}

QLabel#PanelTitle {{
    color: {p['ink']};
    font-size: 15px;
    font-weight: 700;
}}

QLabel#ProjectTitle {{
    color: {p['ink']};
    font-size: 16px;
    font-weight: 700;
}}

QLabel#PriceHero {{
    color: {p['accent']};
    font-family: {MONO_FONT_STACK};
    font-size: 20px;
    font-weight: 700;
}}

QLabel#PriceSub {{
    color: {p['ink_secondary']};
    font-family: {MONO_FONT_STACK};
    font-size: 12px;
}}

QLabel#MutedLabel {{
    color: {p['ink_muted']};
    font-size: 12px;
}}

QLabel#FieldLabel {{
    color: {p['ink_secondary']};
    font-size: 12px;
    font-weight: 600;
}}

QLabel#VersionTag,
QLabel#MetaTag {{
    background-color: {p['surface_alt']};
    color: {p['ink_secondary']};
    border: 1px solid {p['border']};
    border-radius: 2px;
    padding: 1px 6px;
    font-family: {MONO_FONT_STACK};
    font-size: 12px;
    font-weight: 600;
}}

QLabel#ConstraintChip {{
    background-color: {p['accent_soft']};
    color: {p['accent']};
    border: 1px solid {p['accent_border']};
    border-radius: 2px;
    padding: 2px 7px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#SpecChip {{
    background-color: {p['surface_alt']};
    color: {p['ink_secondary']};
    border: 1px solid {p['border']};
    border-radius: 2px;
    padding: 2px 6px;
    font-size: 12px;
}}

QProgressBar#CompletenessBar {{
    background-color: {p['surface_alt']};
    border: 1px solid {p['border']};
    border-radius: 2px;
    min-height: 6px;
    max-height: 6px;
}}

QProgressBar#CompletenessBar::chunk {{
    background-color: {p['accent']};
    border-radius: 1px;
}}

QTabWidget#LedgerTabs::pane {{
    background-color: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: 4px;
    top: -1px;
}}

QTabWidget#LedgerTabs QTabBar::tab {{
    background-color: {p['surface_alt']};
    color: {p['ink_secondary']};
    border: 1px solid {p['border']};
    border-bottom: none;
    border-top-left-radius: 3px;
    border-top-right-radius: 3px;
    padding: 7px 14px;
    margin-right: 2px;
    font-size: 13px;
}}

QTabWidget#LedgerTabs QTabBar::tab:hover {{
    background-color: {p['surface_hover']};
    color: {p['ink']};
}}

QTabWidget#LedgerTabs QTabBar::tab:selected {{
    background-color: {p['surface']};
    color: {p['ink']};
    font-weight: 700;
    border-top: 2px solid {p['accent']};
}}

QTextEdit#ChatTranscript {{
    background-color: {p['surface']};
    color: {p['ink']};
    border: 1px solid {p['border_subtle']};
    border-radius: 3px;
    padding: 8px;
    font-size: 13px;
}}

QTextEdit#MonoEditor {{
    background-color: {p['surface']};
    color: {p['ink']};
    border: 1px solid {p['border_strong']};
    border-radius: 3px;
    padding: 6px;
    font-family: {MONO_FONT_STACK};
    font-size: 12px;
}}

QTableWidget {{
    background-color: {p['surface']};
    alternate-background-color: {p['canvas']};
    color: {p['ink']};
    border: 1px solid {p['border']};
    border-radius: 3px;
    gridline-color: {p['border_subtle']};
    selection-background-color: {p['accent_soft']};
    selection-color: {p['ink']};
    outline: 0;
    font-size: 13px;
}}

QTableWidget::item {{
    padding: 6px 8px;
}}

QTableWidget::item:hover {{
    background-color: {p['surface_hover']};
}}

QTableWidget::item:selected,
QTableWidget::item:selected:active,
QTableWidget::item:selected:!active {{
    background-color: {p['accent_soft']};
    color: {p['ink']};
}}

QHeaderView::section {{
    background-color: {p['surface_alt']};
    color: {p['ink_secondary']};
    font-size: 12px;
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid {p['border']};
    border-right: 1px solid {p['border_subtle']};
}}

QTableCornerButton::section {{
    background-color: {p['surface_alt']};
    border: none;
    border-bottom: 1px solid {p['border']};
    border-right: 1px solid {p['border_subtle']};
}}

QSplitter::handle {{
    background-color: {p['border']};
}}

QSplitter::handle:horizontal {{
    width: 1px;
    margin: 4px 4px;
}}

QSplitter::handle:vertical {{
    height: 1px;
    margin: 4px 4px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 0 2px;
}}

QScrollBar::handle:vertical {{
    background-color: {p['border_strong']};
    border-radius: 3px;
    min-height: 28px;
}}

QScrollBar::handle:horizontal {{
    background-color: {p['border_strong']};
    border-radius: 3px;
    min-width: 28px;
}}

QScrollBar::handle:hover {{
    background-color: {p['ink_muted']};
}}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
}}

QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical,
QScrollBar::add-page:horizontal,
QScrollBar::sub-page:horizontal {{
    background: transparent;
}}
""".strip()


def apply_workbench_theme(app: QApplication) -> None:
    """Apply Fluent-Qt theme tokens, Heidelberg Press-Proof Ledger typography, selection palette, and QSS."""
    fluentqt.initialize_resources()
    fluentqt.set_theme(Theme.Light)
    fluentqt.set_accent_color(QColor(PALETTE["primary_fill"]))
    fluentqt.apply_theme_overrides(
        {
            "light": {
                "bgCanvas": PALETTE["canvas"],
                "bgLayer": PALETTE["surface"],
                "bgLayerAlt": PALETTE["surface_alt"],
                "bgSolid": PALETTE["surface"],
                "strokeCard": PALETTE["border"],
                "strokeDefault": PALETTE["border"],
                "strokeDivider": PALETTE["border_subtle"],
                "strokeStrong": PALETTE["border_strong"],
                "accentDefault": PALETTE["primary_fill"],
                "accentSecondary": PALETTE["primary_hover"],
                "textPrimary": PALETTE["ink"],
                "textSecondary": PALETTE["ink_secondary"],
                "textTertiary": PALETTE["ink_muted"],
                "textOnAccent": PALETTE["primary_text"],
                "textAccentPrimary": PALETTE["accent"],
                "systemSuccess": PALETTE["success"],
                "systemSuccessBg": PALETTE["success_soft"],
                "systemCaution": PALETTE["warning"],
                "systemCautionBg": PALETTE["warning_soft"],
                "systemCritical": PALETTE["danger"],
                "systemCriticalBg": PALETTE["danger_soft"],
            }
        }
    )
    font = QFont(UI_FONT_FAMILY)
    font.setPixelSize(13)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)
    palette = app.palette()
    highlight_color = QColor(PALETTE["accent_soft"])
    highlighted_text = QColor(PALETTE["ink"])
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        palette.setColor(group, QPalette.ColorRole.Highlight, highlight_color)
        palette.setColor(group, QPalette.ColorRole.HighlightedText, highlighted_text)
    app.setPalette(palette)
    app.setStyleSheet(build_workbench_qss())
