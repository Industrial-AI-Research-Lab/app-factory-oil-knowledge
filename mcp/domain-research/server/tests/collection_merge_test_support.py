from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
from pathlib import Path

from app.collection.build import build_collection_impl
from app.facts import validate_fact_batch_impl
from app.ontology.validation import validate_ontology_impl
from document_test_support import build_single_document
from knowledge_test_support import ontology_fixture, sha256

TEXT = b"Sample A contains Component A and Component B at 12.4 mN/m and 75 C."

TABLE_DUMPS = (
    "SELECT key, value_json FROM metadata ORDER BY key",
    "SELECT * FROM nodes ORDER BY node_id",
    "SELECT * FROM relations ORDER BY relation_id",
    "SELECT * FROM observations ORDER BY observation_id",
)


def ontology_with_optional_property():
    ontology = copy.deepcopy(ontology_fixture())
    ontology["entity_types"][0]["properties"].append(
        {"id": "recipe.family", "label": "Family", "value_type": "string", "required": False}
    )
    return ontology


async def merge_artifacts(httpx_mock):
    index_bytes = await build_single_document(
        httpx_mock, TEXT, content_type="text/plain", filename="source.txt"
    )
    httpx_mock.add_response(method="PUT", url="https://objects.test/ontology-upload")
    await validate_ontology_impl(
        ontology_with_optional_property(), "https://objects.test/ontology-upload"
    )
    ontology_bytes = httpx_mock.get_requests()[-1].content
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "index.sqlite3"
        path.write_bytes(index_bytes)
        connection = sqlite3.connect(path)
        try:
            fragment_id = connection.execute("SELECT fragment_id FROM fragments").fetchone()[0]
        finally:
            connection.close()
    return index_bytes, ontology_bytes, fragment_id


def entity_fact(fragment_id, node_id, type_id, properties, quote="Sample A"):
    return {
        "kind": "entity",
        "id": node_id,
        "type_id": type_id,
        "properties": properties,
        "evidence": {"source_id": "source", "fragment_id": fragment_id, "text": quote},
    }


def relation_fact(fragment_id, relation_id, target):
    return {
        "kind": "relation",
        "id": relation_id,
        "type_id": "contains_component",
        "source_entity_id": "recipe:sample-a",
        "source_type_id": "recipe",
        "target_entity_id": target,
        "target_type_id": "component",
        "evidence": {"source_id": "source", "fragment_id": fragment_id, "text": "contains"},
    }


async def validated_batch(
    httpx_mock, index_bytes, ontology_bytes, facts, upload="https://objects.test/batch-upload"
):
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(method="PUT", url=upload)
    await validate_fact_batch_impl(
        "https://objects.test/index", sha256(index_bytes),
        "https://objects.test/ontology", sha256(ontology_bytes),
        facts, upload,
    )
    return httpx_mock.get_requests()[-1].content


def unvalidated_batch(index_bytes, ontology_bytes, facts):
    ontology = json.loads(ontology_bytes)
    return json.dumps({
        "schema_version": 1,
        "index_sha256": sha256(index_bytes),
        "ontology_sha256": sha256(ontology_bytes),
        "ontology_id": ontology["ontology_id"],
        "ontology_version": ontology["version"],
        "facts": facts,
    }).encode()


async def build_from(httpx_mock, index_bytes, ontology_bytes, batches, upload, **kwargs):
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    references = []
    for n, payload in enumerate(batches):
        url = f"https://objects.test/batch-{n}"
        httpx_mock.add_response(url=url, content=payload)
        references.append({"url": url, "expected_sha256": sha256(payload)})
    httpx_mock.add_response(method="PUT", url=upload)
    result = await build_collection_impl(
        "https://objects.test/index", sha256(index_bytes),
        "https://objects.test/ontology", sha256(ontology_bytes),
        references, upload, **kwargs,
    )
    collection_bytes = next(
        r.content for r in reversed(httpx_mock.get_requests()) if r.method == "PUT" and str(r.url) == upload
    )
    return result, collection_bytes


def table_rows(collection_bytes, sql):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "c.sqlite3"
        path.write_bytes(collection_bytes)
        connection = sqlite3.connect(path)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()
