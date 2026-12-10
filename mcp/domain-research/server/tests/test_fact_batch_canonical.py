from __future__ import annotations

import hashlib
import json

import pytest
from fastmcp import Client
from knowledge_test_support import (
    approved_inputs,
    fact_fixture,
    sha256,
    valid_facts,
)

from app.errors import ToolFailure
from app.facts import validate_fact_batch_impl
from app.server import mcp


@pytest.mark.asyncio
async def test_validate_fact_batch_uploads_canonical_wrapper(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(method="PUT", url="https://objects.test/facts-upload")

    result = await validate_fact_batch_impl(
        "https://objects.test/index",
        sha256(index_bytes),
        "https://objects.test/ontology",
        sha256(ontology_bytes),
        valid_facts(fragment_id, fragment_text),
        "https://objects.test/facts-upload",
    )

    uploaded = httpx_mock.get_requests()[-1].content
    parsed = json.loads(uploaded)
    assert [fact["kind"] for fact in parsed["facts"]] == [
        "entity",
        "entity",
        "observation",
        "relation",
    ]
    assert parsed["index_sha256"] == sha256(index_bytes)
    assert parsed["ontology_sha256"] == sha256(ontology_bytes)
    assert result.fact_count == 4
    assert result.sha256 == hashlib.sha256(uploaded).hexdigest()
    assert (
        uploaded
        == json.dumps(
            parsed,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    )


@pytest.mark.asyncio
async def test_fact_tool_accepts_all_advertised_fact_variants(httpx_mock):
    index_bytes, ontology_bytes, fragment_id, fragment_text = await approved_inputs(
        httpx_mock
    )
    httpx_mock.add_response(url="https://objects.test/index", content=index_bytes)
    httpx_mock.add_response(url="https://objects.test/ontology", content=ontology_bytes)
    httpx_mock.add_response(method="PUT", url="https://objects.test/facts-upload")

    async with Client(mcp) as client:
        result = await client.call_tool(
            "validate_fact_batch",
            {
                "index_url": "https://objects.test/index",
                "expected_index_sha256": sha256(index_bytes),
                "ontology_url": "https://objects.test/ontology",
                "expected_ontology_sha256": sha256(ontology_bytes),
                "facts": valid_facts(fragment_id, fragment_text),
                "upload_url": "https://objects.test/facts-upload",
            },
        )

    assert result.data["status"] == "ok"
    assert result.data["fact_count"] == 4
    assert (
        json.loads(httpx_mock.get_requests()[-1].content)["facts"][0]["kind"]
        == "entity"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("facts", [None, []])
async def test_fact_batch_rejects_missing_or_empty_input_before_download(
    httpx_mock, facts
):
    with pytest.raises(ToolFailure, match="FACT_SCHEMA_INVALID"):
        await validate_fact_batch_impl(
            "https://objects.test/index",
            "0" * 64,
            "https://objects.test/ontology",
            "1" * 64,
            facts,
            "https://objects.test/facts-upload",
        )

    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_fact_batch_rejects_duplicate_fact_id_before_download(httpx_mock):
    fact = fact_fixture("0" * 64, "evidence")

    with pytest.raises(ToolFailure, match="FACT_ID_DUPLICATE"):
        await validate_fact_batch_impl(
            "https://objects.test/index",
            "0" * 64,
            "https://objects.test/ontology",
            "1" * 64,
            [fact, fact],
            "https://objects.test/facts-upload",
        )

    assert httpx_mock.get_requests() == []
