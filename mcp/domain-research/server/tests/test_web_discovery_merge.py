import hashlib
from datetime import date

import pytest
from discovery_test_support import KEY, discover, plan, row

from app.search_evidence import verify_search_evidence
from app.web_discovery_merge import dedupe_key

WINDOW = {"start_date": "2026-09-01", "end_date": "2026-09-30"}


def source_id(url):
    return hashlib.sha256(url.encode()).hexdigest()


def only(result):
    assert len(result.candidates) == 1
    return result.candidates[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("dated_query", ["query 1", "query 2"])
async def test_representative_takes_the_date_whichever_query_saw_it_first(
    dated_query,
):
    undated_query = "query 2" if dated_query == "query 1" else "query 1"
    result, _ = await discover(
        {
            undated_query: {"results": [row("https://x.test/a", 0.9, None)]},
            dated_query: {"results": [row("https://x.test/a", 0.1, "2026-09-05")]},
        },
        **WINDOW,
    )
    candidate = only(result)
    assert candidate.published_date == date(2026, 9, 5)
    assert candidate.date_status == "in_window"
    assert candidate.best_score == 0.9
    assert candidate.matched_query_ids == ["q01", "q02"]


@pytest.mark.asyncio
async def test_representative_among_dated_rows_is_the_higher_score():
    result, _ = await discover(
        {
            "query 1": {
                "results": [
                    row("https://x.test/a?utm_source=a", 0.2, "2026-09-03"),
                    row("https://x.test/a?utm_source=b", 0.7, "2026-09-09"),
                ]
            }
        },
        **WINDOW,
    )
    candidate = only(result)
    assert candidate.url == "https://x.test/a?utm_source=b"
    assert candidate.published_date == date(2026, 9, 9)


@pytest.mark.asyncio
async def test_equal_scores_pick_the_lexicographically_first_url():
    result, _ = await discover(
        {
            "query 1": {"results": [row("https://x.test/a?utm_medium=z", 0.5)]},
            "query 2": {"results": [row("https://x.test/a?utm_medium=b", 0.5)]},
        }
    )
    assert only(result).url == "https://x.test/a?utm_medium=b"


@pytest.mark.asyncio
@pytest.mark.parametrize("other_date", ["2026-09-05", None])
async def test_url_seen_out_of_window_and_otherwise_is_dropped_as_conflict(
    other_date,
):
    result, _ = await discover(
        {
            "query 1": {"results": [row("https://x.test/a", published="2026-01-05")]},
            "query 2": {
                "results": [
                    row("https://x.test/a", published=other_date),
                    row("https://x.test/b"),
                ]
            },
        },
        **WINDOW,
    )
    assert [candidate.url for candidate in result.candidates] == ["https://x.test/b"]
    assert result.stats.dropped_conflict == 1
    assert result.stats.dropped_out_of_window == 1
    assert result.stats.unique_rows == 1


@pytest.mark.asyncio
async def test_undated_rows_are_all_kept_as_unknown():
    result, _ = await discover(
        {
            "query 1": {
                "results": [
                    row(f"https://x.test/{n}", published=None) for n in range(3)
                ]
            }
        },
        **WINDOW,
    )
    assert [candidate.date_status for candidate in result.candidates] == ["unknown"] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("published", ["", "yesterday", "2026-02-30"])
async def test_unparsable_date_keeps_the_row_undated_and_counts_it(published):
    result, _ = await discover(
        {"query 1": {"results": [row("https://x.test/a", published=published)]}},
        **WINDOW,
    )
    assert only(result).published_date is None
    assert result.stats.raw_rows == 1


@pytest.mark.asyncio
async def test_iso_datetime_with_zulu_suffix_counts_as_in_window():
    result, _ = await discover(
        {
            "query 1": {
                "results": [row("https://x.test/a", published="2026-09-05T10:00:00Z")]
            }
        },
        **WINDOW,
    )
    assert only(result).published_date == date(2026, 9, 5)


@pytest.mark.asyncio
async def test_tracking_parameter_variants_merge_under_one_signed_candidate():
    result, _ = await discover(
        {
            "query 1": {"results": [row("https://x.test/a?id=7&utm_source=tg", 0.9)]},
            "query 2": {"results": [row("https://x.test/a?id=7", 0.4)]},
        }
    )
    candidate = only(result)
    assert candidate.url == "https://x.test/a?id=7&utm_source=tg"
    assert candidate.source_id == source_id("https://x.test/a?id=7&utm_source=tg")
    assert candidate.matched_query_ids == ["q01", "q02"]
    assert result.stats.dedupe_merged == 1
    verify_search_evidence(
        {
            "request_id": "disc-1",
            "source_id": candidate.source_id,
            "url": candidate.url,
            "published_date": candidate.published_date.isoformat(),
            "search_receipt": candidate.search_receipt,
        },
        KEY,
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://x.test/a?utm_campaign=x",
        "https://x.test/a?UTM_Source=x",
        "https://x.test/a?fbclid=1",
        "https://x.test/a?yclid=1",
        "https://x.test/a?gclid=1",
        "https://x.test/a?_ga=1",
        "https://x.test/a?utm_source=1&gclid=2",
    ],
)
def test_dedupe_key_drops_tracking_parameters(url):
    assert dedupe_key(url) == "https://x.test/a"


@pytest.mark.parametrize(
    "url", ["https://x.test/a?utm=1", "https://x.test/a?page=2", "https://x.test/b"]
)
def test_dedupe_key_keeps_other_parameters_and_paths(url):
    assert dedupe_key(url) != "https://x.test/a"


def test_dedupe_key_keeps_parameter_order_and_drops_fragment():
    assert (
        dedupe_key("https://x.test/a?b=2&utm_id=9&a=1#top")
        == "https://x.test/a?b=2&a=1"
    )


@pytest.mark.asyncio
async def test_fragment_only_variants_are_one_source_not_a_dedupe_merge():
    result, _ = await discover(
        {
            "query 1": {"results": [row("https://x.test/a#one")]},
            "query 2": {"results": [row("https://x.test/a#two")]},
        }
    )
    assert only(result).url == "https://x.test/a"
    assert result.stats.dedupe_merged == 0


@pytest.mark.asyncio
async def test_excluded_source_ids_are_dropped_before_merge():
    result, _ = await discover(
        {
            "query 1": {"results": [row("https://x.test/a"), row("https://x.test/b")]},
            "query 2": {"results": [row("https://x.test/a")]},
        },
        exclude_source_ids=[source_id("https://x.test/a")],
    )
    assert [candidate.url for candidate in result.candidates] == ["https://x.test/b"]
    assert result.stats.dropped_excluded == 2
    assert result.stats.raw_rows == 3


@pytest.mark.asyncio
async def test_excluding_one_tracking_variant_drops_its_whole_dedupe_group():
    result, _ = await discover(
        {
            "query 1": {
                "results": [
                    row("https://x.test/a?id=7&utm_source=tg"),
                    row("https://x.test/b"),
                ]
            },
            "query 2": {"results": [row("https://x.test/a?id=7&gclid=1")]},
        },
        exclude_source_ids=[source_id("https://x.test/a?id=7&utm_source=tg")],
    )
    assert [candidate.url for candidate in result.candidates] == ["https://x.test/b"]
    assert result.stats.dropped_excluded == 2
    assert result.stats.dedupe_merged == 0


@pytest.mark.asyncio
async def test_excluded_group_rows_count_as_excluded_not_out_of_window():
    result, _ = await discover(
        {
            "query 1": {"results": [row("https://x.test/a", published="2026-01-05")]},
            "query 2": {"results": [row("https://x.test/a?utm_id=1")]},
        },
        exclude_source_ids=[source_id("https://x.test/a")],
        **WINDOW,
    )
    assert result.candidates == []
    assert result.stats.dropped_excluded == 2
    assert (result.stats.dropped_out_of_window, result.stats.dropped_conflict) == (0, 0)


@pytest.mark.asyncio
async def test_excluded_source_ids_matching_nothing_change_nothing():
    result, _ = await discover(
        {"query 1": {"results": [row("https://x.test/a")]}},
        exclude_source_ids=["0" * 64],
    )
    assert only(result).url == "https://x.test/a"
    assert result.stats.dropped_excluded == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(("unique", "returned"), [(400, 400), (401, 400)])
async def test_default_cap_returns_at_most_four_hundred_candidates(unique, returned):
    texts = [f"query {index}" for index in range(1, 22)]
    urls = [f"https://x.test/{n}" for n in range(unique)]
    responses = {
        text: {"results": [row(url) for url in urls[index * 20 : index * 20 + 20]]}
        for index, text in enumerate(texts)
    }
    result, _ = await discover(responses, plan=plan(texts))
    assert result.stats.unique_rows == unique
    assert result.stats.returned == returned
    assert len(result.candidates) == returned
