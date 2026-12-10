from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from ..artifact_cache import download_bytes, local_artifact
from ..config import Settings
from ..errors import ToolFailure
from ..http_io import upload_bytes
from ..json_codec import canonical_json_bytes
from ..ontology.parse import parse_approved_ontology
from ..ontology.models import OntologyDocument
from . import ValidateCalculatorSpecResult
from .dataset import materialize, samples, sensitivity
from .formula import Formula, FormulaError, parse_formula
from .spec import CalculatorSpec, canonical_spec, parse_spec

NUMERIC_TYPES = {"number", "integer"}


def _formula(spec: CalculatorSpec) -> Formula:
    try:
        formula = parse_formula(spec.formula)
    except FormulaError as exc:
        raise ToolFailure(exc.code, str(exc)) from None
    input_ids = {item.id for item in spec.inputs}
    unknown = sorted(formula.identifiers - input_ids)
    unused = sorted(input_ids - formula.identifiers)
    if unknown or unused:
        raise ToolFailure(
            "CALCULATOR_FORMULA_INVALID",
            f"Formula identifiers must equal the input ids (unknown={unknown}, unused={unused})",
        )
    return formula


def _check_bindings(spec: CalculatorSpec, ontology: OntologyDocument) -> None:
    types = {item.id: item for item in ontology.observation_types}
    for item in spec.collection_inputs():
        binding = item.binding
        observation_type = types.get(binding.observation_type)
        if observation_type is None:
            raise ToolFailure(
                "CALCULATOR_BINDING_UNKNOWN",
                f"Input {item.id}: observation type {binding.observation_type} is not in the ontology",
            )
        if observation_type.value_type not in NUMERIC_TYPES or (
            observation_type.unit_required and item.unit is None
        ):
            raise ToolFailure(
                "CALCULATOR_BINDING_TYPE_INVALID",
                f"Input {item.id}: {binding.observation_type} must be numeric with a unit",
            )
        if (
            binding.subject_type is not None
            and binding.subject_type != observation_type.subject_type
        ):
            raise ToolFailure(
                "CALCULATOR_BINDING_SUBJECT_INVALID",
                f"Input {item.id}: subject type must be {observation_type.subject_type}",
            )
        known = {prop.id for prop in observation_type.condition_properties}
        unknown = sorted(set(binding.condition_filters) - known)
        if unknown:
            raise ToolFailure(
                "CALCULATOR_BINDING_CONDITION_UNKNOWN",
                f"Input {item.id}: unknown conditions {unknown}",
            )


def _bundle(
    spec: CalculatorSpec,
    dataset: dict[str, Any],
    ontology_sha256: str,
    collection_sha256: str,
) -> bytes:
    document = {
        "schema_version": 1,
        "kind": "calculator",
        "calculator_id": spec.calculator_id,
        "spec": canonical_spec(spec),
        "dataset": dataset,
        "ontology_sha256": ontology_sha256,
        "collection_sha256": collection_sha256,
    }
    return canonical_json_bytes(document)


async def validate_calculator_spec_impl(
    collection_url: str,
    expected_collection_sha256: str,
    ontology_url: str,
    expected_ontology_sha256: str,
    spec: object,
    upload_url: str,
) -> ValidateCalculatorSpecResult:
    parsed = parse_spec(spec)
    formula = _formula(parsed)
    settings = Settings.from_env()
    ontology_bytes = await download_bytes(
        ontology_url,
        max_bytes=settings.max_download_bytes,
        expected_sha256=expected_ontology_sha256,
    )
    async with local_artifact(
        collection_url,
        max_bytes=settings.max_download_bytes,
        expected_sha256=expected_collection_sha256,
    ) as collection:
        ontology_sha256 = hashlib.sha256(ontology_bytes).hexdigest()
        collection_sha256 = collection.sha256
        if (
            parsed.ontology_sha256 != ontology_sha256
            or parsed.collection_sha256 != collection_sha256
        ):
            raise ToolFailure(
                "CALCULATOR_PIN_MISMATCH",
                "spec.ontology_sha256/collection_sha256 must equal the downloaded artifacts",
            )
        _check_bindings(parsed, parse_approved_ontology(ontology_bytes))
        inputs = await asyncio.to_thread(materialize, collection.path, parsed, settings)
    sampled = samples(formula, parsed, inputs)
    dataset = {
        "inputs": inputs,
        "samples": sampled,
        "sensitivity": sensitivity(formula, parsed, sampled[0]),
    }
    payload = _bundle(parsed, dataset, ontology_sha256, collection_sha256)
    upload = await upload_bytes(upload_url, payload, content_type="application/json")
    return ValidateCalculatorSpecResult(
        schema_version=1,
        calculator_id=parsed.calculator_id,
        ontology_sha256=ontology_sha256,
        collection_sha256=collection_sha256,
        row_counts={key: value["row_count"] for key, value in inputs.items()},
        sample_count=len(sampled),
        sha256=upload.sha256,
        size_bytes=upload.size_bytes,
    )
