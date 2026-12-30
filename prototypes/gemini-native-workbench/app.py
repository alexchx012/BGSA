"""Runnable PySide6 + Qt Widgets native workbench prototype for BGSA.

Usage:
    uv run --with PySide6 python prototypes/gemini-native-workbench/app.py
    uv run --with PySide6 python prototypes/gemini-native-workbench/app.py --variant 2
    uv run --with PySide6 python prototypes/gemini-native-workbench/app.py --capture-screenshots
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from theme import NATIVE_LIGHT_QSS
from variants import Variant1MasterDetail, Variant2SplitLedger, Variant3TaskStudio
from widgets import (
    SCENARIO_STATES,
    AccessAccountDialog,
    ScenarioAlertBar,
    WorkbenchController,
)


VARIANT_TITLES = [
    "方案 1：主从装配台 (Master-Detail)",
    "方案 2：双核对照工作台 (Split Ledger)",
    "方案 3：任务切换工作室 (Task Studio)",
]


class BGSAPrototypeWindow(QMainWindow):
    def __init__(self, initial_variant: int = 1, initial_scenario: str = "normal") -> None:
        super().__init__()
        self.controller = WorkbenchController()
        self.setWindowTitle("BGSA 桌游配置助手 — 原生 Qt Widgets 工作台原型（测试版）")
        self.resize(1380, 840)

        self._build_toolbar()
        self._build_central()
        self._build_statusbar()

        self.controller.state_changed.connect(self._sync_chrome)
        self.variant_combo.setCurrentIndex(max(0, min(2, initial_variant - 1)))
        self._set_scenario_by_key(initial_scenario)
        self._sync_chrome()

    def _build_toolbar(self) -> None:
        tb = QToolBar("主工具栏")
        tb.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)

        brand = QLabel(" <b>BGSA 配置助手</b> ")
        tb.addWidget(brand)

        tb.addSeparator()
        tb.addWidget(QLabel(" 方案: "))
        self.variant_combo = QComboBox()
        self.variant_combo.addItems(VARIANT_TITLES)
        self.variant_combo.currentIndexChanged.connect(self._on_variant_changed)
        tb.addWidget(self.variant_combo)

        tb.addSeparator()
        tb.addWidget(QLabel(" 项目: "))
        self.project_combo = QComboBox()
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        tb.addWidget(self.project_combo)

        self.new_proj_btn = QPushButton("＋ 新建")
        self.new_proj_btn.setToolTip("新建配置项目（按访问主体额度计量）")
        self.new_proj_btn.clicked.connect(self._on_new_project)
        tb.addWidget(self.new_proj_btn)

        self.undo_btn = QPushButton("↶ 撤销")
        self.undo_btn.setToolTip("撤销上次配置或方案变更")
        self.undo_btn.clicked.connect(self._on_undo)
        tb.addWidget(self.undo_btn)

        tb.addSeparator()
        tb.addWidget(QLabel(" 状态: "))
        self.scenario_combo = QComboBox()
        for _, label in SCENARIO_STATES:
            self.scenario_combo.addItem(label)
        self.scenario_combo.currentIndexChanged.connect(self._on_scenario_changed)
        tb.addWidget(self.scenario_combo)

        spacer = QWidget()
        spacer.setMinimumWidth(10)
        from PySide6.QtWidgets import QSizePolicy
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)

        self.account_btn = QPushButton()
        self.account_btn.clicked.connect(self._on_account)
        tb.addWidget(self.account_btn)

    def _build_central(self) -> None:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.alert_bar = ScenarioAlertBar(self.controller)
        lay.addWidget(self.alert_bar)

        self.stack = QStackedWidget()
        self.v1 = Variant1MasterDetail(self.controller)
        self.v2 = Variant2SplitLedger(self.controller)
        self.v3 = Variant3TaskStudio(self.controller)
        self.stack.addWidget(self.v1)
        self.stack.addWidget(self.v2)
        self.stack.addWidget(self.v3)
        lay.addWidget(self.stack, 1)

        self.setCentralWidget(host)

    def _build_statusbar(self) -> None:
        sb = QStatusBar()
        self.setStatusBar(sb)

        self.conn_lbl = QLabel()
        self.endpoint_lbl = QLabel()
        self.version_lbl = QLabel()
        self.beta_lbl = QLabel("测试版")
        self.beta_lbl.setObjectName("BadgeBeta")
        self.proto_lbl = QLabel("本地模拟原型 · 无真实 API / 无密钥")
        self.proto_lbl.setObjectName("Muted")

        sb.addWidget(self.conn_lbl)
        sb.addWidget(QLabel(" | "))
        sb.addWidget(self.endpoint_lbl)
        sb.addWidget(QLabel(" | "))
        sb.addWidget(self.version_lbl)
        sb.addPermanentWidget(self.proto_lbl)
        sb.addPermanentWidget(self.beta_lbl)

    def _on_variant_changed(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)

    def _on_project_changed(self, idx: int) -> None:
        if idx >= 0 and idx != self.controller.active_project_idx:
            self.controller.select_project(idx)

    def _on_scenario_changed(self, idx: int) -> None:
        key = SCENARIO_STATES[idx][0]
        self.controller.set_scenario(key)

    def _set_scenario_by_key(self, key: str) -> None:
        for i, (k, _) in enumerate(SCENARIO_STATES):
            if k == key:
                self.scenario_combo.setCurrentIndex(i)
                self.controller.set_scenario(k)
                break

    def _on_new_project(self) -> None:
        subj = self.controller.subject
        if subj.quota_used >= subj.quota_total or subj.key_status in ("已暂停", "已撤销", "主体已封禁"):
            QMessageBox.information(
                self,
                "新建项目受限",
                f"当前访问主体（{subj.subject_id}）额度为 {subj.quota_used}/{subj.quota_total}，状态：{subj.key_status}。\n"
                "已有项目仍可继续编辑与报价；如需新建配置项目，请使用有效客户访问密钥。",
            )
            return
        QMessageBox.information(self, "原型提示", "本地原型已包含 2 个示例项目，可在下拉框切换体验。")

    def _on_undo(self) -> None:
        self.controller.undo_last_change()

    def _on_account(self) -> None:
        AccessAccountDialog(self.controller, self).exec()

    def _sync_chrome(self) -> None:
        subj = self.controller.subject
        proj = self.controller.active_project
        cur_q = proj.quotes[0]

        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for p in self.controller.projects:
            self.project_combo.addItem(f"{p.name} ({p.production_qty}套)")
        self.project_combo.setCurrentIndex(self.controller.active_project_idx)
        self.project_combo.blockSignals(False)

        self.undo_btn.setEnabled(self.controller.can_undo)
        self.account_btn.setText(f"客户：{subj.nickname} · {subj.mode} ({subj.quota_used}/{subj.quota_total})")
        self.alert_bar.refresh()

        # Status bar indicators
        sc = self.controller.scenario_key
        if sc == "timeout":
            self.conn_lbl.setText("🟠 连接超时（草稿已保留）")
        elif sc == "conflict":
            self.conn_lbl.setText("🔴 版本冲突待处理")
        elif sc == "waiting":
            self.conn_lbl.setText("🔵 请求处理中 (2/5轮)")
        else:
            self.conn_lbl.setText("🟢 已连接")
        self.endpoint_lbl.setText(f"固定服务：{subj.server_url}")
        self.version_lbl.setText(
            f"配置 v{proj.version} · 报价规则 {cur_q.rule_version} · 客户端 {subj.client_version}"
        )


def capture_all_screenshots(out_dir: Path) -> None:
    """Render each variant + key interactive state to PNG screenshots."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(NATIVE_LIGHT_QSS)

    win = BGSAPrototypeWindow(initial_variant=1, initial_scenario="normal")
    win.resize(1400, 860)
    win.show()
    app.processEvents()

    shots = [
        (1, "normal", None, "variant-1-master-detail.png"),
        (2, "normal", None, "variant-2-split-ledger.png"),
        (3, "normal", None, "variant-3-task-studio.png"),
        (2, "timeout", "plans", "state-plan-comparison-and-recovery.png"),
    ]

    def run_captures() -> None:
        for variant_idx, scenario, sub_tab, filename in shots:
            win.variant_combo.setCurrentIndex(variant_idx - 1)
            win._set_scenario_by_key(scenario)
            if sub_tab == "plans":
                win.v2.tabs.setCurrentIndex(1)
            else:
                win.v1.tabs.setCurrentIndex(0)
                win.v2.tabs.setCurrentIndex(0)
            app.processEvents()
            pixmap = win.grab()
            target = out_dir / filename
            pixmap.save(str(target), "PNG")
            print(f"Saved {target}")
        app.quit()

    QTimer.singleShot(250, run_captures)
    app.exec()


def main() -> None:
    parser = argparse.ArgumentParser(description="BGSA PySide6 Native Workbench Prototype")
    parser.add_argument("--variant", type=int, choices=[1, 2, 3], default=1, help="Initial layout variant (1-3)")
    parser.add_argument(
        "--scenario",
        choices=[k for k, _ in SCENARIO_STATES],
        default="normal",
        help="Initial operational/recovery scenario",
    )
    parser.add_argument(
        "--capture-screenshots",
        action="store_true",
        help="Render screenshots for all 3 variants and exit",
    )
    args = parser.parse_args()

    if args.capture_screenshots:
        capture_all_screenshots(Path(__file__).resolve().parent)
        return

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(NATIVE_LIGHT_QSS)
    win = BGSAPrototypeWindow(initial_variant=args.variant, initial_scenario=args.scenario)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
