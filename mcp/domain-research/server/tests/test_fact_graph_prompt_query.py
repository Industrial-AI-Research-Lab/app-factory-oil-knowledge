from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from pathlib import Path

import pytest
from app.collection.build import build_collection_impl
from app.collection.query import query_collection_impl
from app.facts import validate_fact_batch_impl
from app.ontology.validation import validate_ontology_impl
from document_test_support import build_single_document
from knowledge_test_support import sha256

AGENTS = (
    Path(__file__).resolve().parents[4]
    / "docs/gas-oil/research-config/knowledge-v2-agents.json"
)
TEXT = "Рецептура А содержит метанол."


def analyst_fact_graph_sql():
    agents = json.loads(AGENTS.read_text(encoding="utf-8"))["agents"]
    prompt = next(a for a in agents if a["_id"] == "collection_analyst_v2")[
        "system_prompt"
    ]
    return re.search(
        r"\(1\) fact_graph: (SELECT .+? ORDER BY r\.relation_id);", prompt
    )[1]


def named_ontology():
    def entity(type_id, label):
        name = {
            "id": f"{type_id}_name",
            "label": "Название",
            "value_type": "string",
            "required": True,
        }
        return {"id": type_id, "label": label, "properties": [name]}

    return {
        "schema_version": 1,
        "ontology_id": "recipes",
        "version": "1.0.0",
        "base_version": None,
        "entity_types": [
            entity("recipe", "Рецептура"),
            entity("component", "Компонент"),
        ],
        "relation_types": [
            {
                "id": "recipe_has_component",
                "label": "содержит компонент",
                "source_type": "recipe",
                "target_type": "component",
            }
        ],
        "observation_types": [],
        "coverage": [
            {
                "question_id": "Какие компоненты входят в рецептуры",
                "schema_element_ids": ["recipe_has_component"],
            }
        ],
    }


def facts(fragment_id):
    evidence = {"source_id": "source", "fragment_id": fragment_id, "text": TEXT}
    return [
        {
            "kind": "entity",
            "id": "recipe_a",
            "type_id": "recipe",
            "properties": {"recipe_name": "Рецептура А"},
            "evidence": evidence,
        },
        {
            "kind": "entity",
            "id": "component_methanol",
            "type_id": "component",
            "properties": {"component_name": "метанол"},
            "evidence": evidence,
        },
        {
            "kind": "relation",
            "id": "relation_a_methanol",
            "type_id": "recipe_has_component",
            "source_entity_id": "recipe_a",
            "source_type_id": "recipe",
            "target_entity_id": "component_methanol",
            "target_type_id": "component",
            "evidence": evidence,
        },
    ]


async def built_collection(httpx_mock):
    index = await build_single_document(
        httpx_mock, TEXT.encode(), content_type="text/plain", filename="source.txt"
    )
    httpx_mock.add_response(method="PUT", url="https://objects.test/ontology-upload")
    await validate_ontology_impl(
        named_ontology(), "https://objects.test/ontology-upload"
    )
    ontology = httpx_mock.get_requests()[-1].content
    fragment_id = fragment_id_of(index)
    httpx_mock.add_response(url="https://objects.test/index", content=index)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology)
    httpx_mock.add_response(method="PUT", url="https://objects.test/batch-upload")
    await validate_fact_batch_impl(
        "https://objects.test/index",
        sha256(index),
        "https://objects.test/ontology",
        sha256(ontology),
        facts(fragment_id),
        "https://objects.test/batch-upload",
    )
    batch = httpx_mock.get_requests()[-1].content
    for url, payload in (
        ("https://objects.test/index", index),
        ("https://objects.test/ontology", ontology),
        ("https://objects.test/batch", batch),
    ):
        httpx_mock.add_response(url=url, content=payload)
    httpx_mock.add_response(method="PUT", url="https://objects.test/collection-upload")
    await build_collection_impl(
        "https://objects.test/index",
        sha256(index),
        "https://objects.test/ontology",
        sha256(ontology),
        [{"url": "https://objects.test/batch", "expected_sha256": sha256(batch)}],
        "https://objects.test/collection-upload",
    )
    return httpx_mock.get_requests()[-1].content


def fragment_id_of(index):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "index.sqlite3"
        path.write_bytes(index)
        connection = sqlite3.connect(path)
        try:
            (fragment_id,) = connection.execute(
                "SELECT fragment_id FROM fragments"
            ).fetchone()
        finally:
            connection.close()
    return fragment_id


@pytest.mark.asyncio
async def test_analyst_fact_graph_query_names_nodes_by_their_name_property(
    httpx_mock,
):
    collection = await built_collection(httpx_mock)
    httpx_mock.add_response(url="https://objects.test/collection", content=collection)

    result = await query_collection_impl(
        "https://objects.test/collection", analyst_fact_graph_sql(), [], 20
    )

    assert [(row["source_label"], row["target_label"]) for row in result.rows] == [
        ("Рецептура А", "метанол")
    ]
    assert result.columns == [
        "relation_id",
        "type_id",
        "source_node_id",
        "source_type_id",
        "target_node_id",
        "target_type_id",
        "source_label",
        "target_label",
        "source_id",
        "fragment_id",
    ]
