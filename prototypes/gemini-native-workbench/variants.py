"""Three structurally distinct PySide6 + Qt Widgets workbench layout variants for BGSA."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from model import compute_completeness
from widgets import (
    BomTableWidget,
    ChangeLogWidget,
    ChatPanelWidget,
    PlanComparisonWidget,
    QuoteHistoryWidget,
    SpecInspectorWidget,
    WorkbenchController,
)


# ---------------------------------------------------------------------------
# Variant 1: Master-Detail Inspector Workbench (主从装配台)
# Left: Project + Component Tree | Center: KPI + Tabbed Master-Detail BOM/Plans/Quotes | Right: Collapsible AI Copilot
# ---------------------------------------------------------------------------

class Variant1MasterDetail(QWidget):
    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)

        # 1. Left Engineering Tree Rail
        left_panel = QFrame()
        left_panel.setObjectName("Card")
        left_panel.setMinimumWidth(215)
        left_panel.setMaximumWidth(280)
        ll = QVBoxLayout(left_panel)
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(8)

        lt = QLabel("项目与配件导航")
        lt.setObjectName("SectionTitle")
        ll.addWidget(lt)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(self._on_tree_clicked)
        ll.addWidget(self.tree, 1)

        self.quota_card = QFrame()
        self.quota_card.setObjectName("SoftCard")
        ql = QVBoxLayout(self.quota_card)
        ql.setContentsMargins(8, 8, 8, 8)
        ql.setSpacing(3)
        qk = QLabel("访问主体与额度")
        qk.setObjectName("Kicker")
        self.quota_lbl = QLabel()
        self.quota_lbl.setWordWrap(True)
        self.quota_lbl.setObjectName("Muted")
        ql.addWidget(qk)
        ql.addWidget(self.quota_lbl)
        ll.addWidget(self.quota_card)
        self.main_splitter.addWidget(left_panel)

        # 2. Center Master-Detail Canvas
        center_wrap = QWidget()
        cl = QVBoxLayout(center_wrap)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)

        # Top KPI strip
        kpi = QFrame()
        kpi.setObjectName("Card")
        kl = QHBoxLayout(kpi)
        kl.setContentsMargins(12, 8, 12, 8)
        kl.setSpacing(14)

        self.proj_title = QLabel()
        self.proj_title.setObjectName("SectionTitle")
        kl.addWidget(self.proj_title)

        kl.addWidget(QLabel("生产套数:"))
        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(100, 50000)
        self.qty_spin.setSingleStep(100)
        self.qty_spin.setSuffix(" 套")
        self.qty_spin.editingFinished.connect(
            lambda: self.controller.update_production_qty(self.qty_spin.value())
        )
        kl.addWidget(self.qty_spin)

        comp_box = QVBoxLayout()
        comp_box.setSpacing(2)
        self.comp_lbl = QLabel()
        self.comp_lbl.setObjectName("Muted")
        self.comp_bar = QProgressBar()
        self.comp_bar.setFixedWidth(130)
        self.comp_bar.setTextVisible(False)
        comp_box.addWidget(self.comp_lbl)
        comp_box.addWidget(self.comp_bar)
        kl.addLayout(comp_box)

        kl.addStretch()
        self.quote_kpi = QLabel()
        self.quote_kpi.setObjectName("PriceHero")
        kl.addWidget(self.quote_kpi)
        self.quote_sub = QLabel()
        self.quote_sub.setObjectName("Muted")
        kl.addWidget(self.quote_sub)
        cl.addWidget(kpi)

        # Tabbed Workspace
        self.tabs = QTabWidget()

        # Tab 0: BOM Master-Detail
        bom_page = QWidget()
        bpl = QVBoxLayout(bom_page)
        bpl.setContentsMargins(8, 8, 8, 8)
        md_split = QSplitter(Qt.Orientation.Vertical)
        self.bom_table = BomTableWidget(controller)
        self.spec_inspector = SpecInspectorWidget(controller)
        md_split.addWidget(self.bom_table)
        md_split.addWidget(self.spec_inspector)
        md_split.setSizes([290, 230])
        bpl.addWidget(md_split)
        self.tabs.addTab(bom_page, "配件清单与规格")

        # Tab 1: 3-Tier Plan Comparison
        self.plan_view = PlanComparisonWidget(controller)
        self.tabs.addTab(self.plan_view, "三档方案对比")

        # Tab 2: Quote & History
        self.quote_view = QuoteHistoryWidget(controller)
        self.tabs.addTab(self.quote_view, "报价明细与历史")

        # Tab 3: Change Log
        self.log_view = ChangeLogWidget(controller)
        self.tabs.addTab(self.log_view, "配置变更记录")

        cl.addWidget(self.tabs, 1)
        self.main_splitter.addWidget(center_wrap)

        # 3. Right Dockable AI Copilot
        self.chat_panel = ChatPanelWidget(controller, show_constraints=False)
        self.chat_panel.setMinimumWidth(300)
        self.main_splitter.addWidget(self.chat_panel)

        self.main_splitter.setSizes([225, 760, 365])
        root.addWidget(self.main_splitter)

        self.controller.state_changed.connect(self.refresh)
        self.controller.selection_changed.connect(lambda _: self.spec_inspector.refresh())
        self.refresh()

    def refresh(self) -> None:
        proj = self.controller.active_project
        subj = self.controller.subject
        pct, missing, _ = compute_completeness(proj)
        cur_q = proj.quotes[0]

        self.proj_title.setText(proj.name)
        self.qty_spin.blockSignals(True)
        self.qty_spin.setValue(proj.production_qty)
        self.qty_spin.blockSignals(False)
        self.comp_lbl.setText(f"配置完整度 {pct}%" + (f" · 缺 {len(missing)} 项" if missing else " · 已完整"))
        self.comp_bar.setValue(pct)
        self.quote_kpi.setText(f"¥{cur_q.per_set_price:.2f}/套")
        self.quote_sub.setText(f"整批 ¥{cur_q.batch_total:,.0f}\n规则 {cur_q.rule_version} · 当前报价")

        self.quota_lbl.setText(
            f"{subj.nickname} ({subj.subject_id})\n"
            f"{subj.mode} · 额度 {subj.quota_used}/{subj.quota_total}\n"
            f"继续编辑当前项目不扣额度"
        )

        self._rebuild_tree()
        self.bom_table.refresh()
        self.spec_inspector.refresh()
        self.plan_view.refresh()
        self.quote_view.refresh()
        self.log_view.refresh()
        self.chat_panel.refresh()

    def _rebuild_tree(self) -> None:
        self.tree.clear()
        for idx, p in enumerate(self.controller.projects):
            p_item = QTreeWidgetItem([f"📁 {p.name} ({p.production_qty}套)"])
            p_item.setData(0, Qt.ItemDataRole.UserRole, ("project", idx))
            if idx == self.controller.active_project_idx:
                for c in p.components:
                    icon = "✅" if c.status == "已确认" else ("🟡" if c.status == "待补充" else "💡")
                    c_item = QTreeWidgetItem([f"{icon} {c.category} · {c.name} ({c.qty_per_set}{c.unit})"])
                    c_item.setData(0, Qt.ItemDataRole.UserRole, ("component", c.entry_id))
                    if c.status == "待补充":
                        c_item.setForeground(0, QColor("#a65e00"))
                    p_item.addChild(c_item)
                p_plan = QTreeWidgetItem(["⚖ 三档方案对比 (经济/标准/精品)"])
                p_plan.setData(0, Qt.ItemDataRole.UserRole, ("tab", 1))
                p_quote = QTreeWidgetItem([f"🧾 报价明细与历史 ({len(p.quotes)}版)"])
                p_quote.setData(0, Qt.ItemDataRole.UserRole, ("tab", 2))
                p_log = QTreeWidgetItem([f"🕘 配置变更记录 ({len(p.change_log)}条)"])
                p_log.setData(0, Qt.ItemDataRole.UserRole, ("tab", 3))
                p_item.addChild(p_plan)
                p_item.addChild(p_quote)
                p_item.addChild(p_log)
            self.tree.addTopLevelItem(p_item)
            if idx == self.controller.active_project_idx:
                p_item.setExpanded(True)

    def _on_tree_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind, val = data
        if kind == "project":
            self.controller.select_project(int(val))
        elif kind == "component":
            self.tabs.setCurrentIndex(0)
            self.controller.select_entry(str(val))
            self.bom_table.refresh()
        elif kind == "tab":
            self.tabs.setCurrentIndex(int(val))


# ---------------------------------------------------------------------------
# Variant 2: Split Narrative & Live Ledger (双核对照工作台)
# No left sidebar (project switcher in toolbar). Left 42%: AI Chat + Pinned Hard Constraints.
# Right 58%: Always-visible Quote & Completeness Banner + 4-tab Live Ledger.
# ---------------------------------------------------------------------------

class Variant2SplitLedger(QWidget):
    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left Core: AI Conversation + Pinned Hard Constraints
        self.chat_panel = ChatPanelWidget(controller, show_constraints=True)
        self.chat_panel.setMinimumWidth(380)
        self.splitter.addWidget(self.chat_panel)

        # Right Core: Live Ledger (Persistent Quote Header + Tabbed BOM / Plans / Quotes / Audit)
        right_wrap = QWidget()
        rl = QVBoxLayout(right_wrap)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)

        # Persistent Quote & Completeness Banner
        banner = QFrame()
        banner.setObjectName("AccentBanner")
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(14)

        left_meta = QVBoxLayout()
        left_meta.setSpacing(3)
        self.proj_lbl = QLabel()
        self.proj_lbl.setObjectName("SectionTitle")
        self.comp_lbl = QLabel()
        self.comp_lbl.setObjectName("Muted")
        self.comp_bar = QProgressBar()
        self.comp_bar.setFixedWidth(220)
        self.comp_bar.setTextVisible(False)
        left_meta.addWidget(self.proj_lbl)
        left_meta.addWidget(self.comp_lbl)
        left_meta.addWidget(self.comp_bar)
        bl.addLayout(left_meta)

        qty_box = QVBoxLayout()
        qty_box.setSpacing(2)
        qk = QLabel("生产套数")
        qk.setObjectName("Kicker")
        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(100, 50000)
        self.qty_spin.setSingleStep(100)
        self.qty_spin.setSuffix(" 套")
        self.qty_spin.editingFinished.connect(
            lambda: self.controller.update_production_qty(self.qty_spin.value())
        )
        qty_box.addWidget(qk)
        qty_box.addWidget(self.qty_spin)
        bl.addLayout(qty_box)

        bl.addStretch()

        quote_box = QVBoxLayout()
        quote_box.setAlignment(Qt.AlignmentFlag.AlignRight)
        quote_box.setSpacing(2)
        self.quote_tag = QLabel()
        self.quote_tag.setObjectName("Kicker")
        self.quote_tag.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.quote_price = QLabel()
        self.quote_price.setObjectName("PriceHero")
        self.quote_price.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.quote_batch = QLabel()
        self.quote_batch.setObjectName("Muted")
        self.quote_batch.setAlignment(Qt.AlignmentFlag.AlignRight)
        quote_box.addWidget(self.quote_tag)
        quote_box.addWidget(self.quote_price)
        quote_box.addWidget(self.quote_batch)
        bl.addLayout(quote_box)

        rl.addWidget(banner)

        # 4-Tab Live Ledger
        self.tabs = QTabWidget()

        bom_tab = QWidget()
        btl = QVBoxLayout(bom_tab)
        btl.setContentsMargins(8, 8, 8, 8)
        bom_split = QSplitter(Qt.Orientation.Vertical)
        self.bom_table = BomTableWidget(controller)
        self.spec_inspector = SpecInspectorWidget(controller)
        bom_split.addWidget(self.bom_table)
        bom_split.addWidget(self.spec_inspector)
        bom_split.setSizes([270, 220])
        btl.addWidget(bom_split)
        self.tabs.addTab(bom_tab, "配件清单 (BOM)")

        self.plan_view = PlanComparisonWidget(controller)
        self.tabs.addTab(self.plan_view, "三档方案对比")

        self.quote_view = QuoteHistoryWidget(controller)
        self.tabs.addTab(self.quote_view, "报价明细与历史")

        self.log_view = ChangeLogWidget(controller)
        self.tabs.addTab(self.log_view, "变更记录")

        rl.addWidget(self.tabs, 1)
        self.splitter.addWidget(right_wrap)
        self.splitter.setSizes([540, 810])
        root.addWidget(self.splitter)

        self.controller.state_changed.connect(self.refresh)
        self.controller.selection_changed.connect(lambda _: self.spec_inspector.refresh())
        self.refresh()

    def refresh(self) -> None:
        proj = self.controller.active_project
        pct, missing, assump = compute_completeness(proj)
        cur_q = proj.quotes[0]

        self.proj_lbl.setText(f"{proj.name} · v{proj.version}（{proj.player_range}）")
        miss_str = f"待补充 {len(missing)} 项" if missing else "关键规格已全部确认"
        self.comp_lbl.setText(f"配置完整度 {pct}% · {miss_str} · 建议/假设 {len(assump)} 项")
        self.comp_bar.setValue(pct)

        self.qty_spin.blockSignals(True)
        self.qty_spin.setValue(proj.production_qty)
        self.qty_spin.blockSignals(False)

        self.quote_tag.setText(f"当前有效报价 {cur_q.quote_id} · 规则 {cur_q.rule_version}")
        self.quote_price.setText(f"¥{cur_q.per_set_price:.2f} / 套")
        self.quote_batch.setText(f"{cur_q.production_qty} 套总计 ¥{cur_q.batch_total:,.2f}（保留 {len(proj.quotes) - 1} 份历史报价）")

        self.chat_panel.refresh()
        self.bom_table.refresh()
        self.spec_inspector.refresh()
        self.plan_view.refresh()
        self.quote_view.refresh()
        self.log_view.refresh()


# ---------------------------------------------------------------------------
# Variant 3: Task-Centric Tabbed Studio + Pinned Summary Rail (任务切换工作室)
# Non-linear full-canvas work modes + always-visible right summary & quote rail.
# ---------------------------------------------------------------------------

class Variant3TaskStudio(QWidget):
    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(8)

        # Mode switcher strip
        mode_bar = QFrame()
        mode_bar.setObjectName("Card")
        mbl = QHBoxLayout(mode_bar)
        mbl.setContentsMargins(10, 6, 10, 6)
        mbl.setSpacing(6)
        mk = QLabel("工作视图：")
        mk.setObjectName("Kicker")
        mbl.addWidget(mk)

        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        modes = [
            ("① 需求与 AI 对话", 0),
            ("② 配件清单与规格编辑", 1),
            ("③ 三档方案与报价核算", 2),
        ]
        for label, idx in modes:
            btn = QPushButton(label)
            btn.setObjectName("ModeBtn")
            btn.setCheckable(True)
            if idx == 1:
                btn.setChecked(True)
            self.mode_group.addButton(btn, idx)
            mbl.addWidget(btn)
        self.mode_group.idClicked.connect(self._switch_mode)
        mbl.addStretch()
        self.mode_hint = QLabel("自由切换视图，右侧总账始终实时同步")
        self.mode_hint.setObjectName("Muted")
        mbl.addWidget(self.mode_hint)
        outer.addWidget(mode_bar)

        # Main area + Pinned Right Summary Rail
        body = QHBoxLayout()
        body.setSpacing(10)

        self.stack = QStackedWidget()

        # Mode 0: Chat Focus
        mode0 = QWidget()
        m0l = QHBoxLayout(mode0)
        m0l.setContentsMargins(0, 0, 0, 0)
        self.chat_panel = ChatPanelWidget(controller, show_constraints=True)
        m0l.addWidget(self.chat_panel, 1)
        self.stack.addWidget(mode0)

        # Mode 1: Full-Canvas BOM + Spec Editor
        mode1 = QWidget()
        m1l = QVBoxLayout(mode1)
        m1l.setContentsMargins(0, 0, 0, 0)
        m1_split = QSplitter(Qt.Orientation.Vertical)
        self.bom_table = BomTableWidget(controller)
        self.spec_inspector = SpecInspectorWidget(controller)
        m1_split.addWidget(self.bom_table)
        m1_split.addWidget(self.spec_inspector)
        m1_split.setSizes([320, 240])
        m1l.addWidget(m1_split)
        self.stack.addWidget(mode1)

        # Mode 2: Plans + Quote & History
        mode2 = QTabWidget()
        self.plan_view = PlanComparisonWidget(controller)
        self.quote_view = QuoteHistoryWidget(controller)
        self.log_view = ChangeLogWidget(controller)
        mode2.addTab(self.plan_view, "三档方案对比")
        mode2.addTab(self.quote_view, "报价明细与历史")
        mode2.addTab(self.log_view, "配置变更记录")
        self.stack.addWidget(mode2)

        self.stack.setCurrentIndex(1)
        body.addWidget(self.stack, 1)

        # Pinned Right Summary Rail
        rail = QFrame()
        rail.setObjectName("Card")
        rail.setFixedWidth(295)
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(12, 12, 12, 12)
        rl.setSpacing(10)

        rk = QLabel("项目实时总账")
        rk.setObjectName("SectionTitle")
        rl.addWidget(rk)

        # Quote Card
        qcard = QFrame()
        qcard.setObjectName("AccentBanner")
        qcl = QVBoxLayout(qcard)
        qcl.setContentsMargins(10, 10, 10, 10)
        qcl.setSpacing(4)
        self.rail_q_tag = QLabel()
        self.rail_q_tag.setObjectName("Kicker")
        self.rail_q_price = QLabel()
        self.rail_q_price.setObjectName("PriceHero")
        self.rail_q_batch = QLabel()
        self.rail_q_batch.setObjectName("Muted")
        self.rail_q_batch.setWordWrap(True)
        qcl.addWidget(self.rail_q_tag)
        qcl.addWidget(self.rail_q_price)
        qcl.addWidget(self.rail_q_batch)
        rl.addWidget(qcard)

        # Completeness
        self.rail_comp_lbl = QLabel()
        self.rail_comp_bar = QProgressBar()
        self.rail_comp_bar.setTextVisible(False)
        self.rail_missing_lbl = QLabel()
        self.rail_missing_lbl.setWordWrap(True)
        self.rail_missing_lbl.setObjectName("Muted")
        rl.addWidget(self.rail_comp_lbl)
        rl.addWidget(self.rail_comp_bar)
        rl.addWidget(self.rail_missing_lbl)

        # Hard Constraints
        hc_box = QFrame()
        hc_box.setObjectName("SoftCard")
        hcl = QVBoxLayout(hc_box)
        hcl.setContentsMargins(8, 8, 8, 8)
        hcl.setSpacing(4)
        hck = QLabel("已锁定硬性约束")
        hck.setObjectName("Kicker")
        self.rail_hc_lbl = QLabel()
        self.rail_hc_lbl.setWordWrap(True)
        hcl.addWidget(hck)
        hcl.addWidget(self.rail_hc_lbl)
        rl.addWidget(hc_box)

        # Quote History Quick Glance
        qh_box = QFrame()
        qh_box.setObjectName("SoftCard")
        qhl = QVBoxLayout(qh_box)
        qhl.setContentsMargins(8, 8, 8, 8)
        qhl.setSpacing(4)
        qhk = QLabel("报价版本记录")
        qhk.setObjectName("Kicker")
        self.rail_hist_lbl = QLabel()
        self.rail_hist_lbl.setWordWrap(True)
        self.rail_hist_lbl.setObjectName("Muted")
        qhl.addWidget(qhk)
        qhl.addWidget(self.rail_hist_lbl)
        rl.addWidget(qh_box)

        rl.addStretch()
        jump_chat = QPushButton("打开 AI 对话补全规格")
        jump_chat.setObjectName("PrimaryBtn")
        jump_chat.clicked.connect(lambda: self._select_mode_btn(0))
        jump_plan = QPushButton("比较经济 / 标准 / 精品方案")
        jump_plan.clicked.connect(lambda: self._select_mode_btn(2))
        rl.addWidget(jump_chat)
        rl.addWidget(jump_plan)

        body.addWidget(rail)
        outer.addLayout(body, 1)

        self.controller.state_changed.connect(self.refresh)
        self.controller.selection_changed.connect(lambda _: self.spec_inspector.refresh())
        self.refresh()

    def _select_mode_btn(self, idx: int) -> None:
        btn = self.mode_group.button(idx)
        if btn:
            btn.setChecked(True)
        self._switch_mode(idx)

    def _switch_mode(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)

    def refresh(self) -> None:
        proj = self.controller.active_project
        pct, missing, _ = compute_completeness(proj)
        cur_q = proj.quotes[0]

        self.rail_q_tag.setText(f"当前有效报价 · 规则 {cur_q.rule_version} · v{cur_q.config_version}")
        self.rail_q_price.setText(f"¥{cur_q.per_set_price:.2f} / 套")
        self.rail_q_batch.setText(f"{cur_q.production_qty} 套整批 ¥{cur_q.batch_total:,.2f}\n{cur_q.tier_discount_label}")

        self.rail_comp_lbl.setText(f"<b>配置完整度 {pct}%</b>")
        self.rail_comp_bar.setValue(pct)
        self.rail_missing_lbl.setText(
            "待补充：" + "、".join(missing) if missing else "全部关键规格已确认"
        )
        self.rail_hc_lbl.setText("\n".join(f"🔒 {c}" for c in proj.hard_constraints))
        hist_lines = [
            f"{'● 当前' if q.is_current else '○ 历史'} {q.quote_id} ({q.rule_version})：¥{q.batch_total:,.0f}"
            for q in proj.quotes[:3]
        ]
        self.rail_hist_lbl.setText("\n".join(hist_lines))

        self.chat_panel.refresh()
        self.bom_table.refresh()
        self.spec_inspector.refresh()
        self.plan_view.refresh()
        self.quote_view.refresh()
        self.log_view.refresh()
