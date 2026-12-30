"""Local mock domain model and deterministic pricing engine for BGSA native workbench prototype.

No network requests, no database, no API keys, no real customer data.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


COMPONENT_CATEGORIES = [
    "卡牌",
    "骰子",
    "木质配件",
    "游戏板",
    "包装盒",
    "规则书",
]

# Fixed validated spec schema per category (field_key, label, options_or_none, required_for_quote)
CATEGORY_SPEC_SCHEMA: dict[str, list[tuple[str, str, list[str] | None, bool]]] = {
    "卡牌": [
        ("size", "尺寸", ["63×88 mm (标准扑克)", "57×87 mm (桥牌)", "70×120 mm (塔罗)"], True),
        ("material", "材质", ["300g 铜版纸", "310g 黑芯纸", "330g 蓝芯纸"], True),
        ("finish", "表面工艺", ["普通光油", "哑膜", "布纹压纹 + 光油"], False),
    ],
    "骰子": [
        ("faces", "面数", ["6 面", "8 面", "10 面", "12 面", "20 面"], True),
        ("size", "尺寸", ["14 mm", "16 mm", "18 mm"], True),
        ("material", "材质", ["亚克力", "树脂", "木质"], True),
    ],
    "木质配件": [
        ("shape", "形状", ["方块", "米宝", "圆柱", "圆盘"], True),
        ("size", "尺寸", ["10 mm", "12 mm", "16 mm"], True),
        ("color", "颜色", ["原木色", "四色烤漆", "六色丝印"], False),
    ],
    "游戏板": [
        ("size", "展开尺寸", ["420×297 mm (A3)", "560×420 mm", "560×560 mm"], True),
        ("thickness", "厚度", ["1.5 mm 灰板", "2.0 mm 灰板", "2.5 mm 加厚灰板"], True),
        ("folding", "折叠方式", ["待补充", "对折", "四折", "六折"], True),
    ],
    "包装盒": [
        ("size", "尺寸", ["250×180×50 mm", "295×295×70 mm", "200×140×40 mm"], True),
        ("box_type", "盒型", ["天地盖", "抽屉盒", "翻盖磁吸盒"], True),
        ("material", "材质", ["待补充", "1200g 灰板裱铜版纸", "1500g 灰板裱特种纸"], True),
    ],
    "规则书": [
        ("size", "尺寸", ["A5 (148×210 mm)", "B5 (176×250 mm)", "210×210 mm"], True),
        ("pages", "页数", ["8 页", "12 页", "16 页", "24 页"], True),
        ("binding", "装订方式", ["骑马钉", "胶装", "折页"], True),
    ],
}


@dataclass
class ComponentEntry:
    """配件条目: BOM 中带稳定标识的单项记录，同类可有多项。"""

    entry_id: str
    category: str
    name: str
    qty_per_set: int
    unit: str
    specs: dict[str, str]
    status: str  # "已确认" | "建议" | "报价假设" | "待补充"
    hard_constraint_fields: list[str] = field(default_factory=list)
    assumption_note: str = ""

    def spec_summary(self) -> str:
        parts = [v for v in self.specs.values() if v]
        return " · ".join(parts)

    def missing_fields(self) -> list[str]:
        schema = CATEGORY_SPEC_SCHEMA.get(self.category, [])
        missing = []
        for key, label, _, required in schema:
            val = self.specs.get(key, "")
            if required and (not val or val == "待补充"):
                missing.append(label)
        return missing


@dataclass
class ConfigChangeRecord:
    """配置变更记录: 字段级前后值与版本，支持追溯与撤销。"""

    version: int
    timestamp: str
    source: str  # "AI 工具" | "手动编辑" | "应用方案"
    target: str
    field_label: str
    before: str
    after: str
    applied: bool = True


@dataclass
class QuoteLineItem:
    entry_id: str
    label: str
    qty_per_set: int
    total_qty: int
    unit_cost: float
    setup_fee: float
    line_per_set: float
    line_batch_total: float
    formula_note: str


@dataclass
class QuoteRecord:
    """报价版本: 不可变记录，区分当前有效报价与历史报价。"""

    quote_id: str
    config_version: int
    rule_version: str
    created_at: str
    production_qty: int
    per_set_price: float
    batch_total: float
    tier_discount_label: str
    is_current: bool
    assumptions: list[str]
    lines: list[QuoteLineItem]
    note: str = ""


@dataclass
class ChatMessage:
    role: str  # "user" | "ai" | "system"
    timestamp: str
    text: str
    tool_summary: str = ""
    change_badge: str = ""
    rounds_used: int = 0


@dataclass
class PlanOption:
    """三档候选方案: 经济型 / 标准型 / 精品型。"""

    key: str  # "economy" | "standard" | "premium"
    name: str
    tagline: str
    changes: list[tuple[str, str, str, str]]  # (entry_id, field_key, display_label, new_value)
    preserved_constraints: list[str]
    recommendation_reason: str


@dataclass
class ConfigProject:
    """配置项目: 试用和项目额度的计量单位。"""

    project_id: str
    name: str
    summary: str
    production_qty: int
    player_range: str
    version: int
    updated_at: str
    status_label: str
    hard_constraints: list[str]
    components: list[ComponentEntry]
    chat_history: list[ChatMessage]
    change_log: list[ConfigChangeRecord]
    quotes: list[QuoteRecord]


@dataclass
class AccessSubject:
    """访问主体: 后台授权和管理的客户业务对象，昵称仅用于展示。"""

    subject_id: str
    nickname: str
    mode: str  # "一次性试用模式" | "客户访问密钥"
    quota_used: int
    quota_total: int
    key_status: str  # "试用中" | "有效" | "已暂停" | "已撤销" | "主体已封禁"
    server_url: str = "[https://bgsa-api.example.com](https://bgsa-api.example.com)"
    client_version: str = "v0.1.0-beta"


# ---------------------------------------------------------------------------
# Deterministic Business Pricing Engine (Mock Rules R3 / R2)
# ---------------------------------------------------------------------------

RULE_VERSION_CURRENT = "R3"

BASE_UNIT_COST = {
    "卡牌": 0.085,       # per card
    "骰子": 0.48,        # per die
    "木质配件": 0.14,    # per wooden piece
    "游戏板": 6.80,      # per board
    "包装盒": 7.20,      # per box
    "规则书": 2.10,      # per rulebook
}

SETUP_FEE = {
    "卡牌": 950.0,
    "骰子": 320.0,
    "木质配件": 400.0,
    "游戏板": 1100.0,
    "包装盒": 1350.0,
    "规则书": 480.0,
}

SPEC_MULTIPLIERS: dict[str, float] = {
    # Card
    "300g 铜版纸": 1.00,
    "310g 黑芯纸": 1.24,
    "330g 蓝芯纸": 1.15,
    "普通光油": 1.00,
    "哑膜": 1.12,
    "布纹压纹 + 光油": 1.28,
    "70×120 mm (塔罗)": 1.25,
    # Dice
    "亚克力": 1.00,
    "树脂": 1.35,
    "木质": 1.20,
    "18 mm": 1.15,
    # Wood
    "原木色": 1.00,
    "四色烤漆": 1.22,
    "六色丝印": 1.48,
    "米宝": 1.30,
    # Board
    "1.5 mm 灰板": 0.90,
    "2.0 mm 灰板": 1.00,
    "2.5 mm 加厚灰板": 1.25,
    "对折": 1.00,
    "四折": 1.12,
    "六折": 1.22,
    "560×420 mm": 1.20,
    "560×560 mm": 1.35,
    # Box
    "天地盖": 1.00,
    "抽屉盒": 1.18,
    "翻盖磁吸盒": 1.45,
    "1200g 灰板裱铜版纸": 1.00,
    "1500g 灰板裱特种纸": 1.32,
    "295×295×70 mm": 1.25,
    # Rulebook
    "8 页": 0.85,
    "12 页": 1.00,
    "16 页": 1.20,
    "24 页": 1.45,
    "胶装": 1.22,
}


def quantity_tier_discount(production_qty: int) -> tuple[float, str]:
    if production_qty >= 5000:
        return 0.82, "5000+ 套阶梯 (82折)"
    if production_qty >= 2000:
        return 0.90, "2000+ 套阶梯 (90折)"
    if production_qty >= 1000:
        return 0.95, "1000+ 套阶梯 (95折)"
    return 1.00, "500–999 套标准档 (无阶梯折扣)"


def compute_completeness(project: ConfigProject) -> tuple[int, list[str], list[str]]:
    """Return (percentage, missing_items, assumption_items)."""
    total_required = 0
    filled_required = 0
    missing_items: list[str] = []
    assumption_items: list[str] = []

    for comp in project.components:
        schema = CATEGORY_SPEC_SCHEMA.get(comp.category, [])
        for key, label, _, required in schema:
            val = comp.specs.get(key, "")
            if required:
                total_required += 1
                if val and val != "待补充":
                    filled_required += 1
                else:
                    missing_items.append(f"{comp.name} · {label}")
        if comp.status in ("报价假设", "建议"):
            note = comp.assumption_note or f"{comp.name}含待确认建议/假设"
            assumption_items.append(note)

    pct = int(round((filled_required / total_required) * 100)) if total_required else 100
    return pct, missing_items, assumption_items


def calculate_quote(
    project: ConfigProject,
    *,
    rule_version: str = RULE_VERSION_CURRENT,
    quote_id: str | None = None,
    note: str = "按当前 BOM 与规则计算",
) -> QuoteRecord:
    """Deterministic business pricing module: base unit cost * spec multipliers + setup fee + qty tier."""
    qty = max(1, project.production_qty)
    discount, tier_label = quantity_tier_discount(qty)
    lines: list[QuoteLineItem] = []
    assumptions: list[str] = []
    total_batch = 0.0

    for comp in project.components:
        base = BASE_UNIT_COST.get(comp.category, 1.0)
        mult = 1.0
        mult_notes: list[str] = []
        for k, v in comp.specs.items():
            if v == "待补充":
                assumptions.append(f"{comp.name}({k}) 暂按默认标准规格估算")
                mult_notes.append("默认系数1.00")
                continue
            m = SPEC_MULTIPLIERS.get(v, 1.0)
            mult *= m
            if m != 1.0:
                mult_notes.append(f"{v}×{m:.2f}")

        setup = SETUP_FEE.get(comp.category, 300.0)
        unit_eff = base * mult * discount
        batch_line = comp.qty_per_set * qty * unit_eff + setup
        per_set_line = batch_line / qty
        total_batch += batch_line
        lines.append(
            QuoteLineItem(
                entry_id=comp.entry_id,
                label=f"{comp.category} · {comp.name}",
                qty_per_set=comp.qty_per_set,
                total_qty=comp.qty_per_set * qty,
                unit_cost=round(unit_eff, 4),
                setup_fee=setup,
                line_per_set=round(per_set_line, 2),
                line_batch_total=round(batch_line, 2),
                formula_note=f"基础 ¥{base:.3f} × 系数 {mult:.2f} × 阶梯 {discount:.2f} + 开机费 ¥{setup:.0f}"
                + (f" ({', '.join(mult_notes)})" if mult_notes else ""),
            )
        )

    per_set = round(total_batch / qty, 2)
    total_batch = round(total_batch, 2)
    qid = quote_id or f"Q-{project.version:02d}-{rule_version}"
    return QuoteRecord(
        quote_id=qid,
        config_version=project.version,
        rule_version=rule_version,
        created_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        production_qty=qty,
        per_set_price=per_set,
        batch_total=total_batch,
        tier_discount_label=tier_label,
        is_current=True,
        assumptions=assumptions,
        lines=lines,
        note=note,
    )


def build_three_tier_plans(project: ConfigProject) -> list[PlanOption]:
    """Build Economy / Standard / Premium plans while preserving all hard constraints."""
    preserved = list(project.hard_constraints)
    return [
        PlanOption(
            key="economy",
            name="经济型方案",
            tagline="严控单套成本，适合众筹早鸟或入门铺货",
            changes=[
                ("card-main", "material", "主牌组 · 材质", "300g 铜版纸"),
                ("card-main", "finish", "主牌组 · 表面工艺", "普通光油"),
                ("wood-cube", "color", "资源方块 · 颜色", "原木色"),
                ("board-main", "thickness", "主游戏板 · 厚度", "1.5 mm 灰板"),
                ("board-main", "folding", "主游戏板 · 折叠方式", "对折"),
                ("box-main", "box_type", "主包装盒 · 盒型", "天地盖"),
                ("box-main", "material", "主包装盒 · 材质", "1200g 灰板裱铜版纸"),
            ],
            preserved_constraints=preserved,
            recommendation_reason="保留全部硬性数量与核心配件，通过 1.5mm 灰板、普通光油和原木方块压缩单套成本。",
        ),
        PlanOption(
            key="standard",
            name="标准型方案（推荐）",
            tagline="零售渠道均衡质感，耐用性与成本兼顾",
            changes=[
                ("card-main", "material", "主牌组 · 材质", "330g 蓝芯纸"),
                ("card-main", "finish", "主牌组 · 表面工艺", "哑膜"),
                ("wood-cube", "color", "资源方块 · 颜色", "四色烤漆"),
                ("board-main", "thickness", "主游戏板 · 厚度", "2.0 mm 灰板"),
                ("board-main", "folding", "主游戏板 · 折叠方式", "四折"),
                ("box-main", "box_type", "主包装盒 · 盒型", "天地盖"),
                ("box-main", "material", "主包装盒 · 材质", "1200g 灰板裱铜版纸"),
            ],
            preserved_constraints=preserved,
            recommendation_reason="补齐游戏板四折与包装盒 1200g 灰板，蓝芯纸 + 哑膜提升家庭聚会高频洗牌手感。",
        ),
        PlanOption(
            key="premium",
            name="精品型方案",
            tagline="收藏/礼盒级质感，强化开箱体验与耐磨度",
            changes=[
                ("card-main", "material", "主牌组 · 材质", "310g 黑芯纸"),
                ("card-main", "finish", "主牌组 · 表面工艺", "布纹压纹 + 光油"),
                ("wood-cube", "color", "资源方块 · 颜色", "六色丝印"),
                ("board-main", "thickness", "主游戏板 · 厚度", "2.5 mm 加厚灰板"),
                ("board-main", "folding", "主游戏板 · 折叠方式", "四折"),
                ("box-main", "box_type", "主包装盒 · 盒型", "翻盖磁吸盒"),
                ("box-main", "material", "主包装盒 · 材质", "1500g 灰板裱特种纸"),
            ],
            preserved_constraints=preserved,
            recommendation_reason="黑芯布纹牌 + 2.5mm 加厚板 + 磁吸特种纸盒，适合精品零售与高端众筹档位。",
        ),
    ]


def preview_plan(project: ConfigProject, plan: PlanOption) -> tuple[list[tuple[str, str, str]], QuoteRecord]:
    """Compute field-level diffs and projected quote without mutating the project."""
    clone = deepcopy(project)
    clone.version += 1
    diffs: list[tuple[str, str, str]] = []
    by_id = {c.entry_id: c for c in clone.components}
    for entry_id, field_key, label, new_val in plan.changes:
        comp = by_id.get(entry_id)
        if not comp:
            continue
        old_val = comp.specs.get(field_key, "")
        if old_val != new_val:
            diffs.append((label, old_val or "未设置", new_val))
            comp.specs[field_key] = new_val
            if not comp.missing_fields():
                comp.status = "已确认"
    projected = calculate_quote(clone, note=f"预览：{plan.name}")
    return diffs, projected


# ---------------------------------------------------------------------------
# Initial Mock Dataset (Realistic BGSA Projects)
# ---------------------------------------------------------------------------

def create_initial_state() -> tuple[AccessSubject, list[ConfigProject]]:
    subject = AccessSubject(
        subject_id="SUBJ-8841",
        nickname="林先生",
        mode="一次性试用模式",
        quota_used=1,
        quota_total=1,
        key_status="试用中",
    )

    p1_components = [
        ComponentEntry(
            entry_id="card-main",
            category="卡牌",
            name="主牌组",
            qty_per_set=100,
            unit="张",
            specs={"size": "63×88 mm (标准扑克)", "material": "300g 铜版纸", "finish": "普通光油"},
            status="已确认",
            hard_constraint_fields=["qty_per_set"],
        ),
        ComponentEntry(
            entry_id="card-role",
            category="卡牌",
            name="角色身份卡",
            qty_per_set=12,
            unit="张",
            specs={"size": "70×120 mm (塔罗)", "material": "300g 铜版纸", "finish": "哑膜"},
            status="建议",
            assumption_note="角色身份卡：AI 建议哑膜防反光",
        ),
        ComponentEntry(
            entry_id="dice-main",
            category="骰子",
            name="标准六面骰",
            qty_per_set=6,
            unit="颗",
            specs={"faces": "6 面", "size": "16 mm", "material": "亚克力"},
            status="已确认",
            hard_constraint_fields=["qty_per_set", "faces"],
        ),
        ComponentEntry(
            entry_id="wood-cube",
            category="木质配件",
            name="资源方块",
            qty_per_set=40,
            unit="个",
            specs={"shape": "方块", "size": "12 mm", "color": "原木色"},
            status="建议",
            hard_constraint_fields=["qty_per_set"],
            assumption_note="资源方块：12mm 原木色为 AI 推荐默认",
        ),
        ComponentEntry(
            entry_id="board-main",
            category="游戏板",
            name="主游戏板",
            qty_per_set=1,
            unit="张",
            specs={"size": "420×297 mm (A3)", "thickness": "2.0 mm 灰板", "folding": "待补充"},
            status="待补充",
            hard_constraint_fields=["qty_per_set"],
            assumption_note="主游戏板折叠方式待确认（暂按对折估算）",
        ),
        ComponentEntry(
            entry_id="box-main",
            category="包装盒",
            name="主包装盒",
            qty_per_set=1,
            unit="个",
            specs={"size": "250×180×50 mm", "box_type": "天地盖", "material": "待补充"},
            status="待补充",
            hard_constraint_fields=["qty_per_set"],
            assumption_note="主包装盒材质待确认（暂按 1200g 灰板估算）",
        ),
        ComponentEntry(
            entry_id="rule-main",
            category="规则书",
            name="中文规则书",
            qty_per_set=1,
            unit="本",
            specs={"size": "A5 (148×210 mm)", "pages": "12 页", "binding": "骑马钉"},
            status="已确认",
        ),
    ]

    p1 = ConfigProject(
        project_id="PRJ-2026-001",
        name="家庭聚会桌游",
        summary="2–4 人轻量策略桌游，首批 1000 套试产询价",
        production_qty=1000,
        player_range="2–4 人",
        version=4,
        updated_at="今天 12:48",
        status_label="配置中 · 待补全 2 项",
        hard_constraints=[
            "生产套数固定 1000 套",
            "主牌组每套 100 张",
            "六面骰子每套 6 颗",
            "木质方块每套 40 个",
        ],
        components=p1_components,
        chat_history=[
            ChatMessage(
                role="user",
                timestamp="12:38",
                text="我想生产 1000 套适合 2-4 人玩的家庭聚会桌游，每套 100 张卡牌、6 颗六面骰、40 个木质方块、1 张游戏板、1 个包装盒和 1 本规则书，另外加 12 张大尺寸角色卡。",
            ),
            ChatMessage(
                role="ai",
                timestamp="12:39",
                text="已按 1000 套建立配件清单（共 7 个独立条目，其中卡牌含主牌组与角色身份卡两项）。\n您的生产套数及核心数量已锁定为硬性约束，后续方案对比不会擅自放宽。\n目前还需要确认 2 项关键规格：\n1. 主游戏板的折叠方式（对折 / 四折）；\n2. 主包装盒的灰板材质。",
                tool_summary="工具执行 2/5 轮：create_bom_entries(7项) → calculate_quote(规则 R3)",
                change_badge="配置 v1 → v2 · 新增 7 项",
                rounds_used=2,
            ),
            ChatMessage(
                role="user",
                timestamp="12:44",
                text="主牌组先按 300g 铜版纸估算，盒子先按天地盖，帮我看看大概多少钱。",
            ),
            ChatMessage(
                role="ai",
                timestamp="12:45",
                text="已将主牌组材质更新为 300g 铜版纸、包装盒盒型更新为天地盖，并按当前报价规则 R3 完成估算。\n未确认的游戏板折叠方式与包装盒材质已标注为“报价假设”，您可以直接在 BOM 表单里修改，或切换“三档方案对比”预览经济型/标准型/精品型的价格差异。",
                tool_summary="工具执行 2/5 轮：patch_component_specs(2字段) → calculate_quote(规则 R3)",
                change_badge="配置 v3 → v4 · 2 字段已应用",
                rounds_used=2,
            ),
        ],
        change_log=[
            ConfigChangeRecord(4, "今天 12:45", "AI 工具", "主包装盒", "盒型", "未设置", "天地盖"),
            ConfigChangeRecord(3, "今天 12:45", "AI 工具", "主牌组", "材质", "未设置", "300g 铜版纸"),
            ConfigChangeRecord(2, "今天 12:39", "AI 工具", "角色身份卡", "新增条目", "无", "12 张 · 70×120 mm"),
            ConfigChangeRecord(1, "今天 12:38", "AI 工具", "配置项目", "初始化 BOM", "空白", "1000 套 · 6 类配件"),
        ],
        quotes=[],
    )

    current_q = calculate_quote(p1, rule_version="R3", quote_id="Q-04-R3", note="当前有效报价（含 2 项报价假设）")
    # Add an immutable historical quote under older rule R2 so the UI proves history + rule version visibility
    hist_q = QuoteRecord(
        quote_id="Q-02-R2",
        config_version=2,
        rule_version="R2",
        created_at="2026-12-28 16:20",
        production_qty=1000,
        per_set_price=round(current_q.per_set_price + 2.65, 2),
        batch_total=round(current_q.batch_total + 2650.0, 2),
        tier_discount_label="1000+ 套阶梯 (95折)",
        is_current=False,
        assumptions=["当时规则 R2 尚未下调铜版纸开机费"],
        lines=deepcopy(current_q.lines),
        note="历史报价 · 旧规则版本 R2（保留原配置 v2，不静默覆盖）",
    )
    p1.quotes = [current_q, hist_q]

    # Second project (historical / read-only or switchable demo)
    p2_components = [
        ComponentEntry("p2-card", "卡牌", "探险事件牌", 80, "张", {"size": "63×88 mm (标准扑克)", "material": "330g 蓝芯纸", "finish": "哑膜"}, "已确认", ["qty_per_set"]),
        ComponentEntry("p2-dice", "骰子", "行动骰", 4, "颗", {"faces": "6 面", "size": "16 mm", "material": "木质"}, "已确认"),
        ComponentEntry("p2-wood", "木质配件", "探险家米宝", 8, "个", {"shape": "米宝", "size": "16 mm", "color": "四色烤漆"}, "已确认"),
        ComponentEntry("p2-board", "游戏板", "森林地图板", 1, "张", {"size": "560×420 mm", "thickness": "2.0 mm 灰板", "folding": "四折"}, "已确认"),
        ComponentEntry("p2-box", "包装盒", "标准盒", 1, "个", {"size": "295×295×70 mm", "box_type": "天地盖", "material": "1200g 灰板裱铜版纸"}, "已确认"),
        ComponentEntry("p2-rule", "规则书", "双语规则书", 1, "本", {"size": "B5 (176×250 mm)", "pages": "16 页", "binding": "骑马钉"}, "已确认"),
    ]
    p2 = ConfigProject(
        project_id="PRJ-2026-002",
        name="森林探险卡牌",
        summary="已完成规格确认，2000 套标准零售版",
        production_qty=2000,
        player_range="2–5 人",
        version=6,
        updated_at="昨天 19:10",
        status_label="已报价 · 完整度 100%",
        hard_constraints=["生产套数固定 2000 套", "探险事件牌每套 80 张"],
        components=p2_components,
        chat_history=[
            ChatMessage("user", "昨天 18:50", "把森林探险的生产数量提高到 2000 套，其余规格不变，重新算一下报价。"),
            ChatMessage("ai", "昨天 18:51", "已将生产套数更新为 2000 套，触发 2000+ 套 90 折阶梯，已生成新报价版本 Q-06-R3。", "工具执行 2/5 轮：update_production_qty(2000) → calculate_quote(R3)", "配置 v5 → v6", 2),
        ],
        change_log=[
            ConfigChangeRecord(6, "昨天 18:51", "AI 工具", "配置项目", "生产套数", "1000 套", "2000 套"),
        ],
        quotes=[],
    )
    p2.quotes = [calculate_quote(p2, rule_version="R3", quote_id="Q-06-R3", note="当前有效报价 · 完整度 100%")]

    return subject, [p1, p2]
