import pytest
from app.server import mcp
from app.web_source_normalization import sources_from_provider
from fastmcp import Client


@pytest.mark.parametrize(
    "row",
    [
        {"url": "https://source.test/a", "published_date": 1, "raw_content": "x"},
        {"published_date": None, "raw_content": "x"},
    ],
)
def test_provider_success_rows_with_wrong_typed_fields_fail_closed(row):
    sources, failures = sources_from_provider(
        {"results": [row], "failed_results": []},
        {"https://source.test/a"},
    )

    assert sources == []
    assert [(item["url"], item["code"]) for item in failures] == [
        ("https://source.test/a", "PROVIDER_RESPONSE_INVALID")
    ]


@pytest.mark.asyncio
async def test_raw_snapshot_read_requires_bundle_checksum():
    async with Client(mcp) as client:
        result = await client.call_tool(
            "read_web_snapshot",
            {
                "bundle_url": "https://objects.test/get",
                "source_ids": ["a"],
            },
        )

    assert result.is_error is False
    assert result.structured_content["status"] == "error"
    assert result.structured_content["error"]["code"] == "INPUT_INVALID"
