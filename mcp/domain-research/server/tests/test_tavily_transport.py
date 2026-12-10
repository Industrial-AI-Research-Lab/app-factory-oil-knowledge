import asyncio
import gzip

import httpx
import pytest

from app.errors import ToolFailure
from app.web_source_transport import extract_from_tavily


class DelayedStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        await asyncio.sleep(0.02)
        yield b"{}"


async def extract(outcome, **kwargs):
    def respond(http_request):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        return await extract_from_tavily(
            ["https://x.test/1"],
            "basic",
            client,
            api_key="k",
            base_url="https://api.tavily.test",
            request_id="req",
            **kwargs,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 404, 422])
async def test_extract_client_error_is_a_rejection_naming_the_status(status):
    with pytest.raises(ToolFailure) as caught:
        await extract(httpx.Response(status, json={}))

    assert caught.value.code == "PROVIDER_REJECTED"
    assert f"(HTTP {status})" in caught.value.public_message


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [500, 503])
async def test_extract_server_error_is_unavailable_naming_the_status(status):
    with pytest.raises(ToolFailure) as caught:
        await extract(httpx.Response(status, json={}))

    assert caught.value.code == "PROVIDER_UNAVAILABLE"
    assert f"(HTTP {status})" in caught.value.public_message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (httpx.Response(401, json={}), "PROVIDER_AUTH"),
        (httpx.Response(403, json={}), "PROVIDER_AUTH"),
        (httpx.Response(429, json={}), "PROVIDER_RATE_LIMIT"),
        (httpx.ConnectError("down"), "PROVIDER_UNAVAILABLE"),
        (httpx.ReadTimeout("slow"), "PROVIDER_TIMEOUT"),
        (
            httpx.Response(
                200,
                content=gzip.compress(b"{}"),
                headers={"Content-Encoding": "gzip"},
            ),
            "PROVIDER_RESPONSE_INVALID",
        ),
        (httpx.Response(200, content=b"[]"), "PROVIDER_RESPONSE_INVALID"),
        (httpx.Response(200, content=b"not json"), "PROVIDER_RESPONSE_INVALID"),
    ],
)
async def test_extract_maps_provider_outcomes_like_search(outcome, code):
    with pytest.raises(ToolFailure) as caught:
        await extract(outcome)

    assert caught.value.code == code
    assert caught.value.public_message.startswith("Extract provider")


@pytest.mark.asyncio
async def test_extract_rejects_a_body_above_its_byte_limit(monkeypatch):
    from app import web_source_transport

    monkeypatch.setattr(web_source_transport, "MAX_EXTRACT_RESPONSE_BYTES", 1)

    with pytest.raises(ToolFailure) as caught:
        await extract(httpx.Response(200, json={"results": []}))

    assert caught.value.code == "PROVIDER_RESPONSE_TOO_LARGE"


@pytest.mark.asyncio
async def test_extract_enforces_its_total_deadline():
    with pytest.raises(ToolFailure) as caught:
        await extract(
            httpx.Response(200, stream=DelayedStream()), timeout_seconds=0.001
        )

    assert caught.value.code == "PROVIDER_TIMEOUT"
