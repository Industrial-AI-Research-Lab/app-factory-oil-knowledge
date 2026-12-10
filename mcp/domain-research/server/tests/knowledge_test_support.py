from __future__ import annotations

import hashlib
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from app.ontology.validation import validate_ontology_impl
from document_test_support import build_single_document


def ontology_fixture() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "ontology_id": "surfactant-knowledge",
        "version": "1.0.0",
        "base_version": None,
        "entity_types": [
            {
                "id": "recipe",
                "label": "Recipe",
                "properties": [
                    {
                        "id": "recipe.name",
                        "label": "Name",
                        "value_type": "string",
                        "required": True,
                    }
                ],
            },
            {
                "id": "component",
                "label": "Component",
                "properties": [
                    {
                        "id": "component.name",
                        "label": "Name",
                        "value_type": "string",
                        "required": True,
                    }
                ],
            },
        ],
        "relation_types": [
            {
                "id": "contains_component",
                "label": "Contains component",
                "source_type": "recipe",
                "target_type": "component",
            }
        ],
        "observation_types": [
            {
                "id": "interfacial_tension",
                "label": "Interfacial tension",
                "subject_type": "recipe",
                "value_type": "number",
                "unit_required": True,
                "condition_properties": [
                    {
                        "id": "interfacial_tension.temperature_c",
                        "label": "Temperature",
                        "value_type": "number",
                        "required": False,
                    }
                ],
            }
        ],
        "coverage": [
            {
                "question_id": "compare-recipes",
                "schema_element_ids": [
                    "recipe",
                    "interfacial_tension",
                    "interfacial_tension.temperature_c",
                ],
            }
        ],
    }


def read_single_fragment(index_bytes: bytes) -> tuple[str, str]:
    """(fragment_id, text) of the only fragment in an index built from one document."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "index.sqlite3"
        path.write_bytes(index_bytes)
        connection = sqlite3.connect(path)
        try:
            return connection.execute(
                "SELECT fragment_id, text FROM fragments"
            ).fetchone()
        finally:
            connection.close()


async def indexed_fragment(
    httpx_mock,
    payload: bytes = b"Sample A contains Component A at 12.4 mN/m and 75 C.",
) -> tuple[bytes, str, str]:
    index_bytes = await build_single_document(
        httpx_mock,
        payload,
        content_type="text/plain",
        filename="source.txt",
    )
    fragment_id, text = read_single_fragment(index_bytes)
    return index_bytes, fragment_id, text


async def approved_inputs(
    httpx_mock, *, serve: bool = False
) -> tuple[bytes, bytes, str, str]:
    """An indexed one-fragment document and the validated ontology bytes.

    ``serve`` registers the GET responses for both artifacts at the URLs the fact
    tests use; without it the test registers exactly the downloads it expects."""
    index_bytes, fragment_id, fragment_text = await indexed_fragment(httpx_mock)
    httpx_mock.add_response(method="PUT", url="https://objects.test/ontology-upload")
    await validate_ontology_impl(
        ontology_fixture(), "https://objects.test/ontology-upload"
    )
    ontology_bytes = httpx_mock.get_requests()[-1].content
    if serve:
        httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
        httpx_mock.add_response(
            url="https://objects.test/ontology", content=ontology_bytes
        )
    return index_bytes, ontology_bytes, fragment_id, fragment_text


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def fact_fixture(fragment_id: str, evidence_text: str) -> dict[str, Any]:
    return {
        "kind": "entity",
        "id": "recipe:sample-a",
        "type_id": "recipe",
        "properties": {"recipe.name": "Sample A"},
        "evidence": {
            "source_id": "source",
            "fragment_id": fragment_id,
            "text": evidence_text,
        },
    }


def valid_facts(fragment_id: str, evidence_text: str) -> list[dict[str, Any]]:
    evidence = {
        "source_id": "source",
        "fragment_id": fragment_id,
        "text": evidence_text,
    }
    return [
        fact_fixture(fragment_id, evidence_text),
        {
            "kind": "entity",
            "id": "component:sample-a",
            "type_id": "component",
            "properties": {"component.name": "Component A"},
            "evidence": evidence,
        },
        {
            "kind": "relation",
            "id": "relation:sample-a-component-a",
            "type_id": "contains_component",
            "source_entity_id": "recipe:sample-a",
            "source_type_id": "recipe",
            "target_entity_id": "component:sample-a",
            "target_type_id": "component",
            "evidence": evidence,
        },
        {
            "kind": "observation",
            "id": "observation:sample-a-ift-75c",
            "type_id": "interfacial_tension",
            "subject_entity_id": "recipe:sample-a",
            "subject_type_id": "recipe",
            "value": 12.4,
            "unit": "mN/m",
            "conditions": {"interfacial_tension.temperature_c": 75},
            "evidence": evidence,
        },
    ]
