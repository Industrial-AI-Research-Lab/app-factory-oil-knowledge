import pytest
from discovery_test_support import KEY, discover, plan, plan_payload, row

from app.discovery_receipts import verify_stats_receipt
from app.errors import ToolFailure
from app.query_plan import query_plan_sha256, seed_queries
from app.web_discovery import discovery_request

YEAR = {"start_date": "2025-09-27", "end_date": "2026-09-26"}
PLAN_TEXTS = {f"query {n}" for n in range(1, 7)}


def rejected(**arguments):
    with pytest.raises(ToolFailure) as caught:
        discovery_request({"query_plan": plan_payload(), **arguments})
    assert caught.value.code == "INPUT_INVALID"
    return caught.value


@pytest.mark.asyncio
async def test_second_round_searches_only_its_seed_terms_over_the_whole_period():
    _, transport = await discover(
        {}, seed_terms=["ЦППР", "Новатэк", "ГПН"], round=2, **YEAR
    )
    sent = transport.requests
    assert [search["query"] for search in sent] == [
        "ЦППР query 1",
        "Новатэк query 1",
        "ГПН query 1",
    ]
    assert PLAN_TEXTS.isdisjoint(search["query"] for search in sent)
    assert {(s["start_date"], s["end_date"]) for s in sent} == {
        ("2025-09-27", "2026-09-26")
    }
    assert {(s["topic"], s["search_depth"]) for s in sent} == {("news", "advanced")}


@pytest.mark.asyncio
async def test_seed_search_uses_brief_domains_not_the_first_query_domains():
    _, transport = await discover(
        {},
        plan=plan(domains={"query 1": ["neftegaz.ru"]}),
        include_domains=["oilcapital.ru"],
        exclude_domains=["spam.test"],
        seed_terms=["ЦППР"],
        round=2,
    )
    assert [
        (s["include_domains"], s["exclude_domains"]) for s in transport.requests
    ] == [(["oilcapital.ru"], ["spam.test"])]


@pytest.mark.asyncio
async def test_row_found_by_a_seed_search_names_that_search():
    result, _ = await discover(
        {"ЦППР query 1": {"results": [row("https://x.test/seed")]}},
        seed_terms=["ЦППР"],
        round=2,
    )
    assert [c.matched_query_ids for c in result.candidates] == [["s01"]]
    assert [q.id for q in result.stats.queries] == ["s01"]


@pytest.mark.asyncio
async def test_seeded_round_signs_the_plan_with_its_seed_queries():
    result, _ = await discover({}, seed_terms=["ЦППР"], round=2)
    seeded = query_plan_sha256(plan(), seed_queries(plan(), ["ЦППР"]))
    assert result.plan_sha256 == seeded
    stats = result.stats.model_dump(mode="json")
    verify_stats_receipt("disc-1", seeded, stats, result.stats_receipt, KEY)
    with pytest.raises(ToolFailure):
        verify_stats_receipt(
            "disc-1", query_plan_sha256(plan()), stats, result.stats_receipt, KEY
        )


@pytest.mark.asyncio
async def test_first_round_searches_only_the_plan():
    result, transport = await discover({})
    assert {search["query"] for search in transport.requests} == PLAN_TEXTS
    assert result.plan_sha256 == query_plan_sha256(plan())


@pytest.mark.parametrize("round_number", [2, 3])
def test_later_round_without_seed_terms_is_rejected_with_its_path(round_number):
    assert rejected(round=round_number).path == "$.seed_terms"
    assert rejected(round=round_number, seed_terms=None).path == "$.seed_terms"


def test_first_round_with_seed_terms_is_rejected_with_its_path():
    assert rejected(seed_terms=["ЦППР"]).path == "$.seed_terms"
    assert rejected(round=1, seed_terms=["ЦППР"]).path == "$.seed_terms"
