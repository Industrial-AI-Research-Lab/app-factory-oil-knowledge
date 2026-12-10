import json

import pytest
from app.errors import ToolFailure
from app.search_evidence import issue_search_receipt
from news_test_support import (
    BUNDLE_RECEIPT_KEY,
    SOURCE_A,
    NewsObjectTransport,
    bundle_bytes,
)


@pytest.fixture(autouse=True)
def tavily_key(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")


def dated_bundle(page_date=None, search_date="2026-09-10"):
    bundle = json.loads(bundle_bytes())
    source = bundle["sources"][0]
    evidence = {
        "request_id": "search-1",
        "source_id": source["source_id"],
        "url": source["url"],
        "published_date": search_date,
    }
    source.update(
        published_date=page_date,
        search_published_date=search_date,
        search_request_id="search-1",
        search_receipt=issue_search_receipt(evidence, BUNDLE_RECEIPT_KEY),
    )
    return json.dumps(bundle).encode()


def critique(assessment="accepted"):
    return {
        "correction_cycle": 1,
        "notes": [],
        "date_assessments": [
            {
                "source_id": SOURCE_A,
                "assessment": assessment,
                "reason": "Search metadata supports this date; page date is absent",
            }
        ],
    }


@pytest.mark.asyncio
async def test_search_date_limitation_is_stated_in_russian():
    transport = NewsObjectTransport(dated_bundle())
    async with transport.client:
        await transport.finalize(critique=critique())
    saved = json.loads(transport.uploaded_bytes())
    source = next(row for row in saved["publications"] if row["source_id"] == SOURCE_A)

    assert source["date_limitation"] == (
        "Дата публикации взята из метаданных поиска, а не со страницы; "
        "надёжность ниже."
    )


@pytest.mark.asyncio
async def test_accepted_search_date_keeps_extract_date_and_provenance():
    transport = NewsObjectTransport(dated_bundle())
    async with transport.client:
        result = await transport.finalize(critique=critique())
    saved = json.loads(transport.uploaded_bytes())
    source = next(row for row in saved["publications"] if row["source_id"] == SOURCE_A)
    assert result.publication_count == 2
    assert source["published_date"] is None
    assert source["search_published_date"] == "2026-09-10"
    assert source["selected_published_date"] == "2026-09-10"
    assert source["date_basis"] == "search"
    assert source["date_limitation"]
    assert source["date_limitation"] in source["limitations"]
    assert result.publication_dates == [
        {
            key: row[key]
            for key in (
                "source_id",
                "published_date",
                "search_published_date",
                "selected_published_date",
                "date_basis",
                "date_limitation",
            )
        }
        for row in saved["publications"]
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case,code",
    [
        ("conflict", "NEWS_DATE_CONFLICT"),
        ("forged", "INPUT_INVALID"),
        ("duplicate", "NEWS_ID_DUPLICATE"),
        ("unknown", "NEWS_CRITIQUE_INVALID"),
        ("rejected", "NEWS_DATE_UNCONFIRMED"),
        ("missing", "NEWS_DATE_UNCONFIRMED"),
        ("empty_reason", "NEWS_SCHEMA_INVALID"),
        ("wrong_type", "NEWS_SCHEMA_INVALID"),
    ],
)
async def test_invalid_date_provenance_never_uploads_result(case, code):
    bundle = json.loads(dated_bundle())
    review = critique()
    source = bundle["sources"][0]
    if case == "conflict":
        source["published_date"] = "2026-09-11"
    elif case == "forged":
        source["search_published_date"] = "2026-09-12"
    elif case == "duplicate":
        review["date_assessments"] *= 2
    elif case == "unknown":
        review["date_assessments"][0]["source_id"] = "0" * 64
    elif case == "rejected":
        review["date_assessments"][0]["assessment"] = "rejected"
    elif case == "missing":
        del review["date_assessments"]
    elif case == "empty_reason":
        review["date_assessments"][0]["reason"] = " "
    else:
        review["date_assessments"] = {}
    transport = NewsObjectTransport(json.dumps(bundle).encode())
    async with transport.client:
        with pytest.raises(ToolFailure) as error:
            await transport.finalize(critique=review)
    assert error.value.code == code
    assert all(request.method != "PUT" for request in transport.requests)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page,search,start,end,accepted,basis",
    [
        (None, "2026-09-01", "2026-09-01", None, True, "search"),
        (None, "2026-09-30", None, "2026-09-30", True, "search"),
        (None, "2026-08-31", "2026-09-01", None, False, None),
        (None, "2026-10-01", None, "2026-09-30", False, None),
        (None, None, "2026-09-01", None, False, None),
        (None, None, None, None, True, None),
        ("2026-09-10", "2026-09-10", "2026-09-01", None, True, "extract"),
        ("2026-09-10", None, "2026-09-01", None, True, "extract"),
    ],
)
async def test_date_boundaries_and_page_precedence(
    page, search, start, end, accepted, basis
):
    from news_test_support import approved_brief

    brief = approved_brief()
    brief.update(start_date=start, end_date=end)
    transport = NewsObjectTransport(dated_bundle(page, search))
    async with transport.client:
        if accepted:
            result = await transport.finalize(brief=brief, critique=critique())
            assert result.publication_count == 2
            saved = json.loads(transport.uploaded_bytes())
            source = next(
                row for row in saved["publications"] if row["source_id"] == SOURCE_A
            )
            assert source["date_basis"] == basis
            assert source["published_date"] == page
        else:
            with pytest.raises(ToolFailure) as error:
                await transport.finalize(brief=brief, critique=critique())
            assert error.value.code == "NEWS_BRIEF_MISMATCH"
            assert all(request.method != "PUT" for request in transport.requests)
