import pytest
from fastmcp import Client
from quote_test_support import TEXT, arguments, bundle_bytes

from app.server import mcp


async def call(payload, **changes):
    async with Client(mcp) as client:
        result = await client.call_tool(
            "sign_snapshot_quotes",
            arguments(payload, **changes),
            raise_on_error=False,
        )
    assert result.is_error is False
    return result.structured_content


@pytest.mark.asyncio
async def test_tool_returns_signed_quotes(httpx_mock):
    payload = bundle_bytes()
    httpx_mock.add_response(
        method="GET", url="https://objects.test/bundle", content=payload
    )
    result = await call(payload)
    assert result["status"] == "ok"
    assert result["quotes"][0]["quote"] == TEXT[14:90]
    assert result["quotes"][0]["quote_receipt"].startswith("v1.")


@pytest.mark.asyncio
async def test_tool_signs_a_verbatim_quote_next_to_a_span(httpx_mock):
    payload = bundle_bytes()
    httpx_mock.add_response(
        method="GET", url="https://objects.test/bundle", content=payload
    )
    quote = "Padding sentence for long spans."
    result = await call(payload, quotes=[{"start": 14, "end": 90}, {"quote": quote}])
    assert [item["quote"] for item in result["quotes"]] == [TEXT[14:90], quote]
    assert result["quotes"][1]["start"] == TEXT.find(quote)


@pytest.mark.asyncio
async def test_tool_names_the_malformed_span(httpx_mock):
    result = await call(
        bundle_bytes(), quotes=[{"start": 0, "end": 40}, {"start": 0, "end": 5}]
    )
    assert result["status"] == "error"
    assert result["error"]["code"] == "INPUT_INVALID"
    assert result["error"]["path"] == "$.quotes[1]"
    assert httpx_mock.get_requests() == []


def envelope(result):
    return (result["status"], result["error"]["code"], result["error"]["path"])


@pytest.mark.asyncio
async def test_tool_names_an_empty_quote_item(httpx_mock):
    result = await call(bundle_bytes(), quotes=[{}])
    assert envelope(result) == ("error", "INPUT_INVALID", "$.quotes[0]")
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_tool_names_a_quote_item_given_as_a_list(httpx_mock):
    result = await call(bundle_bytes(), quotes=[[0, 40]])
    assert envelope(result) == ("error", "INPUT_INVALID", "$.quotes[0]")
    assert httpx_mock.get_requests() == []


@pytest.mark.asyncio
async def test_tool_names_an_unknown_source_after_download(httpx_mock):
    payload = bundle_bytes()
    httpx_mock.add_response(
        method="GET", url="https://objects.test/bundle", content=payload
    )
    result = await call(payload, source_id="c" * 64)
    assert result["error"]["path"] == "$.source_id"
    assert "detail" not in result["error"]


@pytest.mark.asyncio
async def test_tool_schema_bounds_spans_and_states_offset_units():
    async with Client(mcp) as client:
        tool = next(
            t for t in await client.list_tools() if t.name == "sign_snapshot_quotes"
        )
    quotes = tool.inputSchema["properties"]["quotes"]
    assert (quotes["minItems"], quotes["maxItems"]) == (1, 4)
    assert set(tool.inputSchema["required"]) == {
        "bundle_url",
        "expected_bundle_sha256",
        "bundle_receipt",
        "source_id",
        "quotes",
    }
    assert "code point" in tool.description


@pytest.mark.asyncio
async def test_tool_signs_a_quote_retyped_without_invisible_characters(httpx_mock):
    text = (
        "Компания планирует создать цифровые модели для\u00a0всех активов "
        "и\u00a0процессов,\n а\u00a0также интегри\u00adровать их в контур управления. "
        + "Padding sentence for long spans. " * 50
    )
    payload = bundle_bytes(text=text)
    httpx_mock.add_response(
        method="GET", url="https://objects.test/bundle", content=payload
    )
    retyped = (
        "Компания планирует создать цифровые модели для всех активов и процессов, "
        "а также интегрировать их в контур управления."
    )

    result = await call(payload, quotes=[{"quote": retyped}])

    signed = result["quotes"][0]
    assert signed["start"] == 0
    assert signed["quote"] == text[: signed["end"]]
    assert signed["quote"].endswith("контур управления.")
    assert "\u00ad" in signed["quote"]


@pytest.mark.asyncio
async def test_tool_still_rejects_a_quote_that_differs_in_words(httpx_mock):
    payload = bundle_bytes()
    httpx_mock.add_response(
        method="GET", url="https://objects.test/bundle", content=payload
    )

    result = await call(
        payload, quotes=[{"quote": "NASA said the Orion rocket passed"}]
    )

    assert result["status"] == "error"
    assert result["error"]["code"] == "INPUT_INVALID"
    assert result["error"]["path"] == "$.quotes[0]"
