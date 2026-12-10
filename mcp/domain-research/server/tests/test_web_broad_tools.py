import json

import pytest
from fastmcp import Client

from app.discovery_receipts import issue_stats_receipt
from app.server import mcp

KNOWLEDGE_TOOLS = {
    "index_documents",
    "search_documents",
    "read_document_fragments",
    "validate_ontology",
    "read_ontology",
    "validate_fact_batch",
    "build_collection",
    "inspect_collection",
    "query_collection",
}
NEWS_TOOLS = {
    "discover_web_sources",
    "snapshot_web_sources",
    "read_web_snapshot",
    "finalize_news_research",
}


def plan(count=6):
    return {
        "catalog_version": "1.0.0",
        "queries": [
            {"id": f"q{i:02d}", "text": f"query {i}", "language": "ru", "subtopic": "s"}
            for i in range(1, count + 1)
        ],
    }


def _nested_schema(schema: dict, model_name: str, *, param: str) -> dict:
    defs = schema.get("$defs", {})
    if model_name in defs:
        return defs[model_name]
    return schema["properties"][param]


@pytest.mark.asyncio
async def test_news_tools_are_registered_next_to_knowledge_tools():
    async with Client(mcp) as client:
        names = {tool.name for tool in await client.list_tools()}
    assert NEWS_TOOLS <= names
    assert KNOWLEDGE_TOOLS <= names


@pytest.mark.asyncio
async def test_discovery_schema_bounds_plan_and_candidates():
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    schema = tools["discover_web_sources"].inputSchema
    plan_schema = _nested_schema(schema, "QueryPlan", param="query_plan")
    assert plan_schema["properties"]["queries"]["minItems"] == 6
    assert plan_schema["properties"]["queries"]["maxItems"] == 24
    assert plan_schema["additionalProperties"] is False
    assert schema["properties"]["max_candidates"]["maximum"] == 400
    assert schema["properties"]["max_candidates"]["default"] == 400
    read_schema = tools["read_web_snapshot"].inputSchema["properties"]
    assert set(read_schema) == {
        "bundle_url",
        "expected_bundle_sha256",
        "bundle_receipt",
        "source_ids",
        "start",
        "max_chars_per_source",
    }
    brief = _nested_schema(
        tools["finalize_news_research"].inputSchema, "NewsResearchBrief", param="brief"
    )
    assert "query_plan" in brief["required"]


@pytest.mark.asyncio
async def test_invalid_plan_is_rejected_by_middleware_without_provider(
    monkeypatch, httpx_mock
):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.setenv("TAVILY_BASE_URL", "https://api.tavily.test")
    async with Client(mcp) as client:
        result = await client.call_tool(
            "discover_web_sources", {"query_plan": plan(5)}, raise_on_error=False
        )
    payload = result.structured_content or json.loads(result.content[0].text)
    assert payload["status"] == "error"
    assert payload["error"]["code"] == "INPUT_INVALID"
    assert payload["error"]["path"] == "$.query_plan.queries"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_discovery_tool_returns_the_round_it_was_given(monkeypatch, httpx_mock):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.setenv("TAVILY_BASE_URL", "https://api.tavily.test")
    httpx_mock.add_response(
        method="POST",
        url="https://api.tavily.test/search",
        json={"results": []},
        is_reusable=True,
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "discover_web_sources",
            {"query_plan": plan(), "round": 2, "seed_terms": ["ЦППР"]},
        )
    assert result.structured_content["round"] == 2


@pytest.mark.asyncio
async def test_discovery_tool_returns_candidates_from_provider(monkeypatch, httpx_mock):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.setenv("TAVILY_BASE_URL", "https://api.tavily.test")
    httpx_mock.add_response(
        method="POST",
        url="https://api.tavily.test/search",
        json={
            "results": [
                {"title": "t", "url": "https://x.test/a", "content": "c", "score": 0.5}
            ]
        },
        is_reusable=True,
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "discover_web_sources", {"query_plan": plan(), "max_candidates": 10}
        )
    payload = result.structured_content
    assert payload["status"] == "ok"
    assert len(payload["candidates"]) == 1
    assert payload["candidates"][0]["matched_query_ids"] == [
        f"q0{i}" for i in range(1, 7)
    ]
    assert len(httpx_mock.get_requests()) == 6


@pytest.mark.asyncio
async def test_snapshot_tool_rejects_missing_receipts_before_provider(
    monkeypatch, httpx_mock
):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.setenv("TAVILY_BASE_URL", "https://api.tavily.test")
    async with Client(mcp) as client:
        result = await client.call_tool(
            "snapshot_web_sources",
            {
                "search_evidence": [],
                "upload_url": "https://objects.test/bundle",
                "query": "q",
                "query_plan_sha256": "c" * 64,
                "discovery_rounds": [
                    {"request_id": "disc-1", "stats": {}, "stats_receipt": "v1.bad"}
                ],
                "requested_at": "2026-09-26T08:30:00Z",
            },
            raise_on_error=False,
        )
    payload = result.structured_content
    assert payload["status"] == "error" and payload["error"]["code"] == "INPUT_INVALID"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_snapshot_tool_dates_the_bundle_at_the_request_time(
    monkeypatch, httpx_mock
):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    httpx_mock.add_response(method="PUT", url="https://objects.test/bundle")
    stats = {"raw_rows": 0}
    receipt = issue_stats_receipt(
        "disc-1", "c" * 64, stats, "test-bundle-receipt-key-000000000000"
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "snapshot_web_sources",
            {
                "search_evidence": [],
                "upload_url": "https://objects.test/bundle",
                "query": "q",
                "query_plan_sha256": "c" * 64,
                "discovery_rounds": [
                    {"request_id": "disc-1", "stats": stats, "stats_receipt": receipt}
                ],
                "requested_at": "2026-09-26T08:30:00+00:00",
            },
        )
    payload = result.structured_content
    uploaded = json.loads(httpx_mock.get_requests()[0].content)
    assert payload["created_at"] == uploaded["created_at"]
    assert uploaded["created_at"] == "2026-09-26T08:30:00Z"
    assert payload["input_digest"] == uploaded["input_digest"]
