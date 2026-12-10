import pytest
from app.server import mcp
from fastmcp import Client


@pytest.mark.asyncio
async def test_snapshot_reader_preserves_origin_validation_error():
    async with Client(mcp) as client:
        result = await client.call_tool(
            "read_web_snapshot",
            {
                "bundle_url": "https://evil.test/bundle",
                "expected_bundle_sha256": "0" * 64,
                "bundle_receipt": "v1." + "A" * 43,
                "source_ids": ["a" * 64],
            },
        )

    assert result.is_error is False
    assert set(result.structured_content) == {"status", "request_id", "error"}
    assert result.structured_content["status"] == "error"
    assert result.structured_content["error"] == {
        "code": "URL_HOST_INVALID",
        "message": "Signed object URL origin is not allowed",
    }


@pytest.mark.asyncio
async def test_news_finalizer_returns_structured_schema_error_for_null_decisions():
    async with Client(mcp) as client:
        result = await client.call_tool(
            "finalize_news_research",
            {
                "brief": {},
                "decisions": None,
                "critique": {},
                "source_bundle_url": "https://objects.test/source-bundle",
                "expected_bundle_sha256": "0" * 64,
                "bundle_receipt": "v1." + "A" * 43,
                "upload_url": "https://objects.test/news-result",
            },
            raise_on_error=False,
        )

    assert result.is_error is False
    assert result.structured_content["status"] == "error"
    assert result.structured_content["error"]["code"] == "NEWS_SCHEMA_INVALID"
