from copy import deepcopy
from typing import Any

from bgsa.server.quotes import (
    SPECIFICATION_FACTORS,
    _calculate_quote_with_normalized_rules,
    normalize_quote_rules,
    quote_blockers,
)


OPTION_LEVELS = {
    "economy": "经济型",
    "standard": "标准型",
    "premium": "精品型",
}

FIELD_LABELS = {
    "size": "尺寸",
    "material": "材质",
    "finish": "表面工艺",
    "face_count": "面数",
    "shape": "形状",
    "color": "颜色",
    "thickness": "厚度",
    "fold_type": "折叠方式",
    "box_type": "盒型",
    "binding": "装订方式",
}


def build_quote_options(
    bom: dict[str, Any],
    rules: dict[str, Any],
    rule_version: str,
    hard_constraints: dict[str, dict[str, Any]] | None = None,
    budget_total_fen: int | None = None,
) -> dict[str, Any]:
    normalized_rules = normalize_quote_rules(rules)
    constraints = validate_hard_constraints(bom, hard_constraints or {})
    blockers = quote_blockers(bom)
    if blockers:
        return {"blocking_fields": blockers, "options": []}

    options = []
    for level in OPTION_LEVELS:
        candidate_bom = deepcopy(bom)
        changes = []
        if level != "standard":
            changes = _apply_level(
                candidate_bom,
                level,
                normalized_rules["specification_factors"],
                constraints,
            )

        quote = _calculate_quote_with_normalized_rules(
            candidate_bom, normalized_rules, rule_version
        )
        options.append(
            _quote_option(
                level,
                quote,
                changes,
                budget_total_fen,
                candidate_bom,
            )
        )

    standard_total = next(
        option["total_fen"] for option in options if option["level"] == "standard"
    )
    for option in options:
        difference = option["total_fen"] - standard_total
        option["difference_from_standard_fen"] = difference
        option["difference_reason"] = _difference_reason(difference, option["changes"])

    return {"blocking_fields": [], "options": options}


def validate_hard_constraints(
    bom: dict[str, Any], hard_constraints: dict[str, dict[str, Any]]
) -> dict[str, set[str]]:
    if not isinstance(hard_constraints, dict):
        raise ValueError("硬性要求必须是配件条目标识与字段的映射")

    items = {item["entry_id"]: item for item in bom.get("items", [])}
    validated = {}
    for entry_id, fields in hard_constraints.items():
        item = items.get(entry_id)
        if item is None or not isinstance(fields, dict):
            raise ValueError("硬性要求指向了不存在的配件或无效字段")
        specifications = item.get("specifications", {})
        if any(
            field not in specifications
            or value is None
            or specifications[field] != value
            for field, value in fields.items()
        ):
            raise ValueError("硬性要求必须与当前配件规格一致")
        validated[entry_id] = set(fields)
    return validated


def _apply_level(
    bom: dict[str, Any],
    level: str,
    factors: dict[str, dict[str, dict[str, str]]],
    hard_constraints: dict[str, set[str]],
) -> list[dict[str, str]]:
    changes = []
    for item in bom["items"]:
        category = item.get("category")
        if category not in SPECIFICATION_FACTORS:
            continue
        specifications = item.get("specifications", {})
        for field, choices in factors.get(category, {}).items():
            if field in hard_constraints.get(item["entry_id"], set()):
                continue
            current_value = specifications.get(field)
            if current_value is None:
                continue
            current_key = str(current_value).strip().lower()
            if current_key not in choices:
                continue
            target_value = _target_value(choices, level)
            if target_value == current_key:
                continue
            original_value = current_value
            normalized_value = _preserve_value_type(current_value, target_value)
            specifications[field] = normalized_value
            changes.append(
                {
                    "entry_id": item["entry_id"],
                    "component_name": item.get("name", "未命名配件"),
                    "field": field,
                    "field_label": FIELD_LABELS.get(field, field),
                    "from": str(original_value),
                    "to": str(normalized_value),
                    "reason": _field_reason(level, field, target_value, choices),
                }
            )
    return changes


def _target_value(choices: dict[str, str], level: str) -> str:
    ranked_choices = sorted(choices.items(), key=lambda choice: (float(choice[1]), choice[0]))
    return ranked_choices[0 if level == "economy" else -1][0]


def _preserve_value_type(current_value: Any, target_value: str) -> Any:
    if isinstance(current_value, int) and target_value.isdigit():
        return int(target_value)
    return target_value


def _field_reason(
    level: str, field: str, target_value: str, choices: dict[str, str]
) -> str:
    direction = "较低" if level == "economy" else "较高"
    factor = choices[target_value]
    return f"{FIELD_LABELS.get(field, field)}改为 {target_value}，当前规则系数为 {factor}，属于{direction}计价规格"


def _quote_option(
    level: str,
    quote: dict[str, Any],
    changes: list[dict[str, str]],
    budget_total_fen: int | None,
    candidate_bom: dict[str, Any],
) -> dict[str, Any]:
    total_fen = quote["total_fen"]
    budget_conflict = budget_total_fen is not None and total_fen > budget_total_fen
    return {
        "level": level,
        "label": OPTION_LEVELS[level],
        "total_fen": total_fen,
        "per_set_fen": quote["per_set_fen"],
        "rule_version": quote["rule_version"],
        "scope": quote["scope"],
        "is_partial": quote["is_partial"],
        "excluded_items": quote["excluded_items"],
        "line_items": quote["line_items"],
        "changes": changes,
        "budget_total_fen": budget_total_fen,
        "budget_conflict": budget_conflict,
        "budget_message": (
            f"超出预算 {_format_money(total_fen - budget_total_fen)}"
            if budget_conflict
            else None
        ),
        "quote": quote,
        "candidate_bom": candidate_bom,
    }


def _difference_reason(difference_fen: int, changes: list[dict[str, str]]) -> str:
    if difference_fen == 0:
        return "与标准型总价相同，未改动受规则支持的规格字段"
    direction = "增加" if difference_fen > 0 else "减少"
    reason = "、".join(
        f"{change['component_name']}{change['field_label']} {change['from']}→{change['to']}"
        for change in changes
    )
    return f"较标准型{direction} {_format_money(abs(difference_fen))}，原因是{reason}"


def _format_money(amount_fen: int) -> str:
    return f"¥{amount_fen // 100:,}.{amount_fen % 100:02d}"
