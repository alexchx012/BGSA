"""Clean Windows 10/11 native-feeling Qt Widgets stylesheet for BGSA prototype."""

NATIVE_LIGHT_QSS = """
QMainWindow, QDialog {
    background-color: #f3f5f8;
    color: #182433;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 9.5pt;
}

QWidget {
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    color: #182433;
}

QToolBar {
    background-color: #ffffff;
    border: none;
    border-bottom: 1px solid #d8e0ea;
    spacing: 8px;
    padding: 6px 12px;
}

QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #d8e0ea;
    color: #4f6075;
    font-size: 8.5pt;
}

QStatusBar::item {
    border: none;
}

QFrame#Card, QFrame#Panel {
    background-color: #ffffff;
    border: 1px solid #d8e0ea;
    border-radius: 6px;
}

QFrame#SoftCard {
    background-color: #f7f9fc;
    border: 1px solid #e1e8f0;
    border-radius: 6px;
}

QFrame#AccentBanner {
    background-color: #eef4ff;
    border: 1px solid #c6dafc;
    border-radius: 6px;
}

QFrame#WarnBanner {
    background-color: #fff7e6;
    border: 1px solid #f0d08a;
    border-radius: 6px;
}

QFrame#ErrorBanner {
    background-color: #fff1f0;
    border: 1px solid #f5b7b1;
    border-radius: 6px;
}

QLabel#SectionTitle {
    font-size: 10.5pt;
    font-weight: 700;
    color: #142234;
}

QLabel#Muted {
    color: #5f7187;
    font-size: 8.5pt;
}

QLabel#Kicker {
    color: #6b7d94;
    font-size: 8pt;
    font-weight: 700;
}

QLabel#PriceHero {
    font-size: 17pt;
    font-weight: 700;
    color: #164ea6;
}

QLabel#BadgeBeta {
    background-color: #fff3d6;
    color: #8c5303;
    border: 1px solid #ecc97d;
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 8pt;
    font-weight: 700;
}

QLabel#BadgeOk {
    background-color: #e6f6f0;
    color: #0f7055;
    border: 1px solid #b5e3d3;
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 8pt;
    font-weight: 600;
}

QLabel#BadgeWarn {
    background-color: #fff4dd;
    color: #965d08;
    border: 1px solid #efd08e;
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 8pt;
    font-weight: 600;
}

QLabel#BadgeBlue {
    background-color: #e9f1ff;
    color: #1d58b8;
    border: 1px solid #c3d7fb;
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 8pt;
    font-weight: 600;
}

QLabel#BadgeError {
    background-color: #fdecea;
    color: #b3261e;
    border: 1px solid #f2b8b5;
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 8pt;
    font-weight: 600;
}

QPushButton {
    background-color: #ffffff;
    border: 1px solid #c7d2e0;
    border-radius: 5px;
    padding: 5px 11px;
    color: #182433;
    min-height: 22px;
}

QPushButton:hover {
    background-color: #f3f7fc;
    border-color: #9cb2ce;
}

QPushButton:pressed {
    background-color: #e6eef8;
}

QPushButton:disabled {
    background-color: #f4f6f9;
    color: #9aa7b8;
    border-color: #dfe5ee;
}

QPushButton#PrimaryBtn {
    background-color: #1f62c9;
    border: 1px solid #1a54ad;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#PrimaryBtn:hover {
    background-color: #1a54ad;
}

QPushButton#PrimaryBtn:disabled {
    background-color: #9eb9e3;
    border-color: #9eb9e3;
}

QPushButton#ModeBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 6px 14px;
    font-weight: 600;
    color: #46576c;
}

QPushButton#ModeBtn:hover {
    background-color: #eef3fa;
}

QPushButton#ModeBtn:checked {
    background-color: #e7f0ff;
    border-color: #b9d2fb;
    color: #184ea6;
}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background-color: #ffffff;
    border: 1px solid #c7d2e0;
    border-radius: 5px;
    padding: 4px 8px;
    color: #182433;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {
    border-color: #1f62c9;
}

QTabWidget::pane {
    border: 1px solid #d8e0ea;
    background: #ffffff;
    border-radius: 6px;
    top: -1px;
}

QTabBar::tab {
    background: #edf1f6;
    border: 1px solid #d8e0ea;
    border-bottom: none;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    padding: 6px 14px;
    margin-right: 3px;
    color: #4a5c72;
}

QTabBar::tab:selected {
    background: #ffffff;
    color: #184ea6;
    font-weight: 600;
}

QTableWidget, QTreeWidget {
    background-color: #ffffff;
    border: 1px solid #d8e0ea;
    border-radius: 5px;
    gridline-color: #edf1f6;
    selection-background-color: #e7f0ff;
    selection-color: #142234;
    alternate-background-color: #fafbfd;
}

QHeaderView::section {
    background-color: #f4f7fb;
    color: #506278;
    font-weight: 600;
    font-size: 8.5pt;
    border: none;
    border-bottom: 1px solid #d8e0ea;
    border-right: 1px solid #e7edf4;
    padding: 6px 8px;
}

QProgressBar {
    background-color: #e7edf5;
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
}

QProgressBar::chunk {
    background-color: #1f8a68;
    border-radius: 4px;
}

QSplitter::handle {
    background-color: #e2e8f0;
}

QSplitter::handle:hover {
    background-color: #b7c8df;
}
"""
