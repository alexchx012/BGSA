from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints


PositiveInteger = Annotated[StrictInt, Field(gt=0)]
NonBlankText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Category = Literal["card", "die", "wooden_piece", "game_board", "box", "rulebook"]
QuantityUnit = Literal["piece", "dozen"]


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


SPECIFICATION_SCHEMAS = {
    "card": CardSpecifications,
    "die": DieSpecifications,
    "wooden_piece": WoodenPieceSpecifications,
    "game_board": GameBoardSpecifications,
    "box": BoxSpecifications,
    "rulebook": RulebookSpecifications,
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


class ComponentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: PositiveInteger
    name: NonBlankText | None = None
    quantity_per_set: PositiveInteger | None = None
    quantity_unit: QuantityUnit | None = None
    specifications: dict[str, object] | None = None
    unpriced_attributes: dict[str, NonBlankText] | None = None


class ProductionSetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: PositiveInteger
    production_set_count: PositiveInteger


def normalized_component(payload: ComponentInput, production_set_count: int) -> dict:
    schema = SPECIFICATION_SCHEMAS[payload.category]
    specifications = schema.model_validate(payload.specifications).model_dump(exclude_none=True)
    quantity_per_set = payload.quantity_per_set * (12 if payload.quantity_unit == "dozen" else 1)
    return {
        "category": payload.category,
        "name": payload.name,
        "quantity_per_set": quantity_per_set,
        "quantity_unit": "piece",
        "specifications": specifications,
        "unpriced_attributes": payload.unpriced_attributes,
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
        updated["quantity_per_set"] = quantity * (12 if unit == "dozen" else 1)
        updated["quantity_unit"] = "piece"
    updated["total_quantity"] = production_set_count * updated["quantity_per_set"]
    return updated
