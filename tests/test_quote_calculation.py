import pytest

from bgsa.server.quotes import calculate_quote, quote_blockers


def test_all_six_standard_categories_have_quoteable_required_fields():
    items = [
        _component("card", "Characters", {"size": "standard", "material": "linen"}),
        _component("die", "D6", {"face_count": 6, "size": "16 mm", "material": "plastic"}),
        _component("wooden_piece", "Meeple", {"shape": "meeple", "size": "medium"}),
        _component(
            "game_board",
            "Main board",
            {"size": "large", "thickness": "2 mm", "fold_type": "four-panel"},
        ),
        _component("box", "Box", {"size": "large", "box_type": "magnetic", "material": "rigid"}),
        _component("rulebook", "Rules", {"size": "A5", "page_count": 32, "binding": "perfect"}),
    ]

    quote = calculate_quote({"production_set_count": 1000, "items": items})

    assert quote_blockers({"production_set_count": 1000, "items": items}) == []
    assert quote["currency"] == "CNY"
    assert quote["rule_version"] == "simulated-v1"
    assert len(quote["line_items"]) == 6
    assert quote["total_fen"] == sum(item["line_total_fen"] for item in quote["line_items"])
    assert quote["total_fen"] > quote["per_set_fen"]


def test_missing_blocking_fields_are_reported_but_nonblocking_defaults_are_assumed():
    bom = {
        "production_set_count": 1200,
        "items": [_component("card", "Character deck", {})],
    }

    blockers = quote_blockers(bom)
    assert [(item["field"], item["label"]) for item in blockers] == [
        ("size", "尺寸"),
        ("material", "材质"),
    ]
    with pytest.raises(ValueError, match="报价阻塞字段"):
        calculate_quote(bom)

    bom["items"][0]["specifications"] = {"size": "standard", "material": "linen"}
    quote = calculate_quote(bom)

    assert quote["line_items"][0]["specifications_used"]["finish"] == "matte"
    assert quote["line_items"][0]["assumptions"] == [
        {
            "field": "finish",
            "value": "matte",
            "reason": "非阻塞规格缺失，采用报价规则默认值",
        }
    ]


def test_increasing_production_sets_never_reduces_batch_total_and_can_lower_average_price():
    item = _component("card", "Character deck", {"size": "standard", "material": "paper"})
    quotes = [
        calculate_quote({"production_set_count": count, "items": [item]})
        for count in (999, 1000, 1999, 2000, 5000)
    ]

    assert [quote["total_fen"] for quote in quotes] == sorted(
        quote["total_fen"] for quote in quotes
    )
    assert quotes[2]["per_set_fen"] < quotes[1]["per_set_fen"]
    assert quotes[4]["per_set_fen"] < quotes[3]["per_set_fen"]


def test_unmapped_fixed_specification_value_is_visible_as_a_pricing_assumption():
    item = _component(
        "card",
        "Custom card size",
        {"size": "oversized custom", "material": "linen", "finish": "matte"},
    )

    line = calculate_quote({"production_set_count": 1, "items": [item]})["line_items"][0]

    assert line["specification_factor"] == "1.15"
    assert line["assumptions"][0] == {
        "field": "size",
        "value": "oversized custom",
        "reason": "该规格值暂无单独系数，按基础系数 1.00 估算",
    }


def test_equivalent_metric_size_notation_does_not_change_the_die_quote():
    line_items = []
    for size in ("12 mm", "12mm", "12.0mm", "1.2 cm"):
        item = _component("die", "D6", {"face_count": 6, "size": size, "material": "plastic"})
        quote = calculate_quote({"production_set_count": 1000, "items": [item]})
        line_items.append(quote["line_items"][0])

    assert {line["specification_factor"] for line in line_items} == {"0.85"}
    assert len({line["line_total_fen"] for line in line_items}) == 1
    assert [line["specifications_used"]["size"] for line in line_items] == [
        "12 mm",
        "12mm",
        "12.0mm",
        "1.2 cm",
    ]
    assert all(line["assumptions"] == [] for line in line_items)


def _component(category: str, name: str, specifications: dict) -> dict:
    return {
        "entry_id": f"{category}-entry",
        "category": category,
        "name": name,
        "quantity_per_set": 1,
        "quantity_unit": "piece",
        "specifications": specifications,
        "unpriced_attributes": {},
    }
