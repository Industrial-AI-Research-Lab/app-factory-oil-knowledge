import json

import pytest
from fastmcp import Client
from knowledge_test_support import ontology_fixture, sha256

from app.server import mcp


@pytest.mark.asyncio
@pytest.mark.httpx_mock(assert_all_responses_were_requested=False)
async def test_read_ontology_returns_schema_from_approved_bytes(httpx_mock):
    payload = json.dumps(ontology_fixture()).encode("utf-8")
    httpx_mock.add_response(url="https://objects.test/ontology", content=payload)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "read_ontology",
            {
                "ontology_url": "https://objects.test/ontology",
                "expected_ontology_sha256": sha256(payload),
            },
        )

    assert result.data["status"] == "ok"
    assert result.data["sha256"] == sha256(payload)
    assert result.data["ontology"] == ontology_fixture()
    assert "ontology_url" not in result.data


@pytest.mark.asyncio
async def test_read_ontology_rejects_wrong_approved_checksum(httpx_mock):
    payload = json.dumps(ontology_fixture()).encode("utf-8")
    httpx_mock.add_response(url="https://objects.test/ontology", content=payload)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "read_ontology",
            {
                "ontology_url": "https://objects.test/ontology",
                "expected_ontology_sha256": "0" * 64,
            },
            raise_on_error=False,
        )

    assert result.data["status"] == "error"
    assert result.data["error"]["code"] == "SOURCE_CHECKSUM_MISMATCH"


@pytest.mark.asyncio
async def test_read_ontology_rejects_invalid_approved_document(httpx_mock):
    payload = b'{"schema_version":1}'
    httpx_mock.add_response(url="https://objects.test/ontology", content=payload)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "read_ontology",
            {
                "ontology_url": "https://objects.test/ontology",
                "expected_ontology_sha256": sha256(payload),
            },
            raise_on_error=False,
        )

    assert result.data["status"] == "error"
    assert result.data["error"]["code"] == "ONTOLOGY_SCHEMA_INVALID"
