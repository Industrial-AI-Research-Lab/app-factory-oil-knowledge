import asyncio
import hashlib

import httpx
import pytest
from app.errors import ToolFailure
from app.server import mcp
from app.web_source_transport import download_bundle
from fastmcp import Client
from test_web_snapshot import Transports, evidence_for, request, snapshot


class StubTransport:
    def __init__(self, responses: dict[tuple[str, str], httpx.Response]) -> None:
        self.responses = responses
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        return self.responses.get(
            (request.method, str(request.url)), httpx.Response(404)
        )


@pytest.mark.asyncio
async def test_signed_object_failure_returns_stable_error():
    objects = StubTransport(
        {
            ("GET", "https://objects.test/get?signature=secret-value"): httpx.Response(
                503
            )
        }
    )
    async with objects.client:
        with pytest.raises(ToolFailure) as caught:
            await download_bundle(
                objects.client,
                "https://objects.test/get?signature=secret-value",
                max_bytes=100,
                expected_sha256="0" * 64,
            )

    assert caught.value.code == "SOURCE_DOWNLOAD_FAILED"


@pytest.mark.asyncio
async def test_snapshot_reader_translates_raw_wire_errors_to_structured_input_error():
    async with Client(mcp) as client:
        result = await client.call_tool(
            "read_web_snapshot",
            {
                "bundle_url": "https://objects.test/get",
                "source_ids": ["a"],
                "start": "bad",
                "unexpected": True,
            },
        )

    assert result.is_error is False
    assert set(result.structured_content) == {"status", "request_id", "error"}
    assert result.structured_content["status"] == "error"
    assert len(result.structured_content["request_id"]) == 32
    assert result.structured_content["error"]["code"] == "INPUT_INVALID"


@pytest.mark.asyncio
async def test_signed_bundle_download_enforces_total_deadline():
    class DelayedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(0.02)
            yield b"x"

    delayed = StubTransport(
        {
            ("GET", "https://objects.test/get?signature=secret"): httpx.Response(
                200, stream=DelayedStream()
            )
        }
    )
    async with delayed.client:
        with pytest.raises(ToolFailure) as caught:
            await download_bundle(
                delayed.client,
                "https://objects.test/get?signature=secret",
                max_bytes=10,
                expected_sha256="0" * 64,
                timeout_seconds=0.001,
            )
    assert caught.value.code == "SOURCE_DOWNLOAD_FAILED"


@pytest.mark.asyncio
async def test_signed_bundle_download_rejects_encoded_response():
    encoded = StubTransport(
        {
            ("GET", "https://objects.test/get?signature=secret"): httpx.Response(
                200, headers={"Content-Encoding": "gzip"}
            )
        }
    )
    async with encoded.client:
        with pytest.raises(ToolFailure) as caught:
            await download_bundle(
                encoded.client,
                "https://objects.test/get?signature=secret",
                max_bytes=10,
                expected_sha256="0" * 64,
            )
    assert caught.value.code == "SOURCE_ENCODING_UNSUPPORTED"


@pytest.mark.asyncio
async def test_snapshot_returns_bounded_previews_and_media_type():
    url = "https://x.test/0"
    result = await snapshot(Transports(), request(evidence_for([url])))

    assert result.media_type == "application/json"
    assert result.previews == [
        {
            "source_id": hashlib.sha256(url.encode()).hexdigest(),
            "text": f"Body of {url}",
            "truncated": False,
        }
    ]
