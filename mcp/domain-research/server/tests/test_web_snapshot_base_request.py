import pytest
from fastmcp import Client
from snapshot_base_test_support import BASE_URL, saved_base, second_round
from test_web_snapshot import PLAN_SHA, evidence_for, urls
from test_web_snapshot_rounds import REQUESTED_AT, discovery_round

from app.errors import ToolFailure
from app.server import mcp

SHA = "a" * 64
RECEIPT = "v1." + "A" * 43


def base(**overrides):
    values = {
        "bundle_url": BASE_URL,
        "expected_bundle_sha256": SHA,
        "bundle_receipt": RECEIPT,
    }
    return {key: value for key, value in (values | overrides).items() if value != ...}


@pytest.mark.parametrize(
    "value, path",
    [
        (base(expected_bundle_sha256="b" * 63), "$.base_bundle.expected_bundle_sha256"),
        (base(expected_bundle_sha256="g" * 64), "$.base_bundle.expected_bundle_sha256"),
        (base(expected_bundle_sha256=7), "$.base_bundle.expected_bundle_sha256"),
        (base(bundle_receipt="v1.bad"), "$.base_bundle.bundle_receipt"),
        (base(bundle_receipt=...), "$.base_bundle.bundle_receipt"),
        (base(bundle_url="ftp://objects.test/base"), "$.base_bundle.bundle_url"),
        (base(bundle_url="https://elsewhere.test/b"), "$.base_bundle.bundle_url"),
        (base(bundle_url=["https://objects.test/base"]), "$.base_bundle.bundle_url"),
        (base(extra="field"), "$.base_bundle.extra"),
        ({}, "$.base_bundle.bundle_url"),
        ("https://objects.test/base", "$.base_bundle"),
        ([], "$.base_bundle"),
    ],
)
def test_malformed_base_bundle_is_rejected_with_the_field_path(value, path):
    with pytest.raises(ToolFailure) as caught:
        second_round([], value)
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == path


def test_base_bundle_sha_is_kept_in_lower_case():
    request = second_round([], base(expected_bundle_sha256="A" * 64))
    assert request.base_bundle.expected_bundle_sha256 == SHA


def test_request_without_base_bundle_has_none():
    assert second_round([], None).base_bundle is None


async def snapshot_tool(arguments):
    async with Client(mcp) as client:
        result = await client.call_tool(
            "snapshot_web_sources", arguments, raise_on_error=False
        )
    return result.structured_content


def tool_arguments(evidence, base_bundle):
    return {
        "search_evidence": evidence,
        "upload_url": "https://objects.test/bundle",
        "query": "digital twin",
        "query_plan_sha256": PLAN_SHA,
        "discovery_rounds": [discovery_round("disc-1")],
        "requested_at": REQUESTED_AT,
        "base_bundle": base_bundle,
    }


@pytest.mark.asyncio
async def test_snapshot_tool_advertises_a_closed_base_bundle_object():
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
    schema = tools["snapshot_web_sources"].inputSchema
    base_schema = next(
        item
        for item in schema["properties"]["base_bundle"]["anyOf"]
        if item.get("type") == "object"
    )
    assert base_schema["additionalProperties"] is False
    assert set(base_schema["required"]) == {
        "bundle_url",
        "expected_bundle_sha256",
        "bundle_receipt",
    }
    assert "copied_source_ids" in schema["properties"]["base_bundle"]["description"]
    assert "base_bundle" not in schema.get("required", [])


@pytest.mark.asyncio
async def test_snapshot_tool_names_the_malformed_base_field(monkeypatch, httpx_mock):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    payload = await snapshot_tool(
        tool_arguments([], base(expected_bundle_sha256="nope"))
    )
    assert payload["status"] == "error"
    assert payload["error"]["code"] == "INPUT_INVALID"
    assert payload["error"]["path"] == "$.base_bundle.expected_bundle_sha256"
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_snapshot_tool_copies_from_the_base_bundle(monkeypatch, httpx_mock):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    saved = await saved_base(evidence_for(urls(2)))
    httpx_mock.add_response(method="GET", url=BASE_URL, content=saved.payload)
    httpx_mock.add_response(method="PUT", url="https://objects.test/bundle")
    payload = await snapshot_tool(
        tool_arguments(evidence_for(urls(2)), saved.argument())
    )
    assert payload["status"] == "ok"
    assert payload["copied_source_ids"] == payload["source_ids"]
    assert len(payload["source_ids"]) == 2
