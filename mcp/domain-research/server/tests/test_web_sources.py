import hashlib

import httpx
import pytest
from app.errors import ToolFailure
from app.server import mcp
from app.web_sources import ReadWebFragmentsRequest, read_web_fragments_impl
from fastmcp import Client


@pytest.mark.asyncio
async def test_snapshot_reader_requires_bundle_checksum_and_receipt():
    async with Client(mcp) as client:
        tools = await client.list_tools()

    read_tool = next(tool for tool in tools if tool.name == "read_web_snapshot")
    assert "expected_bundle_sha256" in read_tool.inputSchema["required"]
    assert "bundle_receipt" in read_tool.inputSchema["required"]


@pytest.mark.asyncio
async def test_read_rejects_bundle_digest_not_attested_by_extraction():
    payload = b'{"schema_version":1,"sources":[]}'
    requests: list[httpx.Request] = []
    objects = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: requests.append(request)
            or httpx.Response(200, content=payload)
        )
    )
    async with objects:
        with pytest.raises(ToolFailure) as caught:
            await read_web_fragments_impl(
                ReadWebFragmentsRequest(
                    bundle_url="https://objects.test/get?signature=secret",
                    expected_bundle_sha256=hashlib.sha256(payload).hexdigest(),
                    bundle_receipt="v1." + "A" * 43,
                    source_ids=["a" * 64],
                ),
                objects,
                bundle_receipt_key=b"server-only-key",
            )

    assert caught.value.code == "BUNDLE_RECEIPT_INVALID"
    assert requests == []
