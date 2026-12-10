from __future__ import annotations

import json

import pytest
from knowledge_test_support import (
    approved_inputs,
    fact_fixture,
    indexed_fragment,
    ontology_fixture,
    sha256,
)

from app.errors import ToolFailure
from app.facts import validate_fact_batch_impl
from app.ontology.validation import validate_ontology_impl


@pytest.mark.asyncio
async def test_fact_batch_rejects_evidence_absent_from_fragment(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, _ = await approved_inputs(httpx_mock)
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)

    with pytest.raises(ToolFailure, match="FACT_EVIDENCE_INVALID"):
        await validate_fact_batch_impl(
            "https://objects.test/index",
            sha256(index_bytes),
            "https://objects.test/ontology",
            sha256(ontology_bytes),
            [fact_fixture(fragment_id, "not present")],
            "https://objects.test/facts-upload",
        )

    assert not any(
        request.url == "https://objects.test/facts-upload"
        for request in httpx_mock.get_requests()
    )


@pytest.mark.asyncio
async def test_evidence_rejection_names_the_fact_and_its_text(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, _ = await approved_inputs(httpx_mock)
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)

    with pytest.raises(ToolFailure) as caught:
        await validate_fact_batch_impl(
            "https://objects.test/index",
            sha256(index_bytes),
            "https://objects.test/ontology",
            sha256(ontology_bytes),
            [fact_fixture(fragment_id, "stitched sentences")],
            "https://objects.test/facts-upload",
        )

    assert "recipe:sample-a" in caught.value.public_message
    assert "stitched sentences" in caught.value.public_message


@pytest.mark.asyncio
async def test_fact_batch_rejects_fragment_owned_by_another_source(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    facts = [fact_fixture(fragment_id, fragment_text)]
    facts[0]["evidence"]["source_id"] = "other"
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)

    with pytest.raises(ToolFailure, match="FACT_SOURCE_INVALID") as caught:
        await validate_fact_batch_impl(
            "https://objects.test/index",
            sha256(index_bytes),
            "https://objects.test/ontology",
            sha256(ontology_bytes),
            facts,
            "https://objects.test/facts-upload",
        )

    assert repr(facts[0]["id"]) in caught.value.public_message
    assert "does not own its fragment" in caught.value.public_message
    assert "'other'" not in caught.value.public_message


@pytest.mark.asyncio
async def test_fact_batch_names_the_fact_whose_fragment_is_not_in_the_index(httpx_mock):
    index_bytes, ontology_bytes, _, fragment_text = await approved_inputs(httpx_mock)
    facts = [fact_fixture("0" * 64, fragment_text)]
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)

    with pytest.raises(ToolFailure, match="FACT_SOURCE_INVALID") as caught:
        await validate_fact_batch_impl(
            "https://objects.test/index",
            sha256(index_bytes),
            "https://objects.test/ontology",
            sha256(ontology_bytes),
            facts,
            "https://objects.test/facts-upload",
        )

    assert repr(facts[0]["id"]) in caught.value.public_message
    assert "is not in the index" in caught.value.public_message
    assert "0" * 64 not in caught.value.public_message


@pytest.mark.asyncio
async def test_fact_batch_preserves_exact_decomposed_unicode_evidence(httpx_mock):
    exact_text = "Cafe\u0301 source evidence"
    index_bytes, fragment_id, fragment_text = await indexed_fragment(
        httpx_mock,
        exact_text.encode("utf-8"),
    )
    httpx_mock.add_response(method="PUT", url="https://objects.test/ontology-upload")
    await validate_ontology_impl(
        ontology_fixture(),
        "https://objects.test/ontology-upload",
    )
    ontology_bytes = httpx_mock.get_requests()[-1].content
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(method="PUT", url="https://objects.test/facts-upload")

    result = await validate_fact_batch_impl(
        "https://objects.test/index",
        sha256(index_bytes),
        "https://objects.test/ontology",
        sha256(ontology_bytes),
        [fact_fixture(fragment_id, fragment_text)],
        "https://objects.test/facts-upload",
    )

    uploaded = json.loads(httpx_mock.get_requests()[-1].content)
    assert result.fact_count == 1
    assert uploaded["facts"][0]["evidence"]["text"] == exact_text
