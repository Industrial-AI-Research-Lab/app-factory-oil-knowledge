import pytest
from discovery_test_support import discover, plan, plan_payload

from app.errors import ToolFailure
from app.web_discovery import discovery_request


def rejected(**arguments):
    with pytest.raises(ToolFailure) as caught:
        discovery_request({"query_plan": plan_payload(), **arguments})
    assert caught.value.code == "INPUT_INVALID"
    return caught.value


@pytest.mark.asyncio
async def test_brief_domains_fill_queries_without_their_own_list():
    _, transport = await discover(
        {},
        plan=plan(domains={"query 1": ["neftegaz.ru"]}),
        include_domains=["rogtecmagazine.com", "oilcapital.ru"],
    )
    sent = {
        request["query"]: request["include_domains"] for request in transport.requests
    }
    assert sent["query 1"] == ["neftegaz.ru"]
    assert sent["query 2"] == ["rogtecmagazine.com", "oilcapital.ru"]


@pytest.mark.asyncio
async def test_without_brief_domains_queries_stay_unrestricted():
    _, transport = await discover({})
    assert all(request["include_domains"] == [] for request in transport.requests)


def test_brief_domain_overlapping_exclusion_names_the_brief_list():
    failure = rejected(include_domains=["News.test"], exclude_domains=["news.test"])
    assert failure.path == "$.include_domains"
    assert "news.test" in failure.public_message.casefold()


def test_brief_domain_overlap_is_found_even_when_every_query_has_its_own_list():
    payload = plan_payload(domains={f"query {n}": ["own.test"] for n in range(1, 7)})
    with pytest.raises(ToolFailure) as caught:
        discovery_request(
            {
                "query_plan": payload,
                "include_domains": ["a.test"],
                "exclude_domains": ["A.TEST"],
            }
        )
    assert caught.value.path == "$.include_domains"


@pytest.mark.asyncio
async def test_subdomain_of_an_excluded_domain_is_not_an_overlap():
    _, transport = await discover(
        {}, include_domains=["news.x.test"], exclude_domains=["x.test"]
    )
    assert transport.requests[0]["include_domains"] == ["news.x.test"]
    assert transport.requests[0]["exclude_domains"] == ["x.test"]


def test_duplicate_brief_domains_are_rejected_with_their_path():
    assert rejected(include_domains=["a.test", "A.test"]).path == "$.include_domains"


def test_too_many_brief_domains_are_rejected_with_their_path():
    domains = [f"d{n}.test" for n in range(21)]
    assert rejected(include_domains=domains).path == "$.include_domains"


def test_null_domain_lists_mean_no_filter():
    request = discovery_request(
        {"query_plan": plan_payload(), "include_domains": None, "exclude_domains": None}
    )
    assert request.include_domains == [] and request.exclude_domains == []


@pytest.mark.asyncio
async def test_seed_terms_are_recorded_in_the_signed_stats():
    result, _ = await discover({}, seed_terms=["Газпром нефть", "ЦППР"], round=2)
    assert result.stats.seed_terms == ["Газпром нефть", "ЦППР"]


def test_more_than_thirty_seed_terms_are_rejected():
    terms = [f"term {n}" for n in range(31)]
    assert rejected(seed_terms=terms, round=2).path == "$.seed_terms"


@pytest.mark.asyncio
async def test_requested_at_is_returned_as_sent():
    result, _ = await discover({}, requested_at="2026-09-26T10:00:00Z")
    assert result.requested_at == "2026-09-26T10:00:00Z"


@pytest.mark.parametrize("value", ["yesterday", "", "2026-09-26T25:00:00Z"])
def test_requested_at_must_be_an_iso_timestamp(value):
    assert rejected(requested_at=value).path == "$.requested_at"


def test_excluded_source_ids_must_be_sha256_hex():
    failure = rejected(exclude_source_ids=["a" * 64, "not-an-id"])
    assert failure.path == "$.exclude_source_ids[1]"


def test_unknown_argument_is_rejected_with_its_path():
    assert rejected(include_urls=["https://x.test"]).path == "$.include_urls"


@pytest.mark.asyncio
async def test_round_defaults_to_one():
    result, _ = await discover({})
    assert result.round == 1


@pytest.mark.asyncio
async def test_round_is_returned_as_sent():
    result, _ = await discover({}, round=3, seed_terms=["ЦППР"])
    assert result.round == 3


@pytest.mark.parametrize("value", [0, 4, -1, True, "2", 1.5, None])
def test_round_outside_one_to_three_is_rejected_with_its_path(value):
    assert rejected(round=value).path == "$.round"
