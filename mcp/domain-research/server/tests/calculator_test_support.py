from __future__ import annotations

import copy
import hashlib
import sqlite3
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from collection_merge_test_support import build_from, validated_batch
from document_test_support import build_single_document
from knowledge_test_support import ontology_fixture

from app.calculators.validate import validate_calculator_spec_impl
from app.errors import ToolFailure
from app.ontology.validation import validate_ontology_impl

URLS = (
    "https://objects.test/collection",
    "https://objects.test/ontology",
    "https://objects.test/calculator-upload",
)

IFT_BINDING = {
    "observation_type": "interfacial_tension",
    "subject_type": "recipe",
    "condition_filters": {"interfacial_tension.temperature_c": {"required": True}},
    "select": "user_picks_row",
}
SPEC = {
    "schema_version": 1,
    "calculator_id": "capillary_number",
    "title": "Капиллярное число",
    "purpose": "Оценка мобилизации остаточной нефти по IFT из коллекции.",
    "inputs": [
        {
            "id": "ift",
            "label": "Межфазное натяжение",
            "unit": "mN/m",
            "source": "collection",
            "binding": IFT_BINDING,
        },
        {
            "id": "velocity",
            "label": "Скорость фильтрации",
            "unit": "m/s",
            "source": "user",
            "default": 1e-6,
            "range": [1e-8, 1e-4],
        },
        {
            "id": "viscosity",
            "label": "Вязкость",
            "unit": "mPa·s",
            "source": "user",
            "default": 1.0,
            "range": [0.1, 100],
        },
    ],
    "formula": "viscosity * velocity / (ift / 1000)",
    "outputs": [
        {"id": "nc", "label": "Капиллярное число", "unit": "1", "format": "scientific"}
    ],
    "thresholds": [
        {
            "output": "nc",
            "compare": ">=",
            "value": 1e-5,
            "label": "порог мобилизации",
            "source": "assumption",
        }
    ],
    "validity": ["интерполяция только внутри наблюдённого диапазона"],
    "assumptions": ["вязкость воды при пластовой температуре"],
    "ontology_sha256": "a" * 64,
    "collection_sha256": "b" * 64,
}


def spec_fixture(**overrides: Any) -> dict[str, Any]:
    value = copy.deepcopy(SPEC)
    value.update(overrides)
    return value


TEXT = (
    b"Sample A shows 12.4 mN/m at 75 C and 8.2 mN/m at 25 C; "
    b"Sample B shows 9.1 mN/m at 75 C."
)


def _entity(fragment_id: str, node_id: str, name: str) -> dict[str, Any]:
    return {
        "kind": "entity",
        "id": node_id,
        "type_id": "recipe",
        "properties": {"recipe.name": name},
        "evidence": {"source_id": "source", "fragment_id": fragment_id, "text": name},
    }


def _observation(
    fragment_id: str,
    observation_id: str,
    subject: str,
    value: float,
    unit: str,
    conditions: dict[str, Any],
    quote: str,
) -> dict[str, Any]:
    return {
        "kind": "observation",
        "id": observation_id,
        "type_id": "interfacial_tension",
        "subject_entity_id": subject,
        "subject_type_id": "recipe",
        "value": value,
        "unit": unit,
        "conditions": conditions,
        "evidence": {"source_id": "source", "fragment_id": fragment_id, "text": quote},
    }


def facts_fixture(fragment_id: str) -> list[dict[str, Any]]:
    return [
        _entity(fragment_id, "recipe:a", "Sample A"),
        _entity(fragment_id, "recipe:b", "Sample B"),
        _observation(
            fragment_id,
            "observation:a-75",
            "recipe:a",
            12.4,
            "mN/m",
            {"interfacial_tension.temperature_c": 75},
            "12.4 mN/m at 75 C",
        ),
        _observation(
            fragment_id,
            "observation:a-25",
            "recipe:a",
            8.2,
            "mN/m",
            {"interfacial_tension.temperature_c": 25},
            "8.2 mN/m at 25 C",
        ),
        _observation(
            fragment_id,
            "observation:b-75",
            "recipe:b",
            9.1,
            "mN/m",
            {"interfacial_tension.temperature_c": 75},
            "9.1 mN/m at 75 C",
        ),
        _observation(
            fragment_id,
            "observation:b-dyn",
            "recipe:b",
            0.0091,
            "N/m",
            {"interfacial_tension.temperature_c": 75},
            "9.1 mN/m at 75 C",
        ),
        _observation(
            fragment_id,
            "observation:b-nocond",
            "recipe:b",
            7.5,
            "mN/m",
            {},
            "Sample B",
        ),
    ]


def facts_with_early_bad_row(fragment_id: str) -> list[dict[str, Any]]:
    return facts_fixture(fragment_id) + [
        _observation(
            fragment_id,
            "observation:a-00-baddyn",
            "recipe:a",
            5.0,
            "N/m",
            {"interfacial_tension.temperature_c": 75},
            "9.1 mN/m at 75 C",
        ),
    ]


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _fragment_id(index_bytes: bytes) -> str:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "index.sqlite3"
        path.write_bytes(index_bytes)
        connection = sqlite3.connect(path)
        try:
            return connection.execute("SELECT fragment_id FROM fragments").fetchone()[0]
        finally:
            connection.close()


async def calculator_artifacts(
    httpx_mock,
    facts_builder: Callable[[str], list[dict[str, Any]]] | None = None,
    ontology: dict[str, Any] | None = None,
) -> tuple[bytes, bytes]:
    index_bytes = await build_single_document(
        httpx_mock, TEXT, content_type="text/plain", filename="source.txt"
    )
    httpx_mock.add_response(method="PUT", url="https://objects.test/ontology-upload")
    await validate_ontology_impl(
        ontology or ontology_fixture(), "https://objects.test/ontology-upload"
    )
    ontology_bytes = httpx_mock.get_requests()[-1].content
    fragment_id = _fragment_id(index_bytes)
    facts = (facts_builder or facts_fixture)(fragment_id)
    batch = await validated_batch(httpx_mock, index_bytes, ontology_bytes, facts)
    _, collection_bytes = await build_from(
        httpx_mock,
        index_bytes,
        ontology_bytes,
        [batch],
        "https://objects.test/collection-upload",
    )
    return ontology_bytes, collection_bytes


def mutate_value_json(
    collection_bytes: bytes, observation_id: str, value_json: str
) -> bytes:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "collection.sqlite3"
        path.write_bytes(collection_bytes)
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "UPDATE observations SET value_json = ? WHERE observation_id = ?",
                (value_json, observation_id),
            )
            connection.commit()
        finally:
            connection.close()
        return path.read_bytes()


def stage(httpx_mock, ontology_bytes: bytes, collection_bytes: bytes) -> None:
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(
        url="https://objects.test/collection", content=collection_bytes
    )
    httpx_mock.add_response(method="PUT", url="https://objects.test/calculator-upload")


def pinned_spec(
    ontology_bytes: bytes, collection_bytes: bytes, **overrides: Any
) -> dict[str, Any]:
    return spec_fixture(
        **{
            "ontology_sha256": _sha(ontology_bytes),
            "collection_sha256": _sha(collection_bytes),
            **overrides,
        }
    )


async def run_validate(httpx_mock, ontology_bytes, collection_bytes, spec):
    stage(httpx_mock, ontology_bytes, collection_bytes)
    return await validate_calculator_spec_impl(
        URLS[0],
        hashlib.sha256(collection_bytes).hexdigest(),
        URLS[1],
        hashlib.sha256(ontology_bytes).hexdigest(),
        spec,
        URLS[2],
    )


async def fails_validate(httpx_mock, ontology_bytes, collection_bytes, spec, code):
    before = len(httpx_mock.get_requests())
    with pytest.raises(ToolFailure) as info:
        await run_validate(httpx_mock, ontology_bytes, collection_bytes, spec)
    assert info.value.code == code
    since = httpx_mock.get_requests()[before:]
    assert not [
        r for r in since if r.method == "PUT" and r.url.path == "/calculator-upload"
    ]
    return info.value
