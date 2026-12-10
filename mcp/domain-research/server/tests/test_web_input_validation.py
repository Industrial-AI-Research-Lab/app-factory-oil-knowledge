import pytest
from discovery_test_support import plan_payload
from fastmcp import Client

from app.errors import ToolFailure
from app.server import mcp

SNAPSHOT_READ = {
    "bundle_url": "https://objects.test/bundle",
    "expected_bundle_sha256": "0" * 64,
    "bundle_receipt": "v1." + "A" * 43,
}


async def call(tool, arguments):
    async with Client(mcp) as client:
        result = await client.call_tool(tool, arguments, raise_on_error=False)
    assert result.is_error is False
    assert result.structured_content["status"] == "error"
    return result.structured_content["error"]


def test_failure_result_carries_path_only_when_set():
    assert ToolFailure("INPUT_INVALID", "bad").as_result()["error"] == {
        "code": "INPUT_INVALID",
        "message": "bad",
    }
    assert ToolFailure("INPUT_INVALID", "bad", path="$.a[2].b").as_result()[
        "error"
    ] == {"code": "INPUT_INVALID", "message": "bad", "path": "$.a[2].b"}


@pytest.mark.asyncio
async def test_discovery_type_error_names_the_argument(httpx_mock):
    error = await call(
        "discover_web_sources", {"query_plan": plan_payload(), "max_candidates": "x"}
    )
    assert error["code"] == "INPUT_INVALID"
    assert error["path"] == "$.max_candidates"
    assert error["message"] != "Invalid discovery request"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_discovery_round_above_three_names_the_argument(httpx_mock):
    error = await call(
        "discover_web_sources", {"query_plan": plan_payload(), "round": 4}
    )
    assert error["path"] == "$.round"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_discovery_nested_plan_error_names_the_nested_field(httpx_mock):
    payload = plan_payload()
    payload["queries"][2]["language"] = "de"
    error = await call("discover_web_sources", {"query_plan": payload})
    assert error["path"] == "$.query_plan.queries[2].language"


@pytest.mark.asyncio
async def test_discovery_keeps_the_original_domain_overlap_message(httpx_mock):
    payload = plan_payload(domains={"query 4": ["spam.test"]})
    error = await call(
        "discover_web_sources",
        {"query_plan": payload, "exclude_domains": ["spam.test"]},
    )
    assert error["path"] == "$.query_plan.queries[3].include_domains"
    assert "spam.test" in error["message"]


@pytest.mark.asyncio
async def test_snapshot_read_above_the_id_limit_names_the_limit():
    ids = [f"{n:064x}" for n in range(21)]
    error = await call("read_web_snapshot", {**SNAPSHOT_READ, "source_ids": ids})
    assert error["path"] == "$.source_ids"
    assert "20" in error["message"]


@pytest.mark.asyncio
async def test_snapshot_with_unknown_fields_is_rejected(httpx_mock):
    error = await call(
        "snapshot_web_sources",
        {
            "search_evidence": [],
            "upload_url": "https://objects.test/bundle",
            "query": "q",
            "query_plan_sha256": "c" * 64,
            "discovery_request_id": "disc-1",
            "discovery_rounds": [
                {"request_id": "disc-1", "stats": {}, "stats_receipt": "v1.bad"}
            ],
            "requested_at": "2026-09-26T08:30:00Z",
        },
    )
    assert error["code"] == "INPUT_INVALID"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_snapshot_round_with_a_forged_receipt_names_that_round(httpx_mock):
    error = await call(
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
    )
    assert error["path"] == "$.discovery_rounds[0].stats_receipt"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("requested_at", [None, "yesterday"])
async def test_snapshot_rounds_without_a_readable_request_time_name_it(
    httpx_mock, requested_at
):
    arguments = {
        "search_evidence": [],
        "upload_url": "https://objects.test/bundle",
        "query": "q",
        "query_plan_sha256": "c" * 64,
        "discovery_rounds": [
            {"request_id": "disc-1", "stats": {}, "stats_receipt": "v1.bad"}
        ],
    }
    if requested_at is not None:
        arguments["requested_at"] = requested_at
    error = await call("snapshot_web_sources", arguments)
    assert (error["code"], error["path"]) == ("INPUT_INVALID", "$.requested_at")
    assert httpx_mock.get_requests() == []
