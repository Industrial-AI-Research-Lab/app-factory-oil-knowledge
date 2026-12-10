import json
from datetime import date, timedelta
from itertools import pairwise

import httpx
import pytest
from discovery_test_support import plan_payload, row, settings

from app.errors import ToolFailure
from app.query_plan import QueryPlan
from app.web_discovery import DiscoveryRequest, discover_web_sources_impl
from app.web_discovery_request import discovery_request, planned_searches

YEAR = {"start_date": "2025-09-27", "end_date": "2026-09-26"}


def sliced_plan(time_slices="quarter"):
    return QueryPlan.model_validate({**plan_payload(), "time_slices": time_slices})


def windows(request, query_id="q01"):
    return [
        (search.request.start_date, search.request.end_date)
        for search in planned_searches(request)
        if search.query_id == query_id
    ]


def request_for(time_slices="quarter", **period):
    return DiscoveryRequest(plan=sliced_plan(time_slices), **period)


class SliceTransport:
    def __init__(self, responses):
        self.responses = responses
        self.requests = []
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request):
        payload = json.loads(request.content)
        self.requests.append(payload)
        answer = self.responses.get(
            (payload["query"], payload["start_date"]), {"results": []}
        )
        if isinstance(answer, int):
            return httpx.Response(answer, json={})
        return httpx.Response(200, json=answer)


async def discover(responses, request):
    transport = SliceTransport(responses)
    async with transport.client:
        result = await discover_web_sources_impl(
            request, transport.client, settings=settings(), request_id="disc-1"
        )
    return result, transport


def test_quarter_splits_a_twelve_month_window_into_four_consecutive_windows():
    spans = windows(request_for(**YEAR))
    assert len(spans) == 4
    assert spans[0][0] == date(2025, 9, 27) and spans[-1][1] == date(2026, 9, 26)
    for (_, end), (start, _) in pairwise(spans):
        assert start == end + timedelta(days=1)
    assert all((end - start).days + 1 <= 92 for start, end in spans)


def test_every_slice_has_its_own_request_id_under_the_plan_query_id():
    searches = [s for s in planned_searches(request_for(**YEAR)) if s.query_id == "q02"]
    assert [search.request_id("disc-1") for search in searches] == [
        "disc-1.q02.0",
        "disc-1.q02.1",
        "disc-1.q02.2",
        "disc-1.q02.3",
    ]


def test_none_sends_one_search_over_the_whole_window():
    assert windows(request_for("none", **YEAR)) == [
        (date(2025, 9, 27), date(2026, 9, 26))
    ]


def test_quarter_leaves_a_window_shorter_than_120_days_whole():
    period = {"start_date": "2026-01-01", "end_date": "2026-04-29"}
    assert windows(request_for(**period)) == [(date(2026, 1, 1), date(2026, 4, 29))]


def test_quarter_splits_a_window_of_exactly_120_days_in_two():
    period = {"start_date": "2026-01-01", "end_date": "2026-04-30"}
    assert windows(request_for(**period)) == [
        (date(2026, 1, 1), date(2026, 3, 1)),
        (date(2026, 3, 2), date(2026, 4, 30)),
    ]


@pytest.mark.parametrize(
    "period",
    [{}, {"start_date": "2025-01-01"}, {"end_date": "2026-09-26"}],
)
def test_open_window_is_one_slice_whatever_the_mode(period):
    for mode in ("quarter", "month"):
        assert len(windows(request_for(mode, **period))) == 1


def test_month_follows_calendar_months_clipped_to_the_window():
    period = {"start_date": "2026-01-15", "end_date": "2026-03-10"}
    assert windows(request_for("month", **period)) == [
        (date(2026, 1, 15), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 2, 28)),
        (date(2026, 3, 1), date(2026, 3, 10)),
    ]


def test_month_inside_one_calendar_month_is_one_slice():
    period = {"start_date": "2026-02-03", "end_date": "2026-02-05"}
    assert len(windows(request_for("month", **period))) == 1


def test_sixteen_calendar_months_stay_calendar_months():
    period = {"start_date": "2025-01-01", "end_date": "2026-04-30"}
    spans = windows(request_for("month", **period))
    assert len(spans) == 16
    assert spans[1] == (date(2025, 2, 1), date(2025, 2, 28))


@pytest.mark.parametrize(
    ("mode", "period"),
    [
        ("month", {"start_date": "2025-01-01", "end_date": "2026-05-01"}),
        ("quarter", {"start_date": "2021-01-01", "end_date": "2025-12-31"}),
        ("quarter", {"start_date": "1990-01-01", "end_date": "2026-09-26"}),
    ],
)
def test_long_period_widens_to_sixteen_near_equal_windows(mode, period):
    request = discovery_request(
        {"query_plan": {**plan_payload(), "time_slices": mode}, **period}
    )
    spans = windows(request)
    assert len(spans) == 16
    assert spans[0][0].isoformat() == period["start_date"]
    assert spans[-1][1].isoformat() == period["end_date"]
    for (_, end), (start, _) in pairwise(spans):
        assert start == end + timedelta(days=1)
    lengths = {(end - start).days + 1 for start, end in spans}
    assert max(lengths) - min(lengths) <= 1


@pytest.mark.asyncio
async def test_each_slice_is_sent_with_its_own_dates():
    _, transport = await discover({}, request_for(**YEAR))
    sent = [
        (payload["start_date"], payload["end_date"])
        for payload in transport.requests
        if payload["query"] == "query 1"
    ]
    assert sorted(sent) == sorted(
        (start.isoformat(), end.isoformat())
        for start, end in windows(request_for(**YEAR))
    )
    assert len(transport.requests) == 24


@pytest.mark.asyncio
async def test_query_stats_add_up_rows_over_slices():
    starts = [start.isoformat() for start, _ in windows(request_for(**YEAR))]
    result, _ = await discover(
        {
            ("query 1", starts[0]): {"results": [row("https://x.test/a")]},
            ("query 1", starts[2]): {
                "results": [row("https://x.test/a"), row("https://x.test/b")]
            },
        },
        request_for(**YEAR),
    )
    stats = {item.id: item for item in result.stats.queries}
    assert stats["q01"].model_dump() == {
        "id": "q01",
        "rows": 3,
        "new_rows": 2,
        "failed": None,
        "slices": 4,
        "slice_failures": {},
    }
    assert result.candidates[0].matched_query_ids == ["q01"]


@pytest.mark.asyncio
async def test_query_with_some_failed_slices_is_not_failed_but_counts_them():
    starts = [start.isoformat() for start, _ in windows(request_for(**YEAR))]
    result, _ = await discover(
        {
            ("query 1", starts[1]): 500,
            ("query 1", starts[3]): 500,
            ("query 1", starts[0]): {"results": [row("https://x.test/a")]},
        },
        request_for(**YEAR),
    )
    q01 = result.stats.queries[0]
    assert q01.failed is None
    assert q01.slice_failures == {"PROVIDER_UNAVAILABLE": 2}
    assert q01.rows == 1


@pytest.mark.asyncio
async def test_query_whose_every_slice_failed_reports_the_first_slice_code():
    starts = [start.isoformat() for start, _ in windows(request_for(**YEAR))]
    responses = {("query 1", start): 500 for start in starts}
    responses[("query 1", starts[0])] = 400
    result, _ = await discover(responses, request_for(**YEAR))
    q01 = result.stats.queries[0]
    assert q01.failed == "PROVIDER_REJECTED"
    assert q01.slice_failures == {"PROVIDER_REJECTED": 1, "PROVIDER_UNAVAILABLE": 3}
    assert [item.failed for item in result.stats.queries[1:]] == [None] * 5


@pytest.mark.asyncio
async def test_unsliced_query_reports_one_slice():
    result, transport = await discover({}, request_for("none", **YEAR))
    assert [item.slices for item in result.stats.queries] == [1] * 6
    assert len(transport.requests) == 6


@pytest.mark.asyncio
async def test_total_failure_message_counts_the_sliced_searches():
    starts = [start.isoformat() for start, _ in windows(request_for(**YEAR))]
    responses = {(f"query {n}", start): 500 for n in range(1, 7) for start in starts}
    with pytest.raises(ToolFailure) as caught:
        await discover(responses, request_for(**YEAR))
    assert caught.value.code == "PROVIDER_FAILED"
    assert "24 planned searches" in caught.value.public_message
