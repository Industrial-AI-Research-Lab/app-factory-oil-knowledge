from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from ..errors import ToolFailure
from ..ontology.models import StrictModel, _validated_text


def _finite_number(value: float) -> int | float:
    try:
        as_float = float(value)
    except OverflowError:
        raise ValueError("number must be finite and representable as a float") from None
    if not math.isfinite(as_float):
        raise ValueError("number must be finite and representable as a float")
    return value


Number = Annotated[int | float, AfterValidator(_finite_number)]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
ASSUMPTION = "assumption"


class ConditionFilter(StrictModel):
    required: bool


class Binding(StrictModel):
    normalized_string_fields = frozenset({"observation_type", "subject_type"})

    observation_type: str
    subject_type: str | None = None
    condition_filters: dict[str, ConditionFilter] = Field(default_factory=dict)
    select: Literal["user_picks_row"]

    @field_validator("condition_filters")
    @classmethod
    def validate_condition_filter_keys(
        cls, value: dict[str, ConditionFilter]
    ) -> dict[str, ConditionFilter]:
        for key in value:
            _validated_text(key)
        return value


class CalculatorInput(StrictModel):
    verbatim_string_fields = frozenset({"unit"})

    id: Identifier
    label: str
    unit: str | None
    source: Literal["collection", "user"]
    binding: Binding | None = None
    default: Number | None = None
    range: list[Number] | None = None

    @model_validator(mode="after")
    def check_source_shape(self) -> CalculatorInput:
        if self.unit is not None and not self.unit.strip():
            raise ValueError("unit must be non-empty or null")
        if self.source == "collection":
            if (
                self.binding is None
                or self.default is not None
                or self.range is not None
            ):
                raise ValueError(
                    "collection inputs need a binding and no default/range"
                )
            return self
        if self.binding is not None or self.default is None or self.range is None:
            raise ValueError("user inputs need default and range and no binding")
        if len(self.range) != 2 or not self.range[0] < self.range[1]:
            raise ValueError("range must be [low, high] with low < high")
        if not self.range[0] <= self.default <= self.range[1]:
            raise ValueError("default must lie inside range")
        return self


class CalculatorOutput(StrictModel):
    id: Identifier
    label: str
    unit: str
    format: Literal["fixed", "scientific"]


class Threshold(StrictModel):
    output: Identifier
    compare: Literal["<", "<=", ">", ">="]
    value: Number
    label: str
    source: str


class CalculatorSpec(StrictModel):
    normalized_string_fields = frozenset({"calculator_id"})

    schema_version: Literal[1]
    calculator_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
    title: str
    purpose: str
    inputs: list[CalculatorInput] = Field(min_length=1, max_length=12)
    formula: str = Field(min_length=1, max_length=2000)
    outputs: list[CalculatorOutput] = Field(min_length=1, max_length=1)
    thresholds: list[Threshold] = Field(default_factory=list, max_length=8)
    validity: list[str] = Field(default_factory=list, max_length=12)
    assumptions: list[str] = Field(default_factory=list, max_length=12)
    ontology_sha256: Sha256
    collection_sha256: Sha256

    @field_validator("validity", "assumptions")
    @classmethod
    def validate_list_items(cls, values: list[str]) -> list[str]:
        return [_validated_text(value) for value in values]

    @model_validator(mode="after")
    def check_identifiers(self) -> CalculatorSpec:
        input_ids = [item.id for item in self.inputs]
        output_ids = [item.id for item in self.outputs]
        if len(set(input_ids)) != len(input_ids) or set(input_ids) & set(output_ids):
            raise ValueError("input and output ids must be unique and disjoint")
        if not any(item.source == "collection" for item in self.inputs):
            raise ValueError("at least one input must come from the collection")
        for threshold in self.thresholds:
            if threshold.output not in output_ids:
                raise ValueError(f"threshold names unknown output {threshold.output}")
        return self

    def user_inputs(self) -> list[CalculatorInput]:
        return [item for item in self.inputs if item.source == "user"]

    def collection_inputs(self) -> list[CalculatorInput]:
        return [item for item in self.inputs if item.source == "collection"]


def parse_spec(value: object) -> CalculatorSpec:
    if not isinstance(value, dict):
        raise ToolFailure("CALCULATOR_SPEC_INVALID", "spec must be a JSON object")
    try:
        return CalculatorSpec.model_validate(value)
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first["loc"]) or "spec"
        raise ToolFailure(
            "CALCULATOR_SPEC_INVALID", f"{location}: {first['msg']}"
        ) from None


def canonical_spec(spec: CalculatorSpec) -> dict[str, Any]:
    return spec.model_dump(mode="json")
