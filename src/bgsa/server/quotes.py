import re
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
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

    if not any(not item.get("excluded_from_quote", False) for item in items):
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


def default_quote_rules() -> dict[str, Any]:
    return {
        "base_unit_price_fen": dict(BASE_UNIT_PRICE_FEN),
        "setup_fee_fen": dict(SETUP_FEE_FEN),
        "quantity_tiers": [
            {"last_set": tier["last_set"], "factor": _decimal_text(tier["factor"])}
            for tier in QUANTITY_TIERS
        ],
        "specification_factors": deepcopy(SPECIFICATION_FACTORS),
        "assumed_specifications": deepcopy(ASSUMED_SPECIFICATIONS),
        "rulebook_page_factor": {"page_divisor": 24, "minimum_factor": "0.80"},
    }


def normalize_quote_rules(rules: Any) -> dict[str, Any]:
    if not isinstance(rules, dict):
        raise ValueError("报价规则必须是对象")

    expected_keys = {
        "base_unit_price_fen",
        "setup_fee_fen",
        "quantity_tiers",
        "specification_factors",
        "assumed_specifications",
        "rulebook_page_factor",
    }
    if set(rules) != expected_keys:
        raise ValueError("报价规则字段不完整或包含未知字段")

    categories = set(BASE_UNIT_PRICE_FEN)
    base_prices = _normalize_integer_map(rules["base_unit_price_fen"], categories, "基础单价", 1)
    setup_fees = _normalize_integer_map(rules["setup_fee_fen"], categories, "开机费", 0)
    tiers = _normalize_quantity_tiers(rules["quantity_tiers"])
    specification_factors = _normalize_specification_factors(rules["specification_factors"])
    assumed_specifications = _normalize_assumed_specifications(rules["assumed_specifications"])
    page_factor = rules["rulebook_page_factor"]
    if not isinstance(page_factor, dict) or set(page_factor) != {"page_divisor", "minimum_factor"}:
        raise ValueError("规则书页数系数无效")
    divisor = page_factor["page_divisor"]
    if type(divisor) is not int or divisor <= 0:
        raise ValueError("规则书页数系数分母必须是正整数")
    minimum = _normalize_factor(page_factor["minimum_factor"], "规则书最低页数系数")

    return {
        "base_unit_price_fen": base_prices,
        "setup_fee_fen": setup_fees,
        "quantity_tiers": tiers,
        "specification_factors": specification_factors,
        "assumed_specifications": assumed_specifications,
        "rulebook_page_factor": {"page_divisor": divisor, "minimum_factor": minimum},
    }


def excluded_quote_item_view(item: dict[str, Any], production_set_count: int) -> dict[str, Any]:
    return {
        "entry_id": item["entry_id"],
        "category": item["category"],
        "name": item["name"],
        "quantity_per_set": item["quantity_per_set"],
        "quantity_unit": item.get("quantity_unit", "piece"),
        "total_quantity": item["quantity_per_set"] * production_set_count,
        "reason": "客户明确排除于本次报价",
    }


def calculate_quote(
    bom: dict[str, Any],
    rules: dict[str, Any] | None = None,
    rule_version: str = DEFAULT_RULE_VERSION,
) -> dict[str, Any]:
    blockers = quote_blockers(bom)
    if blockers:
        raise ValueError("报价阻塞字段尚未补齐")

    active_rules = normalize_quote_rules(rules or default_quote_rules())
    return _calculate_quote_with_normalized_rules(bom, active_rules, rule_version)


def _calculate_quote_with_normalized_rules(
    bom: dict[str, Any], active_rules: dict[str, Any], rule_version: str
) -> dict[str, Any]:
    input_snapshot = quote_input_snapshot(bom)
    production_set_count = input_snapshot["production_set_count"]
    tier_segments = _production_tier_segments(
        production_set_count, active_rules["quantity_tiers"]
    )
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
            excluded = excluded_quote_item_view(item, production_set_count)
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
        for path in item.get("assumed_fields", []):
            field = path.rsplit(".", 1)[-1]
            if field in effective_specifications:
                assumptions.append({
                    "field": field,
                    "value": effective_specifications[field],
                    "reason": "客户尚未确认，该非阻塞字段作为报价假设",
                })
        for field, value in active_rules["assumed_specifications"].get(
            item["category"], {}
        ).items():
            if field not in effective_specifications:
                effective_specifications[field] = value
                assumptions.append(
                    {"field": field, "value": value, "reason": "非阻塞规格缺失，采用报价规则默认值"}
                )

        coefficient, coefficient_notes = _specification_coefficient(
            item["category"],
            effective_specifications,
            active_rules["specification_factors"],
            active_rules["rulebook_page_factor"],
        )
        assumptions.extend(coefficient_notes)
        variable_cost_fen = _round_fen(
            Decimal(active_rules["base_unit_price_fen"][item["category"]])
            * coefficient
            * Decimal(quantity_per_set)
            * weighted_set_count
        )
        setup_fee_fen = active_rules["setup_fee_fen"][item["category"]]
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
                "base_unit_price_fen": active_rules["base_unit_price_fen"][item["category"]],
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
        "rule_version": rule_version,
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
                "field_sources": deepcopy(item.get("field_sources", {})),
                "assumed_fields": deepcopy(item.get("assumed_fields", [])),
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


def _production_tier_segments(
    production_set_count: int, quantity_tiers: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    segments = []
    first_set = 1
    remaining_sets = production_set_count

    for tier in quantity_tiers or default_quote_rules()["quantity_tiers"]:
        last_set = tier["last_set"]
        available_sets = remaining_sets if last_set is None else last_set - first_set + 1
        set_count = min(remaining_sets, available_sets)
        if set_count > 0:
            segments.append(
                {
                    "first_set": first_set,
                    "last_set": first_set + set_count - 1,
                    "set_count": set_count,
                    "factor": _decimal_text(Decimal(tier["factor"])),
                }
            )
            first_set += set_count
            remaining_sets -= set_count
        if remaining_sets == 0:
            break

    return segments


def _specification_coefficient(
    category: str,
    specifications: dict[str, Any],
    specification_factors: dict[str, Any] | None = None,
    rulebook_page_factor: dict[str, Any] | None = None,
) -> tuple[Decimal, list[dict[str, str]]]:
    coefficient = Decimal("1.00")
    assumptions = []
    factors_by_category = specification_factors or SPECIFICATION_FACTORS
    factors = factors_by_category.get(category, {})

    for field, value in specifications.items():
        options = factors.get(field)
        if options is None:
            continue
        specification_key = str(value).strip().lower()
        factor_text = options.get(specification_key)
        if factor_text is None and field in {"size", "thickness"}:
            millimeters = _metric_millimeters(specification_key)
            if millimeters is not None:
                factor_text = next(
                    (
                        option_factor
                        for option, option_factor in options.items()
                        if _metric_millimeters(option) == millimeters
                    ),
                    None,
                )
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
            page_factor = rulebook_page_factor or {
                "page_divisor": 24,
                "minimum_factor": "0.80",
            }
            coefficient *= max(
                Decimal(page_factor["minimum_factor"]),
                Decimal(pages) / Decimal(page_factor["page_divisor"]),
            )

    return coefficient, assumptions


def _metric_millimeters(value: str) -> Decimal | None:
    """Normalize a metric measurement to millimeters for equivalent rule lookup."""
    metric = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(mm|cm)", value.strip().lower())
    if metric is None:
        return None
    number, unit = metric.groups()
    millimeters = Decimal(number)
    return millimeters * Decimal("10") if unit == "cm" else millimeters


def _round_fen(amount: Decimal) -> int:
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _decimal_text(value: Decimal) -> str:
    rounded = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return format(rounded.normalize(), "f")


def _normalize_integer_map(value: Any, keys: set[str], label: str, minimum: int) -> dict[str, int]:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError(f"{label}必须包含全部标准配件类别")
    if any(type(amount) is not int or amount < minimum for amount in value.values()):
        raise ValueError(f"{label}必须使用有效的整数分金额")
    return {category: value[category] for category in sorted(keys)}


def _normalize_quantity_tiers(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("数量阶梯不能为空")

    tiers = []
    previous_last_set = 0
    previous_factor = Decimal("Infinity")
    for index, tier in enumerate(value):
        if not isinstance(tier, dict) or set(tier) != {"last_set", "factor"}:
            raise ValueError("数量阶梯字段无效")
        last_set = tier["last_set"]
        if last_set is not None and (type(last_set) is not int or last_set <= previous_last_set):
            raise ValueError("数量阶梯边界必须严格递增")
        if index < len(value) - 1 and last_set is None:
            raise ValueError("仅最后一个数量阶梯可以没有上限")
        if index == len(value) - 1 and last_set is not None:
            raise ValueError("最后一个数量阶梯必须覆盖剩余数量")
        factor = Decimal(_normalize_factor(tier["factor"], "数量阶梯系数"))
        if factor > previous_factor:
            raise ValueError("数量阶梯系数不能随数量增加而上升")
        tiers.append({"last_set": last_set, "factor": _decimal_text(factor)})
        if last_set is not None:
            previous_last_set = last_set
        previous_factor = factor
    return tiers


def _normalize_specification_factors(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(SPECIFICATION_FACTORS):
        raise ValueError("规格系数必须覆盖标准配件类别")

    result = {}
    for category, fields in SPECIFICATION_FACTORS.items():
        submitted_fields = value[category]
        if not isinstance(submitted_fields, dict) or set(submitted_fields) != set(fields):
            raise ValueError(f"{category}规格系数包含未知或缺失字段")
        normalized_fields = {}
        for field, allowed_values in fields.items():
            submitted_values = submitted_fields[field]
            if not isinstance(submitted_values, dict) or not submitted_values:
                raise ValueError(f"{category}.{field}规格系数不能为空")
            if set(submitted_values) != set(allowed_values):
                raise ValueError(f"{category}.{field}规格系数必须保留全部已知选项")
            normalized_fields[field] = {
                option: _normalize_factor(factor, f"{category}.{field}.{option}")
                for option, factor in sorted(submitted_values.items())
            }
        result[category] = normalized_fields
    return result


def _normalize_assumed_specifications(value: Any) -> dict[str, dict[str, str]]:
    if not isinstance(value, dict):
        raise ValueError("报价假设必须是对象")
    result = {}
    allowed_assumptions = {"card": {"finish"}, "wooden_piece": {"color"}}
    for category, fields in value.items():
        if category not in allowed_assumptions or not isinstance(fields, dict):
            raise ValueError("报价假设配件类别无效")
        normalized_fields = {}
        for field, assumption in fields.items():
            if (
                field not in allowed_assumptions[category]
                or not isinstance(assumption, str)
                or not assumption.strip()
            ):
                raise ValueError("报价假设只能用于非阻塞字段且必须有值")
            normalized_fields[field] = assumption.strip()
        result[category] = normalized_fields
    return result


def _normalize_factor(value: Any, label: str) -> str:
    if isinstance(value, bool):
        raise ValueError(f"{label}必须是正数")
    try:
        factor = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"{label}必须是正数") from error
    if not factor.is_finite() or factor <= 0:
        raise ValueError(f"{label}必须是正数")
    return _decimal_text(factor)
