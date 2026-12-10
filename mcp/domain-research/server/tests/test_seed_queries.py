from discovery_test_support import plan

from app.models import MAX_SEARCH_QUERY_CHARS
from app.query_plan import query_plan_sha256, seed_queries


def test_no_seed_terms_make_no_queries():
    assert seed_queries(plan(), []) == []


def test_thirty_terms_make_thirty_queries_numbered_in_request_order():
    terms = [f"term {n}" for n in range(30)]
    queries = seed_queries(plan(), terms)
    assert [query.id for query in queries] == [f"s{n:02d}" for n in range(1, 31)]
    assert [query.subtopic for query in queries] == terms


def test_seed_query_prefixes_the_term_to_the_first_plan_query():
    query = seed_queries(plan(), ["Газпром нефть"])[0]
    assert query.model_dump(mode="json") == {
        "id": "s01",
        "text": "Газпром нефть query 1",
        "language": "ru",
        "topic": "news",
        "search_depth": "advanced",
        "subtopic": "Газпром нефть",
        "domain_group": None,
    }


def test_long_query_is_cut_at_the_last_space_within_the_limit():
    first = plan(texts=[" ".join(["word"] * 80), *[f"q {n}" for n in range(5)]])
    text = seed_queries(first, ["x" * 393])[0].text
    assert text == "x" * 393 + " word"
    assert len(text) <= MAX_SEARCH_QUERY_CHARS


def test_term_at_the_limit_is_searched_alone():
    assert seed_queries(plan(), ["x" * 400])[0].text == "x" * 400


def test_query_that_fits_exactly_is_not_cut():
    first = plan(texts=["y" * 199, *[f"q {n}" for n in range(5)]])
    assert seed_queries(first, ["x" * 200])[0].text == "x" * 200 + " " + "y" * 199


def test_plan_hash_without_seed_queries_is_the_plan_hash():
    assert query_plan_sha256(plan(), []) == query_plan_sha256(plan())


def test_seed_queries_change_the_plan_hash():
    seeded = query_plan_sha256(plan(), seed_queries(plan(), ["a"]))
    assert seeded != query_plan_sha256(plan())
    assert seeded != query_plan_sha256(plan(), seed_queries(plan(), ["b"]))
