from datetime import date

import pytest

from app.config import Settings
from app.models import WebSearchRequest
from app.publication_dates import publication_date
from app.tavily import TavilyClient
from app.web_source_normalization import sources_from_provider

KEY = "test-bundle-receipt-key-000000000000"


def settings():
    return Settings(
        host="127.0.0.1",
        port=8003,
        tavily_api_key="test-key",
        bundle_receipt_key=KEY,
        tavily_base_url="https://api.tavily.test",
    )


def rows():
    return {
        "results": [
            {
                "title": "in",
                "url": "https://x.test/in",
                "content": "a",
                "score": 0.9,
                "published_date": "2026-09-05",
            },
            {
                "title": "out",
                "url": "https://x.test/out",
                "content": "b",
                "score": 0.8,
                "published_date": "2026-01-05",
            },
            {
                "title": "undated",
                "url": "https://x.test/undated",
                "content": "c",
                "score": 0.7,
                "published_date": None,
            },
        ]
    }


def request():
    return WebSearchRequest(
        query="digital twin", start_date="2026-09-01", end_date="2026-09-30"
    )


@pytest.mark.asyncio
async def test_search_returns_every_row_and_disables_provider_filter(
    tavily_transport,
):
    tavily_transport.response = rows()
    result = await TavilyClient(settings(), tavily_transport.client).search(
        request(), request_id="r1"
    )
    assert [row.title for row in result.results] == ["in", "out", "undated"]
    assert result.results[2].published_date is None
    sent = tavily_transport.json_request()
    assert sent["filter_by_published_date"] is False
    assert sent["start_date"] == "2026-09-01"


@pytest.mark.asyncio
async def test_search_without_date_filter_still_respects_max_results(tavily_transport):
    tavily_transport.response = rows()
    result = await TavilyClient(settings(), tavily_transport.client).search(
        WebSearchRequest(query="digital twin", max_results=2),
        request_id="r1",
    )
    assert len(result.results) == 2


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-09-05", date(2026, 9, 5)),
        ("2026-09-05T10:00:00Z", date(2026, 9, 5)),
        ("2026-09-05T23:30:00-05:00", date(2026, 9, 6)),
        ("2026-09-05T10:00:00", date(2026, 9, 5)),
        ("Wed, 11 Mar 2026 10:00:00 GMT", date(2026, 3, 11)),
    ],
)
def test_date_reads_iso_dates_datetimes_and_rfc_2822(value, expected):
    assert publication_date(value) == expected


OUT_OF_RANGE_UTC = ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"]


@pytest.mark.parametrize(
    "value", [None, "", "   ", "yesterday", "2026-02-30", "Z", *OUT_OF_RANGE_UTC]
)
def test_date_without_a_readable_date_is_none(value):
    assert publication_date(value) is None


@pytest.mark.asyncio
async def test_search_keeps_a_row_with_an_unreadable_date_undated(tavily_transport):
    response = rows()
    response["results"][0]["published_date"] = "yesterday"
    tavily_transport.response = response
    result = await TavilyClient(settings(), tavily_transport.client).search(
        WebSearchRequest(query="digital twin"), request_id="r1"
    )
    assert (result.results[0].title, result.results[0].published_date) == (
        "in",
        None,
    )


def extract_payload(published):
    return {
        "results": [
            {
                "url": "https://source.test/a",
                "raw_content": "body",
                "published_date": published,
            }
        ]
    }


@pytest.mark.parametrize("published", ["yesterday", *OUT_OF_RANGE_UTC])
def test_extract_saves_a_page_with_an_unreadable_date_undated(published):
    sources, failures = sources_from_provider(
        extract_payload(published), {"https://source.test/a"}
    )
    assert sources[0]["published_date"] is None
    assert failures == []
