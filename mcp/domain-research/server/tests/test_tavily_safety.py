import asyncio
import gzip
import json

import httpx
import pytest
from app.errors import ToolFailure
from app.models import WebSearchRequest


class DelayedStream(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self._content = content

    async def __aiter__(self):
        await asyncio.sleep(0.02)
        yield self._content


@pytest.mark.asyncio
async def test_search_enforces_total_provider_deadline(
    tavily_transport,
    monkeypatch,
):
    payload = json.dumps(tavily_transport.response).encode()
    tavily_transport.response_stream = DelayedStream(payload)
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "0.001")

    with pytest.raises(ToolFailure) as caught:
        await tavily_transport.search(WebSearchRequest(query="polymer flooding"))

    assert caught.value.code == "PROVIDER_TIMEOUT"


@pytest.mark.asyncio
async def test_search_rejects_provider_response_above_byte_limit(
    tavily_transport,
    monkeypatch,
):
    payload = json.dumps(tavily_transport.response).encode()
    tavily_transport.raw_content = payload
    monkeypatch.setenv("MAX_SEARCH_RESPONSE_BYTES", str(len(payload) - 1))

    with pytest.raises(ToolFailure) as caught:
        await tavily_transport.search(WebSearchRequest(query="polymer flooding"))

    assert caught.value.code == "PROVIDER_RESPONSE_TOO_LARGE"


@pytest.mark.asyncio
async def test_search_accepts_provider_response_at_byte_limit(
    tavily_transport,
    monkeypatch,
):
    payload = json.dumps(tavily_transport.response).encode()
    tavily_transport.raw_content = payload
    monkeypatch.setenv("MAX_SEARCH_RESPONSE_BYTES", str(len(payload)))

    result = await tavily_transport.search(WebSearchRequest(query="polymer flooding"))

    assert result.results[0].title == "Digital optimization of polymer flooding"


@pytest.mark.asyncio
async def test_search_rejects_encoded_provider_response(tavily_transport):
    tavily_transport.response_headers["Content-Encoding"] = "gzip"
    tavily_transport.raw_content = gzip.compress(
        json.dumps(tavily_transport.response).encode()
    )

    with pytest.raises(ToolFailure) as caught:
        await tavily_transport.search(WebSearchRequest(query="polymer flooding"))

    assert caught.value.code == "PROVIDER_RESPONSE_INVALID"


@pytest.mark.asyncio
async def test_search_rejects_provider_result_list_above_global_limit(
    tavily_transport,
):
    first_result = tavily_transport.response["results"][0]
    tavily_transport.response["results"] = [
        {**first_result, "url": f"https://example.test/{index}"} for index in range(21)
    ]

    with pytest.raises(ToolFailure) as caught:
        await tavily_transport.search(
            WebSearchRequest(query="polymer flooding", max_results=20)
        )

    assert caught.value.code == "PROVIDER_RESPONSE_INVALID"


@pytest.mark.asyncio
async def test_search_keeps_its_own_request_id_when_provider_sends_none(
    tavily_transport,
):
    del tavily_transport.response["request_id"]

    result = await tavily_transport.search(
        WebSearchRequest(query="polymer flooding"), request_id="call-own"
    )

    assert result.request_id == "call-own"
    assert result.provider_request_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider_request_id",
    [
        "",
        "   ",
        "safe\n[FORGED] status=ok",
        "safe\r[FORGED] status=ok",
        "safe\tstatus=ok",
        "safe\x1bstatus=ok",
        "safe\x7fstatus=ok",
        "safe\u2028status=ok",
        "x" * 201,
    ],
)
async def test_search_replaces_unsafe_provider_request_id(
    tavily_transport,
    provider_request_id,
):
    tavily_transport.response["request_id"] = provider_request_id

    result = await tavily_transport.search(
        WebSearchRequest(query="polymer flooding"), request_id="call-safe"
    )

    assert result.request_id == "call-safe"
    assert result.provider_request_id is None
