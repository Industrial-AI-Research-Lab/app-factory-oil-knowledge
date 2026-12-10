import pytest
from fastmcp import Client
from knowledge_test_support import fact_fixture, valid_facts

from app.server import mcp


async def call(facts):
    async with Client(mcp) as client:
        result = await client.call_tool(
            "validate_fact_batch",
            {
                "index_url": "https://objects.test/index",
                "expected_index_sha256": "0" * 64,
                "ontology_url": "https://objects.test/ontology",
                "expected_ontology_sha256": "1" * 64,
                "facts": facts,
                "upload_url": "https://objects.test/facts-upload",
            },
            raise_on_error=False,
        )
    assert result.is_error is False
    return result.structured_content


@pytest.mark.asyncio
async def test_blank_evidence_text_reaches_the_caller_as_a_fact_code(httpx_mock):
    answer = await call([fact_fixture("0" * 64, "   ")])

    assert answer["status"] == "error"
    assert answer["error"]["code"] == "FACT_EVIDENCE_INVALID"
    assert len(answer["request_id"]) == 32
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_blank_unit_reaches_the_caller_as_a_fact_code(httpx_mock):
    observation = valid_facts("0" * 64, "evidence")[3]
    observation["unit"] = ""

    answer = await call([observation])

    assert answer["error"]["code"] == "FACT_MEASUREMENT_INVALID"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_missing_endpoint_reaches_the_caller_as_a_fact_code(httpx_mock):
    relation = valid_facts("0" * 64, "evidence")[2]
    relation.pop("source_entity_id")

    answer = await call([relation])

    assert answer["error"]["code"] == "FACT_ENDPOINT_INVALID"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("facts", [None, [], {"kind": "entity"}, "facts", 5])
async def test_non_list_facts_reach_the_caller_as_a_schema_code(facts, httpx_mock):
    answer = await call(facts)

    assert answer["error"]["code"] == "FACT_SCHEMA_INVALID"
    assert httpx_mock.get_requests() == []
