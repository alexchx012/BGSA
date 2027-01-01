from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints


PositiveInteger = Annotated[StrictInt, Field(gt=0)]
NonBlankText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Category = Literal["card", "die", "wooden_piece", "game_board", "box", "rulebook", "other"]
QuantityUnit = NonBlankText
CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
PositiveUnitPrice = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]


class CardSpecifications(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: NonBlankText | None = None
    material: NonBlankText | None = None
    finish: NonBlankText | None = None


class DieSpecifications(BaseModel):
    model_config = ConfigDict(extra="forbid")

    face_count: PositiveInteger | None = None
    size: NonBlankText | None = None
    material: NonBlankText | None = None


class WoodenPieceSpecifications(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shape: NonBlankText | None = None
    size: NonBlankText | None = None
    color: NonBlankText | None = None


class GameBoardSpecifications(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: NonBlankText | None = None
    thickness: NonBlankText | None = None
    fold_type: NonBlankText | None = None


class BoxSpecifications(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: NonBlankText | None = None
    box_type: NonBlankText | None = None
    material: NonBlankText | None = None


class RulebookSpecifications(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: NonBlankText | None = None
    page_count: PositiveInteger | None = None
    binding: NonBlankText | None = None


class OtherSpecifications(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: NonBlankText | None = None
    description: NonBlankText | None = None


class CustomerUnitPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: PositiveUnitPrice
    currency: CurrencyCode
    unit: NonBlankText


SPECIFICATION_SCHEMAS = {
    "card": CardSpecifications,
    "die": DieSpecifications,
    "wooden_piece": WoodenPieceSpecifications,
    "game_board": GameBoardSpecifications,
    "box": BoxSpecifications,
    "rulebook": RulebookSpecifications,
    "other": OtherSpecifications,
}


class ComponentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: PositiveInteger
    category: Category
    name: NonBlankText
    quantity_per_set: PositiveInteger
    quantity_unit: QuantityUnit = "piece"
    specifications: dict[str, object] = Field(default_factory=dict)
    unpriced_attributes: dict[str, NonBlankText] = Field(default_factory=dict)
    customer_unit_price: CustomerUnitPrice | None = None
    excluded_from_quote: bool = False


class ComponentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: PositiveInteger
    name: NonBlankText | None = None
    quantity_per_set: PositiveInteger | None = None
    quantity_unit: QuantityUnit | None = None
    specifications: dict[str, object] | None = None
    unpriced_attributes: dict[str, NonBlankText] | None = None
    customer_unit_price: CustomerUnitPrice | None = None
    excluded_from_quote: bool | None = None


class ProductionSetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: PositiveInteger
    production_set_count: PositiveInteger


def normalized_component(payload: ComponentInput, production_set_count: int) -> dict:
    schema = SPECIFICATION_SCHEMAS[payload.category]
    specifications = schema.model_validate(payload.specifications).model_dump(exclude_none=True)
    quantity_per_set, quantity_unit = _normalized_quantity(
        payload.category, payload.quantity_per_set, payload.quantity_unit
    )
    _validate_excluded_from_quote(payload.category, payload.excluded_from_quote)
    return {
        "category": payload.category,
        "name": payload.name,
        "quantity_per_set": quantity_per_set,
        "quantity_unit": quantity_unit,
        "specifications": specifications,
        "unpriced_attributes": payload.unpriced_attributes,
        "customer_unit_price": _normalized_customer_unit_price(payload.customer_unit_price),
        "excluded_from_quote": payload.excluded_from_quote,
        "total_quantity": production_set_count * quantity_per_set,
    }


def normalized_component_patch(entry: dict, changes: dict, production_set_count: int) -> dict:
    updated = {**entry, **changes}
    if "specifications" in changes:
        schema = SPECIFICATION_SCHEMAS[entry["category"]]
        specifications = {**entry["specifications"], **changes["specifications"]}
        updated["specifications"] = schema.model_validate(specifications).model_dump(
            exclude_none=True
        )
    if "quantity_per_set" in changes or "quantity_unit" in changes:
        unit = changes.get("quantity_unit", entry["quantity_unit"])
        quantity = changes.get("quantity_per_set", entry["quantity_per_set"])
        updated["quantity_per_set"], updated["quantity_unit"] = _normalized_quantity(
            entry["category"], quantity, unit
        )
    if "customer_unit_price" in changes:
        updated["customer_unit_price"] = _normalized_customer_unit_price(
            changes["customer_unit_price"]
        )
    _validate_excluded_from_quote(
        entry["category"], updated.get("excluded_from_quote", False)
    )
    updated["total_quantity"] = production_set_count * updated["quantity_per_set"]
    return updated


def _validate_excluded_from_quote(category: str, excluded: bool | None) -> None:
    if category != "other" and excluded:
        raise ValueError("只有其他配件可以明确排除于报价")


def _normalized_quantity(category: str, quantity: int, unit: str) -> tuple[int, str]:
    if unit == "dozen":
        return quantity * 12, "piece"
    if category != "other" and unit != "piece":
        raise ValueError("六类标准配件的数量单位须为个或打")
    return quantity, unit


def _normalized_customer_unit_price(price: CustomerUnitPrice | dict | None) -> dict | None:
    if price is None:
        return None
    validated = CustomerUnitPrice.model_validate(price)
    return {**validated.model_dump(mode="json"), "source": "customer"}
