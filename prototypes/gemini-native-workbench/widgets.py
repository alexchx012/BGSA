"""Shared controller and reusable native Qt Widgets for BGSA workbench prototype."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import re

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from model import (
    CATEGORY_SPEC_SCHEMA,
    COMPONENT_CATEGORIES,
    RULE_VERSION_CURRENT,
    ChatMessage,
    ComponentEntry,
    ConfigChangeRecord,
    ConfigProject,
    PlanOption,
    QuoteRecord,
    build_three_tier_plans,
    calculate_quote,
    compute_completeness,
    create_initial_state,
    preview_plan,
)


SCENARIO_STATES: list[tuple[str, str]] = [
    ("normal", "正常已连接"),
    ("waiting", "等待模型 (2/5 轮)"),
    ("timeout", "请求超时 (保留草稿)"),
    ("conflict", "版本冲突 (拒绝静默覆盖)"),
    ("quota_exhausted", "试用额度已用尽 (1/1)"),
]


# ---------------------------------------------------------------------------
# Shared Interactive Controller
# ---------------------------------------------------------------------------

class WorkbenchController(QObject):
    state_changed = Signal()
    selection_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.subject, self.projects = create_initial_state()
        self.active_project_idx: int = 0
        self.selected_entry_id: str = self.projects[0].components[0].entry_id
        self.scenario_key: str = "normal"
        self.pending_draft: str = ""
        self._undo_stack: list[tuple[int, ConfigProject]] = []
        self._plan_preview_cache_key: tuple[int, int] | None = None
        self._plan_preview_cache: list[
            tuple[PlanOption, list[tuple[str, str, str]], QuoteRecord]
        ] = []

    @property
    def active_project(self) -> ConfigProject:
        return self.projects[self.active_project_idx]

    @property
    def selected_entry(self) -> ComponentEntry | None:
        for c in self.active_project.components:
            if c.entry_id == self.selected_entry_id:
                return c
        return self.active_project.components[0] if self.active_project.components else None

    def plan_previews(
        self,
    ) -> list[tuple[PlanOption, list[tuple[str, str, str]], QuoteRecord]]:
        project = self.active_project
        cache_key = (id(project), project.version)
        if cache_key != self._plan_preview_cache_key:
            self._plan_preview_cache = [
                (plan, *preview_plan(project, plan))
                for plan in build_three_tier_plans(project)
            ]
            self._plan_preview_cache_key = cache_key
        return self._plan_preview_cache

    @property
    def can_undo(self) -> bool:
        return any(idx == self.active_project_idx for idx, _ in self._undo_stack)

    def _push_undo(self) -> None:
        self._undo_stack.append((self.active_project_idx, deepcopy(self.active_project)))
        if len(self._undo_stack) > 20:
            self._undo_stack.pop(0)

    def _recalculate_current_quote(self, note: str) -> QuoteRecord:
        proj = self.active_project
        for q in proj.quotes:
            q.is_current = False
        new_q = calculate_quote(
            proj,
            rule_version=RULE_VERSION_CURRENT,
            quote_id=f"Q-{proj.version:02d}-{RULE_VERSION_CURRENT}",
            note=note,
        )
        proj.quotes.insert(0, new_q)
        proj.updated_at = datetime.now().strftime("今天 %H:%M")
        pct, missing, _ = compute_completeness(proj)
        proj.status_label = f"配置中 · 待补全 {len(missing)} 项" if missing else f"已报价 · 完整度 {pct}%"
        return new_q

    def select_project(self, idx: int) -> None:
        if 0 <= idx < len(self.projects):
            self.active_project_idx = idx
            comps = self.active_project.components
            self.selected_entry_id = comps[0].entry_id if comps else ""
            self.state_changed.emit()
            self.selection_changed.emit(self.selected_entry_id)

    def select_entry(self, entry_id: str) -> None:
        if entry_id != self.selected_entry_id:
            self.selected_entry_id = entry_id
            self.selection_changed.emit(entry_id)

    def set_scenario(self, key: str) -> None:
        self.scenario_key = key
        if key == "timeout" and not self.pending_draft:
            self.pending_draft = "把主游戏板改成四折，包装盒用 1200g 灰板裱铜版纸"
        self.state_changed.emit()

    def update_production_qty(self, new_qty: int) -> None:
        proj = self.active_project
        if new_qty == proj.production_qty or new_qty <= 0:
            return
        self._push_undo()
        old_qty = proj.production_qty
        proj.production_qty = new_qty
        proj.version += 1
        proj.change_log.insert(
            0,
            ConfigChangeRecord(
                proj.version,
                datetime.now().strftime("今天 %H:%M"),
                "手动编辑",
                "配置项目",
                "生产套数",
                f"{old_qty} 套",
                f"{new_qty} 套",
            ),
        )
        self._recalculate_current_quote(f"生产套数调整为 {new_qty} 套")
        self.state_changed.emit()

    def update_component_entry(
        self,
        entry_id: str,
        qty_per_set: int,
        new_specs: dict[str, str],
        source: str = "手动编辑",
    ) -> bool:
        proj = self.active_project
        comp = next((c for c in proj.components if c.entry_id == entry_id), None)
        if not comp:
            return False

        changes: list[tuple[str, str, str]] = []
        if qty_per_set != comp.qty_per_set:
            changes.append(("单套数量", f"{comp.qty_per_set}{comp.unit}", f"{qty_per_set}{comp.unit}"))
        schema_labels = {k: lbl for k, lbl, _, _ in CATEGORY_SPEC_SCHEMA.get(comp.category, [])}
        for k, v in new_specs.items():
            old_v = comp.specs.get(k, "")
            if old_v != v:
                changes.append((schema_labels.get(k, k), old_v or "未设置", v))

        if not changes:
            return False

        self._push_undo()
        comp.qty_per_set = qty_per_set
        comp.specs.update(new_specs)
        comp.status = "待补充" if comp.missing_fields() else "已确认"
        if comp.status == "已确认":
            comp.assumption_note = ""
        proj.version += 1
        now = datetime.now().strftime("今天 %H:%M")
        for field_lbl, before, after in changes:
            proj.change_log.insert(
                0,
                ConfigChangeRecord(proj.version, now, source, comp.name, field_lbl, before, after),
            )
        self._recalculate_current_quote(f"{source}更新 {comp.name} ({len(changes)} 字段)")
        self.state_changed.emit()
        return True

    def add_component_entry(self, category: str, name: str, qty_per_set: int) -> ComponentEntry:
        self._push_undo()
        proj = self.active_project
        unit_map = {"卡牌": "张", "骰子": "颗", "木质配件": "个", "游戏板": "张", "包装盒": "个", "规则书": "本"}
        schema = CATEGORY_SPEC_SCHEMA.get(category, [])
        specs = {k: (opts[0] if opts else "标准") for k, _, opts, _ in schema}
        entry_id = f"custom-{len(proj.components) + 1}-{proj.version + 1}"
        entry = ComponentEntry(
            entry_id=entry_id,
            category=category,
            name=name.strip() or f"新增{category}",
            qty_per_set=max(1, qty_per_set),
            unit=unit_map.get(category, "个"),
            specs=specs,
            status="待补充" if any(v == "待补充" for v in specs.values()) else "已确认",
        )
        proj.components.append(entry)
        proj.version += 1
        proj.change_log.insert(
            0,
            ConfigChangeRecord(
                proj.version,
                datetime.now().strftime("今天 %H:%M"),
                "手动编辑",
                entry.name,
                "新增配件条目",
                "无",
                f"{entry.category} · {entry.qty_per_set}{entry.unit}",
            ),
        )
        self._recalculate_current_quote(f"新增配件条目：{entry.name}")
        self.selected_entry_id = entry_id
        self.state_changed.emit()
        self.selection_changed.emit(entry_id)
        return entry

    def apply_plan(self, plan: PlanOption) -> bool:
        proj = self.active_project
        diffs, _ = preview_plan(proj, plan)
        if not diffs:
            return False
        self._push_undo()
        by_id = {c.entry_id: c for c in proj.components}
        proj.version += 1
        now = datetime.now().strftime("今天 %H:%M")
        for entry_id, field_key, label, new_val in plan.changes:
            comp = by_id.get(entry_id)
            if not comp:
                continue
            old_val = comp.specs.get(field_key, "")
            if old_val != new_val:
                comp.specs[field_key] = new_val
                if not comp.missing_fields():
                    comp.status = "已确认"
                    comp.assumption_note = ""
                proj.change_log.insert(
                    0,
                    ConfigChangeRecord(proj.version, now, "应用方案", comp.name, label, old_val or "未设置", new_val),
                )
        new_q = self._recalculate_current_quote(f"已应用{plan.name}（保留全部硬性约束）")
        proj.chat_history.append(
            ChatMessage(
                role="ai",
                timestamp=datetime.now().strftime("%H:%M"),
                text=f"已确认并应用「{plan.name}」，共更新 {len(diffs)} 项规格，所有硬性约束保持不变。"
                f"\n当前有效报价已更新为 ¥{new_q.per_set_price:.2f}/套（整批 ¥{new_q.batch_total:,.2f}，规则 {new_q.rule_version}）。"
                "如需回退，可点击顶部「撤销」按钮一键恢复原配置。",
                tool_summary=f"工具执行 2/5 轮：apply_plan_option({plan.key}) → calculate_quote({new_q.rule_version})",
                change_badge=f"配置 v{proj.version - 1} → v{proj.version} · 可撤销",
                rounds_used=2,
            )
        )
        self.state_changed.emit()
        return True

    def undo_last_change(self) -> bool:
        for i in range(len(self._undo_stack) - 1, -1, -1):
            idx, snap = self._undo_stack[i]
            if idx == self.active_project_idx:
                self._undo_stack.pop(i)
                self.projects[idx] = snap
                self.state_changed.emit()
                return True
        return False

    def submit_chat_message(self, text: str) -> None:
        msg = text.strip()
        if not msg:
            return
        proj = self.active_project
        now_hm = datetime.now().strftime("%H:%M")

        if self.scenario_key == "timeout":
            self.pending_draft = msg
            self.state_changed.emit()
            return

        proj.chat_history.append(ChatMessage("user", now_hm, msg))

        # Simulated deterministic incremental natural-language field parser
        matched_edits: list[str] = []
        self._push_undo()
        changed = False

        # 1. Production quantity
        m_qty = re.search(r"(\d{3,5})\s*套", msg)
        if m_qty:
            new_qty = int(m_qty.group(1))
            if new_qty != proj.production_qty:
                old_qty = proj.production_qty
                proj.production_qty = new_qty
                proj.version += 1
                proj.change_log.insert(
                    0, ConfigChangeRecord(proj.version, f"今天 {now_hm}", "AI 工具", "配置项目", "生产套数", f"{old_qty} 套", f"{new_qty} 套")
                )
                matched_edits.append(f"生产套数：{old_qty} → {new_qty} 套")
                changed = True

        # 2. Card count
        m_cards = re.search(r"(\d{2,4})\s*张", msg)
        if m_cards:
            new_cards = int(m_cards.group(1))
            card = next((c for c in proj.components if c.category == "卡牌"), None)
            if card and card.qty_per_set != new_cards:
                old_c = card.qty_per_set
                card.qty_per_set = new_cards
                proj.version += 1
                proj.change_log.insert(
                    0, ConfigChangeRecord(proj.version, f"今天 {now_hm}", "AI 工具", card.name, "单套数量", f"{old_c}张", f"{new_cards}张")
                )
                matched_edits.append(f"{card.name}数量：{old_c} → {new_cards} 张")
                changed = True

        # 3. Board folding
        for fold in ("四折", "对折", "六折"):
            if fold in msg:
                board = next((c for c in proj.components if c.category == "游戏板"), None)
                if board and board.specs.get("folding") != fold:
                    old_f = board.specs.get("folding", "待补充")
                    board.specs["folding"] = fold
                    if not board.missing_fields():
                        board.status = "已确认"
                        board.assumption_note = ""
                    proj.version += 1
                    proj.change_log.insert(
                        0, ConfigChangeRecord(proj.version, f"今天 {now_hm}", "AI 工具", board.name, "折叠方式", old_f, fold)
                    )
                    matched_edits.append(f"{board.name}折叠方式：{old_f} → {fold}")
                    changed = True
                break

        # 4. Box material
        for mat in ("1200g 灰板裱铜版纸", "1500g 灰板裱特种纸", "1200g", "1500g"):
            if mat in msg:
                full_mat = "1500g 灰板裱特种纸" if "1500" in mat else "1200g 灰板裱铜版纸"
                box = next((c for c in proj.components if c.category == "包装盒"), None)
                if box and box.specs.get("material") != full_mat:
                    old_m = box.specs.get("material", "待补充")
                    box.specs["material"] = full_mat
                    if not box.missing_fields():
                        box.status = "已确认"
                        box.assumption_note = ""
                    proj.version += 1
                    proj.change_log.insert(
                        0, ConfigChangeRecord(proj.version, f"今天 {now_hm}", "AI 工具", box.name, "材质", old_m, full_mat)
                    )
                    matched_edits.append(f"{box.name}材质：{old_m} → {full_mat}")
                    changed = True
                break

        if changed:
            new_q = self._recalculate_current_quote("自然语言增量修改后重算")
            reply = (
                "已仅针对命中字段完成增量更新（未改动其他配件条目）：\n"
                + "\n".join(f"• {e}" for e in matched_edits)
                + f"\n\n业务计价模块已按规则 {new_q.rule_version} 重新计算：¥{new_q.per_set_price:.2f}/套（整批 ¥{new_q.batch_total:,.2f}）。"
            )
            proj.chat_history.append(
                ChatMessage(
                    role="ai",
                    timestamp=now_hm,
                    text=reply,
                    tool_summary=f"工具执行 2/5 轮：patch_component_specs({len(matched_edits)}项) → calculate_quote({new_q.rule_version})",
                    change_badge=f"配置 v{proj.version} · 已应用",
                    rounds_used=2,
                )
            )
        else:
            # Undo snapshot was unused
            self._undo_stack.pop()
            proj.chat_history.append(
                ChatMessage(
                    role="ai",
                    timestamp=now_hm,
                    text="已收到您的补充说明。本地模拟原型支持直接测试如：\n"
                    "• 「把主游戏板改为四折，包装盒材质用 1200g 灰板裱铜版纸」\n"
                    "• 「把主牌组改为 120 张，生产套数改为 2000 套」\n"
                    "您也可以直接在 BOM 表单或三档方案对比中操作。",
                    tool_summary="工具执行 1/5 轮：inspect_project_state()",
                    rounds_used=1,
                )
            )
        self.pending_draft = ""
        self.state_changed.emit()

    def update_access_subject(self, nickname: str, mode: str, key_status: str) -> None:
        self.subject.nickname = nickname.strip() or self.subject.nickname
        self.subject.mode = mode
        self.subject.key_status = key_status
        if mode == "客户访问密钥" and key_status == "有效":
            self.subject.quota_total = 5
        else:
            self.subject.quota_total = 1
        self.state_changed.emit()


# ---------------------------------------------------------------------------
# Reusable Native Widgets
# ---------------------------------------------------------------------------

class ScenarioAlertBar(QFrame):
    """Non-blocking banner for waiting / timeout / conflict / quota states."""

    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(10)

        self.msg_lbl = QLabel()
        self.msg_lbl.setWordWrap(True)
        lay.addWidget(self.msg_lbl, 1)

        self.secondary_btn = QPushButton()
        self.secondary_btn.clicked.connect(self._on_secondary)
        lay.addWidget(self.secondary_btn)

        self.action_btn = QPushButton()
        self.action_btn.setObjectName("PrimaryBtn")
        self.action_btn.clicked.connect(self._on_primary)
        lay.addWidget(self.action_btn)
        self.refresh()

    def refresh(self) -> None:
        sc = self.controller.scenario_key
        if sc == "normal":
            self.setVisible(False)
            return
        self.setVisible(True)
        if sc == "waiting":
            self.setObjectName("AccentBanner")
            self.msg_lbl.setText(
                "⏳ <b>正在等待服务端工具循环（第 2/5 轮）</b>：正在校验规格并调用报价规则引擎 R3。"
                "不展示模型内部思考，您仍可浏览当前 BOM 与历史报价。"
            )
            self.secondary_btn.setVisible(False)
            self.action_btn.setText("模拟完成返回")
        elif sc == "timeout":
            self.setObjectName("WarnBanner")
            self.msg_lbl.setText(
                "⚠️ <b>请求超时（幂等键 IDEM-7731）</b>：未提交草稿已保留在输入框，系统<b>不会自动重放写入</b>。"
                "请先检查服务端是否已落地，或显式重试。"
            )
            self.secondary_btn.setVisible(True)
            self.secondary_btn.setText("查询幂等执行结果")
            self.action_btn.setText("显式重试草稿")
        elif sc == "conflict":
            self.setObjectName("ErrorBanner")
            self.msg_lbl.setText(
                f"⛔ <b>版本冲突（本地 v{self.controller.active_project.version} ≠ 服务端 v{self.controller.active_project.version + 1}）</b>："
                "检测到对话与手动编辑并发修改，已拒绝静默覆盖。"
            )
            self.secondary_btn.setVisible(True)
            self.secondary_btn.setText("查看差异")
            self.action_btn.setText("刷新服务端最新版")
        elif sc == "quota_exhausted":
            self.setObjectName("WarnBanner")
            self.msg_lbl.setText(
                "🔑 <b>一次性试用额度已用尽（1/1）</b>：当前已有配置项目仍可正常对话、编辑与重新报价；"
                "如需新建项目，请绑定有效客户访问密钥。"
            )
            self.secondary_btn.setVisible(False)
            self.action_btn.setText("绑定客户访问密钥…")
        self.style().unpolish(self)
        self.style().polish(self)

    def _on_secondary(self) -> None:
        sc = self.controller.scenario_key
        if sc == "timeout":
            QMessageBox.information(
                self,
                "幂等状态查询",
                "服务端查询结果：幂等键 IDEM-7731 尚未写入配置（状态：NOT_COMMITTED）。\n"
                "您可以安全点击「显式重试草稿」继续提交，不会产生重复条目。",
            )
        elif sc == "conflict":
            QMessageBox.information(
                self,
                "并发冲突差异",
                "服务端最新版本已由 AI 工具将「主牌组材质」更新为 330g 蓝芯纸。\n"
                "本地未提交的手动更改已保留，刷新后可重新确认应用。",
            )

    def _on_primary(self) -> None:
        sc = self.controller.scenario_key
        if sc == "quota_exhausted":
            AccessAccountDialog(self.controller, self).exec()
            return
        draft = self.controller.pending_draft
        self.controller.set_scenario("normal")
        if sc == "timeout" and draft:
            self.controller.submit_chat_message(draft)


class AccessAccountDialog(QDialog):
    """Nickname / Access Subject & Key status dialog."""

    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("访问主体与授权状态（本地模拟）")
        self.resize(440, 260)

        lay = QVBoxLayout(self)
        subj = controller.subject
        info = QLabel(
            f"<b>访问主体 ID：</b>{subj.subject_id}（配置项目与额度归属于访问主体，昵称仅用于展示）<br>"
            f"<b>固定服务地址：</b>{subj.server_url}"
        )
        info.setWordWrap(True)
        lay.addWidget(info)

        form = QFormLayout()
        self.nick_edit = QLineEdit(subj.nickname)
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["一次性试用模式", "客户访问密钥"])
        self.mode_combo.setCurrentText(subj.mode)
        self.status_combo = QComboBox()
        self.status_combo.addItems(["试用中", "有效", "已暂停", "已撤销", "主体已封禁"])
        self.status_combo.setCurrentText(subj.key_status)
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText("输入点对点客户访问密钥（仅原型模拟，不联网）")

        form.addRow("展示昵称：", self.nick_edit)
        form.addRow("授权模式：", self.mode_combo)
        form.addRow("密钥/主体状态：", self.status_combo)
        form.addRow("访问密钥：", self.key_edit)
        lay.addLayout(form)

        note = QLabel("说明：密钥暂停或撤销仅限制新建项目，不锁死已有项目；仅「主体已封禁」会停止全部访问。")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        lay.addWidget(note)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _save(self) -> None:
        self.controller.update_access_subject(
            self.nick_edit.text(),
            self.mode_combo.currentText(),
            self.status_combo.currentText(),
        )
        if self.mode_combo.currentText() == "客户访问密钥" and self.status_combo.currentText() == "有效":
            self.controller.set_scenario("normal")
        self.accept()


class AddComponentDialog(QDialog):
    """Dialog to add another component entry (supports multiple entries per category)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("添加配件条目")
        self.resize(360, 170)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.cat_combo = QComboBox()
        self.cat_combo.addItems(COMPONENT_CATEGORIES)
        self.name_edit = QLineEdit("扩展牌组")
        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 5000)
        self.qty_spin.setValue(24)
        form.addRow("配件类型：", self.cat_combo)
        form.addRow("条目名称：", self.name_edit)
        form.addRow("单套数量：", self.qty_spin)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class BomTableWidget(QFrame):
    """Structured BOM table supporting multiple entries per category and status tags."""

    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        t = QLabel("配件清单（BOM）")
        t.setObjectName("SectionTitle")
        self.count_lbl = QLabel()
        self.count_lbl.setObjectName("Muted")
        add_btn = QPushButton("＋ 添加配件条目")
        add_btn.clicked.connect(self._on_add)
        head.addWidget(t)
        head.addWidget(self.count_lbl)
        head.addStretch()
        head.addWidget(add_btn)
        lay.addLayout(head)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["配件类型", "条目名称", "单套 / 总数", "规格摘要", "状态 / 约束"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_select)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        proj = self.controller.active_project
        self.count_lbl.setText(f"（{len(proj.components)} 项 · 覆盖 6 类配件）")
        self.table.blockSignals(True)
        self.table.setRowCount(len(proj.components))
        sel_row = 0
        for r, c in enumerate(proj.components):
            if c.entry_id == self.controller.selected_entry_id:
                sel_row = r
            total = c.qty_per_set * proj.production_qty
            lock_tag = " · 🔒硬约束" if c.hard_constraint_fields else ""
            status_txt = f"{c.status}{lock_tag} "
            items = [
                QTableWidgetItem(c.category),
                QTableWidgetItem(c.name),
                QTableWidgetItem(f"{c.qty_per_set}{c.unit} / {total:,}"),
                QTableWidgetItem(c.spec_summary()),
                QTableWidgetItem(status_txt),
            ]
            items[0].setData(Qt.ItemDataRole.UserRole, c.entry_id)
            if c.status == "待补充":
                items[4].setForeground(QColor("#a65e00"))
                items[3].setForeground(QColor("#8c5303"))
            elif c.status == "已确认":
                items[4].setForeground(QColor("#0f7055"))
            else:
                items[4].setForeground(QColor("#1d58b8"))
            for col, it in enumerate(items):
                self.table.setItem(r, col, it)
        if proj.components:
            self.table.selectRow(sel_row)
        self.table.blockSignals(False)

    def _on_select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        item = self.table.item(rows[0].row(), 0)
        if item:
            entry_id = item.data(Qt.ItemDataRole.UserRole)
            if entry_id:
                self.controller.select_entry(str(entry_id))

    def _on_add(self) -> None:
        dlg = AddComponentDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.controller.add_component_entry(
                dlg.cat_combo.currentText(),
                dlg.name_edit.text(),
                dlg.qty_spin.value(),
            )


class SpecInspectorWidget(QFrame):
    """Fixed validated spec-field editor for the currently selected BOM entry."""

    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("Card")
        self._field_combos: dict[str, QComboBox] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        self.title_lbl = QLabel("配件规格编辑")
        self.title_lbl.setObjectName("SectionTitle")
        self.badge_lbl = QLabel()
        self.save_btn = QPushButton("保存规格并重算报价")
        self.save_btn.setObjectName("PrimaryBtn")
        self.save_btn.clicked.connect(self._on_save)
        head.addWidget(self.title_lbl)
        head.addWidget(self.badge_lbl)
        head.addStretch()
        head.addWidget(self.save_btn)
        lay.addLayout(head)

        self.form_host = QWidget()
        self.form = QFormLayout(self.form_host)
        self.form.setContentsMargins(2, 2, 2, 2)
        self.form.setSpacing(6)
        lay.addWidget(self.form_host)

        self.note_lbl = QLabel()
        self.note_lbl.setObjectName("Muted")
        self.note_lbl.setWordWrap(True)
        lay.addWidget(self.note_lbl)
        lay.addStretch()

    def refresh(self) -> None:
        comp = self.controller.selected_entry
        while self.form.rowCount():
            self.form.removeRow(0)
        self._field_combos.clear()
        if not comp:
            return

        self.title_lbl.setText(f"规格校验表单：{comp.category} · {comp.name}")
        self.badge_lbl.setText(comp.status)
        self.badge_lbl.setObjectName(
            "BadgeOk" if comp.status == "已确认" else ("BadgeWarn" if comp.status == "待补充" else "BadgeBlue")
        )
        self.badge_lbl.style().unpolish(self.badge_lbl)
        self.badge_lbl.style().polish(self.badge_lbl)

        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 5000)
        self.qty_spin.setValue(comp.qty_per_set)
        self.qty_spin.setSuffix(f" {comp.unit} / 套")
        qty_lbl = "单套数量（🔒硬约束）：" if "qty_per_set" in comp.hard_constraint_fields else "单套数量："
        self.form.addRow(qty_lbl, self.qty_spin)

        for key, label, opts, req in CATEGORY_SPEC_SCHEMA.get(comp.category, []):
            cb = QComboBox()
            cb.addItems(opts or ["标准"])
            cur = comp.specs.get(key, "")
            if cur and cb.findText(cur) < 0:
                cb.addItem(cur)
            if cur:
                cb.setCurrentText(cur)
            self._field_combos[key] = cb
            req_mark = " *" if req else ""
            self.form.addRow(f"{label}{req_mark}：", cb)

        if comp.assumption_note:
            self.note_lbl.setText(f"提示：{comp.assumption_note}（手动保存后立即生成新配置版本与报价）")
        else:
            self.note_lbl.setText("固定校验字段，字段级增量保存并记录变更前后值，不覆盖其他配件。")

    def _on_save(self) -> None:
        comp = self.controller.selected_entry
        if not comp:
            return
        new_specs = {k: cb.currentText() for k, cb in self._field_combos.items()}
        self.controller.update_component_entry(comp.entry_id, self.qty_spin.value(), new_specs, "手动编辑")


class ChatPanelWidget(QFrame):
    """AI Configuration Chat panel with tool summary badges and optional hard-constraint strip."""

    def __init__(
        self,
        controller: WorkbenchController,
        *,
        show_constraints: bool = False,
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.show_constraints = show_constraints
        self.compact = compact
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        t = QLabel("AI 配置对话")
        t.setObjectName("SectionTitle")
        self.sub_lbl = QLabel("工具调用 ≤5 轮 · 不展示内部思考")
        self.sub_lbl.setObjectName("Muted")
        head.addWidget(t)
        head.addStretch()
        head.addWidget(self.sub_lbl)
        lay.addLayout(head)

        if show_constraints:
            self.hc_bar = QFrame()
            self.hc_bar.setObjectName("SoftCard")
            hl = QVBoxLayout(self.hc_bar)
            hl.setContentsMargins(8, 6, 8, 6)
            hl.setSpacing(2)
            hk = QLabel("🔒 已锁定硬性约束（方案推荐不得放宽）")
            hk.setObjectName("Kicker")
            self.hc_lbl = QLabel()
            self.hc_lbl.setWordWrap(True)
            self.hc_lbl.setObjectName("Muted")
            hl.addWidget(hk)
            hl.addWidget(self.hc_lbl)
            lay.addWidget(self.hc_bar)

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setStyleSheet("QTextBrowser { border: 1px solid #e3e9f1; border-radius: 6px; background: #fafbfd; padding: 6px; }")
        lay.addWidget(self.browser, 1)

        # Quick prompt chips for easy demo
        chips = QHBoxLayout()
        chips.setSpacing(6)
        q1 = QPushButton("⚡ 补全四折与盒材")
        q1.clicked.connect(lambda: self._quick_send("把主游戏板改为四折，包装盒材质用 1200g 灰板裱铜版纸"))
        q2 = QPushButton("⚡ 改为 2000 套 / 120 张卡")
        q2.clicked.connect(lambda: self._quick_send("把生产套数改为 2000 套，主牌组改为 120 张"))
        chips.addWidget(q1)
        chips.addWidget(q2)
        chips.addStretch()
        lay.addLayout(chips)

        compose = QHBoxLayout()
        compose.setSpacing(6)
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("输入自然语言需求或修改，例如：主游戏板改为四折、生产套数 2000 套…")
        self.input_edit.returnPressed.connect(self._on_send)
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("PrimaryBtn")
        self.send_btn.clicked.connect(self._on_send)
        compose.addWidget(self.input_edit, 1)
        compose.addWidget(self.send_btn)
        lay.addLayout(compose)

    def _quick_send(self, text: str) -> None:
        self.input_edit.setText(text)
        self._on_send()

    def _on_send(self) -> None:
        txt = self.input_edit.text().strip()
        if not txt:
            return
        self.controller.submit_chat_message(txt)
        if self.controller.scenario_key != "timeout":
            self.input_edit.clear()

    def refresh(self) -> None:
        proj = self.controller.active_project
        if self.show_constraints:
            self.hc_lbl.setText(" · ".join(proj.hard_constraints))

        blocks: list[str] = []
        for m in proj.chat_history:
            body_html = m.text.replace("\n", "<br>")
            if m.role == "user":
                blocks.append(
                    f"<div style='margin:6px 0 6px 28px; padding:8px 10px; background:#e9f1ff; "
                    f"border:1px solid #c6dafc; border-radius:6px;'>"
                    f"<div style='font-size:8pt; color:#4f6482; margin-bottom:3px;'><b>客户</b> · {m.timestamp}</div>"
                    f"<div style='color:#162436;'>{body_html}</div></div>"
                )
            else:
                meta = ""
                if m.tool_summary:
                    meta += (
                        f"<div style='margin-top:6px; padding:4px 7px; background:#eef3f9; "
                        f"border-radius:4px; font-size:8pt; color:#3c5575;'>🔧 {m.tool_summary}</div>"
                    )
                if m.change_badge:
                    meta += (
                        f"<div style='margin-top:4px; font-size:8pt; color:#0f7055; font-weight:600;'>"
                        f"✓ {m.change_badge}</div>"
                    )
                blocks.append(
                    f"<div style='margin:6px 20px 6px 0; padding:8px 10px; background:#ffffff; "
                    f"border:1px solid #dce4ee; border-radius:6px;'>"
                    f"<div style='font-size:8pt; color:#5a6e86; margin-bottom:3px;'><b>AI 配置助手</b> · {m.timestamp}</div>"
                    f"<div style='color:#182433;'>{body_html}</div>{meta}</div>"
                )
        self.browser.setHtml("".join(blocks))
        sb = self.browser.verticalScrollBar()
        sb.setValue(sb.maximum())

        if self.controller.pending_draft and not self.input_edit.text():
            self.input_edit.setText(self.controller.pending_draft)
        self.send_btn.setEnabled(self.controller.scenario_key != "waiting")


class PlanConfirmDialog(QDialog):
    """Preview field-level diffs and quote delta before applying a plan."""

    def __init__(
        self,
        plan: PlanOption,
        diffs: list[tuple[str, str, str]],
        current_q: QuoteRecord,
        projected_q: QuoteRecord,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"确认应用方案：{plan.name}")
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        delta_unit = projected_q.per_set_price - current_q.per_set_price
        delta_batch = projected_q.batch_total - current_q.batch_total
        sign = "+" if delta_batch >= 0 else ""
        summary = QLabel(
            f"<b>{plan.name}</b> — {plan.tagline}<br>"
            f"单套报价：¥{current_q.per_set_price:.2f} → <b>¥{projected_q.per_set_price:.2f}</b>（{sign}¥{delta_unit:.2f}）<br>"
            f"整批总价（{projected_q.production_qty} 套）：¥{current_q.batch_total:,.2f} → "
            f"<b>¥{projected_q.batch_total:,.2f}</b>（{sign}¥{delta_batch:,.2f}）"
        )
        summary.setWordWrap(True)
        lay.addWidget(summary)

        hc = QLabel("🔒 保持不变的硬性约束：" + " · ".join(plan.preserved_constraints))
        hc.setObjectName("BadgeOk")
        hc.setWordWrap(True)
        lay.addWidget(hc)

        tbl = QTableWidget(len(diffs), 3)
        tbl.setHorizontalHeaderLabels(["变更项", "原规格", "新规格"])
        tbl.verticalHeader().setVisible(False)
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for r, (lbl, old_v, new_v) in enumerate(diffs):
            tbl.setItem(r, 0, QTableWidgetItem(lbl))
            tbl.setItem(r, 1, QTableWidgetItem(old_v))
            it_new = QTableWidgetItem(new_v)
            it_new.setForeground(QColor("#184ea6"))
            tbl.setItem(r, 2, it_new)
        lay.addWidget(tbl, 1)

        hint = QLabel("确认后将写入新配置版本与新当前报价（原历史报价保留），并支持点击顶部「撤销」一键回退。")
        hint.setObjectName("Muted")
        lay.addWidget(hint)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("确认写入新版本")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class PlanComparisonWidget(QWidget):
    """Economy / Standard / Premium comparison cards with diff preview & confirmation."""

    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)

        head = QHBoxLayout()
        t = QLabel("三档报价方案对比（经济型 / 标准型 / 精品型）")
        t.setObjectName("SectionTitle")
        sub = QLabel("所有方案均严格保留客户硬性约束，应用前先预览差异并二次确认")
        sub.setObjectName("Muted")
        head.addWidget(t)
        head.addStretch()
        head.addWidget(sub)
        outer.addLayout(head)

        self.cards_row = QHBoxLayout()
        self.cards_row.setSpacing(10)
        outer.addLayout(self.cards_row, 1)

    def refresh(self) -> None:
        while self.cards_row.count():
            item = self.cards_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        proj = self.controller.active_project
        cur_q = proj.quotes[0]
        for plan, diffs, proj_q in self.controller.plan_previews():
            delta = proj_q.batch_total - cur_q.batch_total
            sign = "+" if delta >= 0 else ""

            card = QFrame()
            card.setObjectName("AccentBanner" if plan.key == "standard" else "Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 12, 12, 12)
            cl.setSpacing(6)

            title = QLabel(plan.name)
            title.setObjectName("SectionTitle")
            tag = QLabel(plan.tagline)
            tag.setObjectName("Muted")
            tag.setWordWrap(True)
            cl.addWidget(title)
            cl.addWidget(tag)

            price = QLabel(f"¥{proj_q.per_set_price:.2f} / 套")
            price.setObjectName("PriceHero")
            batch = QLabel(f"整批 ¥{proj_q.batch_total:,.0f}（较当前 {sign}¥{delta:,.0f}）")
            batch.setObjectName("Muted")
            cl.addWidget(price)
            cl.addWidget(batch)

            reason = QLabel(plan.recommendation_reason)
            reason.setWordWrap(True)
            cl.addWidget(reason)

            diff_title = QLabel(f"规格调整预览（共 {len(diffs)} 项）：")
            diff_title.setObjectName("Kicker")
            cl.addWidget(diff_title)

            diff_lines = [f"• {lbl}：{old} → <b>{new}</b>" for lbl, old, new in diffs[:5]]
            if len(diffs) > 5:
                diff_lines.append(f"• 另有 {len(diffs) - 5} 项变更（点击预览查看全部）")
            if not diff_lines:
                diff_lines = ["• 当前配置已完全符合该方案规格"]
            diff_lbl = QLabel("<br>".join(diff_lines))
            diff_lbl.setWordWrap(True)
            cl.addWidget(diff_lbl)

            cl.addStretch()
            btn = QPushButton("预览差异并确认应用…")
            if plan.key == "standard":
                btn.setObjectName("PrimaryBtn")
            btn.setEnabled(bool(diffs))
            btn.clicked.connect(lambda _=False, p=plan: self._on_apply(p))
            cl.addWidget(btn)

            self.cards_row.addWidget(card, 1)

    def _on_apply(self, plan: PlanOption) -> None:
        proj = self.controller.active_project
        diffs, proj_q = preview_plan(proj, plan)
        dlg = PlanConfirmDialog(plan, diffs, proj.quotes[0], proj_q, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.controller.apply_plan(plan)


class QuoteHistoryWidget(QWidget):
    """Current quote itemized breakdown + immutable historical quote versions."""

    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        # Version list
        top_lbl = QLabel("报价版本记录（当前有效报价与历史报价并存，旧版本不可被静默覆盖）")
        top_lbl.setObjectName("SectionTitle")
        lay.addWidget(top_lbl)

        self.ver_table = QTableWidget(0, 6)
        self.ver_table.setHorizontalHeaderLabels(["状态", "报价编号", "规则 / 配置版本", "生成时间", "单套报价", "整批总价"])
        self.ver_table.verticalHeader().setVisible(False)
        self.ver_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ver_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.ver_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.ver_table.setMaximumHeight(140)
        self.ver_table.itemSelectionChanged.connect(self._on_quote_selected)
        lay.addWidget(self.ver_table)

        self.detail_title = QLabel("报价明细")
        self.detail_title.setObjectName("SectionTitle")
        lay.addWidget(self.detail_title)

        self.line_table = QTableWidget(0, 5)
        self.line_table.setHorizontalHeaderLabels(["配件条目", "单套 / 总数", "单套折算", "整批小计", "计价公式（业务模块计算）"])
        self.line_table.verticalHeader().setVisible(False)
        self.line_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.line_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.line_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.line_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.line_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.line_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.line_table, 1)

        self.assump_lbl = QLabel()
        self.assump_lbl.setObjectName("Muted")
        self.assump_lbl.setWordWrap(True)
        lay.addWidget(self.assump_lbl)

    def refresh(self) -> None:
        quotes = self.controller.active_project.quotes
        self.ver_table.blockSignals(True)
        self.ver_table.setRowCount(len(quotes))
        for r, q in enumerate(quotes):
            st = QTableWidgetItem("● 当前有效报价" if q.is_current else "○ 历史报价")
            st.setForeground(QColor("#0f7055" if q.is_current else "#5f7187"))
            self.ver_table.setItem(r, 0, st)
            self.ver_table.setItem(r, 1, QTableWidgetItem(q.quote_id))
            self.ver_table.setItem(r, 2, QTableWidgetItem(f"规则 {q.rule_version} · 配置 v{q.config_version}"))
            self.ver_table.setItem(r, 3, QTableWidgetItem(q.created_at))
            self.ver_table.setItem(r, 4, QTableWidgetItem(f"¥{q.per_set_price:.2f}"))
            self.ver_table.setItem(r, 5, QTableWidgetItem(f"¥{q.batch_total:,.2f}"))
        if quotes:
            self.ver_table.selectRow(0)
            self._render_quote_lines(quotes[0])
        self.ver_table.blockSignals(False)

    def _on_quote_selected(self) -> None:
        rows = self.ver_table.selectionModel().selectedRows()
        quotes = self.controller.active_project.quotes
        if rows and 0 <= rows[0].row() < len(quotes):
            self._render_quote_lines(quotes[rows[0].row()])

    def _render_quote_lines(self, q: QuoteRecord) -> None:
        badge = "当前有效报价" if q.is_current else "历史报价（只读留档）"
        self.detail_title.setText(
            f"{badge} · {q.quote_id}（规则 {q.rule_version} · {q.tier_discount_label}）"
        )
        self.line_table.setRowCount(len(q.lines))
        for r, ln in enumerate(q.lines):
            self.line_table.setItem(r, 0, QTableWidgetItem(ln.label))
            self.line_table.setItem(r, 1, QTableWidgetItem(f"{ln.qty_per_set} / {ln.total_qty:,}"))
            self.line_table.setItem(r, 2, QTableWidgetItem(f"¥{ln.line_per_set:.2f}"))
            self.line_table.setItem(r, 3, QTableWidgetItem(f"¥{ln.line_batch_total:,.2f}"))
            self.line_table.setItem(r, 4, QTableWidgetItem(ln.formula_note))
        if q.assumptions:
            self.assump_lbl.setText("报价假设：" + "；".join(q.assumptions))
        else:
            self.assump_lbl.setText(f"备注：{q.note}（无未确认假设）")


class ChangeLogWidget(QWidget):
    """Audit trail of field-level before/after configuration changes."""

    def __init__(self, controller: WorkbenchController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        t = QLabel("配置变更记录（字段级前后值与版本追溯）")
        t.setObjectName("SectionTitle")
        lay.addWidget(t)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["版本", "时间", "来源", "目标条目", "字段", "变更前后"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hdr = self.table.horizontalHeader()
        for col in range(5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        logs = self.controller.active_project.change_log
        self.table.setRowCount(len(logs))
        for r, rec in enumerate(logs):
            self.table.setItem(r, 0, QTableWidgetItem(f"v{rec.version}"))
            self.table.setItem(r, 1, QTableWidgetItem(rec.timestamp))
            self.table.setItem(r, 2, QTableWidgetItem(rec.source))
            self.table.setItem(r, 3, QTableWidgetItem(rec.target))
            self.table.setItem(r, 4, QTableWidgetItem(rec.field_label))
            self.table.setItem(r, 5, QTableWidgetItem(f"{rec.before} → {rec.after}"))
