from __future__ import annotations

import json

import pytest
from knowledge_test_support import (
    approved_inputs,
    sha256,
    valid_facts,
)

from app.errors import ToolFailure
from app.facts import validate_fact_batch_impl


@pytest.mark.asyncio
async def test_fact_batch_rejects_same_batch_endpoint_type_conflict(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    facts = valid_facts(fragment_id, fragment_text)
    facts[2]["target_type_id"] = "recipe"
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)

    with pytest.raises(ToolFailure, match="FACT_ENDPOINT_INVALID") as caught:
        await validate_fact_batch_impl(
            "https://objects.test/index",
            sha256(index_bytes),
            "https://objects.test/ontology",
            sha256(ontology_bytes),
            facts,
            "https://objects.test/facts-upload",
        )
    assert repr(facts[2]["id"]) in caught.value.public_message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [("value", float("nan")), ("value", True), ("unit", None)],
)
async def test_fact_batch_rejects_invalid_measurement(httpx_mock, field, value):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    facts = valid_facts(fragment_id, fragment_text)
    facts[3][field] = value
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)

    with pytest.raises(ToolFailure, match="FACT_MEASUREMENT_INVALID") as caught:
        await validate_fact_batch_impl(
            "https://objects.test/index",
            sha256(index_bytes),
            "https://objects.test/ontology",
            sha256(ontology_bytes),
            facts,
            "https://objects.test/facts-upload",
        )
    assert repr(facts[3]["id"]) in caught.value.public_message


@pytest.mark.asyncio
async def test_fact_batch_accepts_large_finite_integer(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    facts = valid_facts(fragment_id, fragment_text)
    facts[3]["value"] = 10**400
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(method="PUT", url="https://objects.test/facts-upload")

    result = await validate_fact_batch_impl(
        "https://objects.test/index",
        sha256(index_bytes),
        "https://objects.test/ontology",
        sha256(ontology_bytes),
        facts,
        "https://objects.test/facts-upload",
    )

    assert result.fact_count == 4


@pytest.mark.asyncio
async def test_fact_batch_preserves_cross_batch_endpoint_reference(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    relation = valid_facts(fragment_id, fragment_text)[2]
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(method="PUT", url="https://objects.test/facts-upload")

    await validate_fact_batch_impl(
        "https://objects.test/index",
        sha256(index_bytes),
        "https://objects.test/ontology",
        sha256(ontology_bytes),
        [relation],
        "https://objects.test/facts-upload",
    )

    uploaded = json.loads(httpx_mock.get_requests()[-1].content)
    assert uploaded["facts"][0]["source_entity_id"] == "recipe:sample-a"
    assert uploaded["facts"][0]["target_type_id"] == "component"


@pytest.mark.asyncio
async def test_fact_batch_preserves_explicit_unicode_unit(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    facts = valid_facts(fragment_id, fragment_text)
    exact_unit = "mN/me\u0301"
    facts[3]["unit"] = exact_unit
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(method="PUT", url="https://objects.test/facts-upload")

    await validate_fact_batch_impl(
        "https://objects.test/index",
        sha256(index_bytes),
        "https://objects.test/ontology",
        sha256(ontology_bytes),
        facts,
        "https://objects.test/facts-upload",
    )

    uploaded = json.loads(httpx_mock.get_requests()[-1].content)
    assert uploaded["facts"][2]["unit"] == exact_unit
