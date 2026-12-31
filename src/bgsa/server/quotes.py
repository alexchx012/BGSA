from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


DEFAULT_RULE_VERSION = "simulated-v1"
CURRENCY = "CNY"

BLOCKING_FIELDS = {
    "card": {"size": "尺寸", "material": "材质"},
    "die": {"face_count": "面数", "size": "尺寸", "material": "材质"},
    "wooden_piece": {"shape": "形状", "size": "尺寸"},
    "game_board": {"size": "尺寸", "thickness": "厚度", "fold_type": "折叠方式"},
    "box": {"size": "尺寸", "box_type": "盒型", "material": "材质"},
    "rulebook": {"size": "尺寸", "page_count": "页数", "binding": "装订方式"},
}

ASSUMED_SPECIFICATIONS = {
    "card": {"finish": "matte"},
    "wooden_piece": {"color": "natural"},
}

BASE_UNIT_PRICE_FEN = {
    "card": 18,
    "die": 120,
    "wooden_piece": 45,
    "game_board": 300,
    "box": 250,
    "rulebook": 180,
}

SETUP_FEE_FEN = {
    "card": 15_000,
    "die": 8_000,
    "wooden_piece": 6_000,
    "game_board": 25_000,
    "box": 18_000,
    "rulebook": 12_000,
}

QUANTITY_TIERS = (
    {"last_set": 999, "factor": Decimal("1.00")},
    {"last_set": 1_999, "factor": Decimal("0.96")},
    {"last_set": None, "factor": Decimal("0.92")},
)

SPECIFICATION_FACTORS = {
    "card": {
        "size": {"small": "0.85", "standard": "1.00", "large": "1.20", "tarot": "1.30"},
        "material": {"paper": "1.00", "linen": "1.15", "plastic": "1.35"},
        "finish": {"matte": "1.00", "gloss": "1.05", "foil": "1.20"},
    },
    "die": {
        "face_count": {"4": "0.90", "6": "1.00", "8": "1.10", "10": "1.20", "12": "1.30", "20": "1.50"},
        "size": {"12 mm": "0.85", "16 mm": "1.00", "20 mm": "1.20"},
        "material": {"plastic": "1.00", "wood": "1.15", "resin": "1.30"},
    },
    "wooden_piece": {
        "shape": {"disc": "0.90", "cube": "1.00", "meeple": "1.25"},
        "size": {"small": "0.80", "medium": "1.00", "large": "1.30"},
    },
    "game_board": {
        "size": {"small": "0.80", "medium": "1.00", "large": "1.25"},
        "thickness": {"1 mm": "0.80", "2 mm": "1.00", "3 mm": "1.20"},
        "fold_type": {"flat": "1.00", "two-panel": "1.10", "four-panel": "1.20"},
    },
    "box": {
        "size": {"small": "0.80", "medium": "1.00", "large": "1.25"},
        "box_type": {"regular": "1.00", "magnetic": "1.25", "drawer": "1.35"},
        "material": {"cardboard": "1.00", "rigid": "1.25"},
    },
    "rulebook": {
        "size": {"a5": "1.00", "a4": "1.50"},
        "binding": {"saddle stitch": "1.00", "perfect": "1.15", "case": "1.30"},
    },
}


def quote_blockers(bom: dict[str, Any]) -> list[dict[str, str]]:
    blockers = []
    production_set_count = bom.get("production_set_count")
    if type(production_set_count) is not int or production_set_count <= 0:
        blockers.append({"component_name": "项目", "field": "production_set_count", "label": "生产套数"})

    items = bom.get("items")
    if not isinstance(items, list) or not items:
        blockers.append({"component_name": "项目", "field": "items", "label": "至少添加一项配件"})
        return blockers

    included_items = [item for item in items if not item.get("excluded_from_quote", False)]
    if not included_items:
        blockers.append(
            {"component_name": "项目", "field": "included_items", "label": "至少保留一项计价配件"}
        )

    for item in items:
        category = item.get("category")
        component_name = item.get("name") or "未命名配件"
        if item.get("excluded_from_quote", False):
            continue

        customer_price = item.get("customer_unit_price")
        if category == "other":
            if not customer_price:
                blockers.append(
                    {
                        "component_name": component_name,
                        "field": "customer_unit_price",
                        "label": "客户提供单价",
                    }
                )
                continue
            blockers.extend(_customer_price_blockers(item, customer_price, component_name))
            continue

        required_fields = BLOCKING_FIELDS.get(category)
        if required_fields is None:
            blockers.append(
                {"component_name": component_name, "field": "category", "label": "尚无适用报价规则"}
            )
            continue

        quantity = item.get("quantity_per_set")
        if type(quantity) is not int or quantity <= 0:
            blockers.append(
                {"component_name": component_name, "field": "quantity_per_set", "label": "单套数量"}
            )

        specifications = item.get("specifications")
        if not isinstance(specifications, dict):
            specifications = {}
        for field, label in required_fields.items():
            value = specifications.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                blockers.append(
                    {"component_name": component_name, "field": field, "label": label}
                )
        if customer_price:
            blockers.extend(_customer_price_blockers(item, customer_price, component_name))

    return blockers


def _customer_price_blockers(
    item: dict[str, Any], customer_price: dict[str, Any], component_name: str
) -> list[dict[str, str]]:
    blockers = []
    if customer_price.get("currency") != CURRENCY:
        blockers.append(
            {
                "component_name": component_name,
                "field": "customer_unit_price.currency",
                "label": f"目前只支持 {CURRENCY} 计价",
            }
        )
    component_unit = item.get("quantity_unit", "piece")
    price_unit = customer_price.get("unit")
    units_match = price_unit == component_unit or (
        price_unit == "dozen" and component_unit == "piece"
    )
    if not units_match:
        blockers.append(
            {
                "component_name": component_name,
                "field": "customer_unit_price.unit",
                "label": "客户单价单位须与配件数量单位一致",
            }
        )
    return blockers


def calculate_quote(bom: dict[str, Any]) -> dict[str, Any]:
    blockers = quote_blockers(bom)
    if blockers:
        raise ValueError("报价阻塞字段尚未补齐")

    input_snapshot = quote_input_snapshot(bom)
    production_set_count = input_snapshot["production_set_count"]
    tier_segments = _production_tier_segments(production_set_count)
    weighted_set_count = sum(
        Decimal(segment["set_count"]) * Decimal(segment["factor"])
        for segment in tier_segments
    )
    line_items = []
    excluded_items = []

    for item in input_snapshot["items"]:
        quantity_per_set = item["quantity_per_set"]
        total_quantity = quantity_per_set * production_set_count
        if item.get("excluded_from_quote", False):
            excluded = {
                "entry_id": item["entry_id"],
                "category": item["category"],
                "name": item["name"],
                "quantity_per_set": quantity_per_set,
                "quantity_unit": item["quantity_unit"],
                "total_quantity": total_quantity,
                "reason": "客户明确排除于本次报价",
            }
            excluded_items.append(excluded)
            line_items.append(
                {
                    **excluded,
                    "included_in_quote": False,
                    "pricing_status": "excluded_by_customer",
                    "line_total_fen": 0,
                    "assumptions": [],
                }
            )
            continue

        customer_price = item.get("customer_unit_price")
        if customer_price:
            line_items.append(_customer_priced_line(item, customer_price, production_set_count))
            continue

        effective_specifications = dict(item["specifications"])
        assumptions = []
        for field, value in ASSUMED_SPECIFICATIONS.get(item["category"], {}).items():
            if field not in effective_specifications:
                effective_specifications[field] = value
                assumptions.append(
                    {"field": field, "value": value, "reason": "非阻塞规格缺失，采用报价规则默认值"}
                )

        coefficient, coefficient_notes = _specification_coefficient(
            item["category"], effective_specifications
        )
        assumptions.extend(coefficient_notes)
        variable_cost_fen = _round_fen(
            Decimal(BASE_UNIT_PRICE_FEN[item["category"]])
            * coefficient
            * Decimal(quantity_per_set)
            * weighted_set_count
        )
        setup_fee_fen = SETUP_FEE_FEN[item["category"]]
        line_total_fen = variable_cost_fen + setup_fee_fen
        average_unit_price_fen = _round_fen(Decimal(variable_cost_fen) / Decimal(total_quantity))
        line_items.append(
            {
                "entry_id": item["entry_id"],
                "category": item["category"],
                "name": item["name"],
                "quantity_per_set": quantity_per_set,
                "total_quantity": total_quantity,
                "specifications_used": effective_specifications,
                "base_unit_price_fen": BASE_UNIT_PRICE_FEN[item["category"]],
                "specification_factor": _decimal_text(coefficient),
                "quantity_tiers": deepcopy(tier_segments),
                "average_unit_price_fen": average_unit_price_fen,
                "variable_cost_fen": variable_cost_fen,
                "setup_fee_fen": setup_fee_fen,
                "line_total_fen": line_total_fen,
                "assumptions": assumptions,
                "included_in_quote": True,
                "pricing_status": "rule_priced",
            }
        )

    total_fen = sum(item["line_total_fen"] for item in line_items)
    return {
        "rule_version": DEFAULT_RULE_VERSION,
        "currency": CURRENCY,
        "scope": "partial" if excluded_items else "complete",
        "is_partial": bool(excluded_items),
        "excluded_items": excluded_items,
        "production_set_count": production_set_count,
        "total_fen": total_fen,
        "per_set_fen": _round_fen(Decimal(total_fen) / Decimal(production_set_count)),
        "input_snapshot": input_snapshot,
        "line_items": line_items,
    }


def quote_input_snapshot(bom: dict[str, Any]) -> dict[str, Any]:
    return {
        "production_set_count": bom["production_set_count"],
        "items": [
            {
                "entry_id": item["entry_id"],
                "category": item["category"],
                "name": item["name"],
                "quantity_per_set": item["quantity_per_set"],
                "quantity_unit": item.get("quantity_unit", "piece"),
                "specifications": deepcopy(item.get("specifications", {})),
                "unpriced_attributes": deepcopy(item.get("unpriced_attributes", {})),
                "customer_unit_price": deepcopy(item.get("customer_unit_price")),
                "excluded_from_quote": item.get("excluded_from_quote", False),
            }
            for item in bom["items"]
        ],
    }


def _customer_priced_line(
    item: dict[str, Any], customer_price: dict[str, Any], production_set_count: int
) -> dict[str, Any]:
    quantity_per_set = item["quantity_per_set"]
    total_quantity = quantity_per_set * production_set_count
    unit_price_fen = Decimal(str(customer_price["amount"])) * Decimal(100)
    if customer_price["unit"] == "dozen" and item["quantity_unit"] == "piece":
        unit_price_fen /= Decimal(12)
    line_total_fen = _round_fen(unit_price_fen * Decimal(total_quantity))
    average_unit_price_fen = _round_fen(Decimal(line_total_fen) / Decimal(total_quantity))
    return {
        "entry_id": item["entry_id"],
        "category": item["category"],
        "name": item["name"],
        "quantity_per_set": quantity_per_set,
        "quantity_unit": item["quantity_unit"],
        "total_quantity": total_quantity,
        "specifications_used": deepcopy(item["specifications"]),
        "base_unit_price_fen": _round_fen(unit_price_fen),
        "specification_factor": "1",
        "quantity_tiers": [],
        "average_unit_price_fen": average_unit_price_fen,
        "variable_cost_fen": line_total_fen,
        "setup_fee_fen": 0,
        "line_total_fen": line_total_fen,
        "assumptions": [],
        "included_in_quote": True,
        "pricing_status": "customer_provided",
        "customer_unit_price": deepcopy(customer_price),
    }


def _production_tier_segments(production_set_count: int) -> list[dict[str, Any]]:
    segments = []
    first_set = 1
    remaining_sets = production_set_count

    for tier in QUANTITY_TIERS:
        last_set = tier["last_set"]
        available_sets = remaining_sets if last_set is None else last_set - first_set + 1
        set_count = min(remaining_sets, available_sets)
        if set_count > 0:
            segments.append(
                {
                    "first_set": first_set,
                    "last_set": first_set + set_count - 1,
                    "set_count": set_count,
                    "factor": _decimal_text(tier["factor"]),
                }
            )
            first_set += set_count
            remaining_sets -= set_count
        if remaining_sets == 0:
            break

    return segments


def _specification_coefficient(
    category: str, specifications: dict[str, Any]
) -> tuple[Decimal, list[dict[str, str]]]:
    coefficient = Decimal("1.00")
    assumptions = []
    factors = SPECIFICATION_FACTORS.get(category, {})

    for field, value in specifications.items():
        options = factors.get(field)
        if options is None:
            continue
        factor_text = options.get(str(value).strip().lower())
        if factor_text is None:
            assumptions.append(
                {
                    "field": field,
                    "value": str(value),
                    "reason": "该规格值暂无单独系数，按基础系数 1.00 估算",
                }
            )
            continue
        coefficient *= Decimal(factor_text)

    if category == "rulebook":
        pages = specifications.get("page_count")
        if type(pages) is int:
            coefficient *= max(Decimal("0.80"), Decimal(pages) / Decimal(24))

    return coefficient, assumptions


def _round_fen(amount: Decimal) -> int:
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _decimal_text(value: Decimal) -> str:
    rounded = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return format(rounded.normalize(), "f")
