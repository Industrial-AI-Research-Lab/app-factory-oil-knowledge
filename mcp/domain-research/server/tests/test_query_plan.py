import pytest
from pydantic import ValidationError

from app.query_plan import QueryPlan, query_plan_sha256


def plan(count=6):
    return {
        "catalog_version": "1.0.0",
        "queries": [
            {
                "id": f"q{index:02d}",
                "text": f"query {index}",
                "language": "ru",
                "topic": "news",
                "search_depth": "advanced",
                "subtopic": "production-modeling",
                "domain_group": None,
                "include_domains": [],
            }
            for index in range(1, count + 1)
        ],
    }


@pytest.mark.parametrize("count", [5, 25])
def test_plan_rejects_query_count_outside_bounds(count):
    with pytest.raises(ValidationError):
        QueryPlan.model_validate(plan(count))


@pytest.mark.parametrize("count", [6, 24])
def test_plan_accepts_boundary_query_counts(count):
    assert len(QueryPlan.model_validate(plan(count)).queries) == count


def test_plan_rejects_duplicate_ids():
    value = plan()
    value["queries"][1]["id"] = "q01"
    with pytest.raises(ValidationError):
        QueryPlan.model_validate(value)


def test_plan_rejects_same_text_and_domains_pair_ignoring_case():
    value = plan()
    value["queries"][1]["text"] = "Query 1"
    with pytest.raises(ValidationError):
        QueryPlan.model_validate(value)


def test_plan_accepts_same_text_with_different_domains():
    value = plan()
    value["queries"][1]["text"] = "query 1"
    value["queries"][1]["include_domains"] = ["neftegaz.ru"]
    parsed = QueryPlan.model_validate(value)
    assert parsed.queries[1].include_domains == ["neftegaz.ru"]


def test_plan_rejects_duplicate_domains_inside_query():
    value = plan()
    value["queries"][0]["include_domains"] = ["a.ru", "A.ru"]
    with pytest.raises(ValidationError):
        QueryPlan.model_validate(value)


@pytest.mark.parametrize(
    "field, bad",
    [
        ("id", "q1"),
        ("text", " "),
        ("text", "x\x00y"),
        ("language", "de"),
        ("subtopic", ""),
        ("catalog_version", "latest"),
    ],
)
def test_plan_rejects_invalid_field_values(field, bad):
    value = plan()
    if field == "catalog_version":
        value[field] = bad
    else:
        value["queries"][0][field] = bad
    with pytest.raises(ValidationError):
        QueryPlan.model_validate(value)


def test_plan_rejects_unknown_fields():
    value = plan()
    value["queries"][0]["max_results"] = 5
    with pytest.raises(ValidationError):
        QueryPlan.model_validate(value)


def test_sha_ignores_key_order_but_not_query_order():
    value = plan()
    reordered = {"queries": value["queries"], "catalog_version": "1.0.0"}
    assert query_plan_sha256(value) == query_plan_sha256(reordered)
    swapped = plan()
    swapped["queries"][0], swapped["queries"][1] = (
        swapped["queries"][1],
        swapped["queries"][0],
    )
    assert query_plan_sha256(value) != query_plan_sha256(swapped)
    assert len(query_plan_sha256(value)) == 64


def test_plan_slices_by_quarter_unless_told_otherwise():
    assert QueryPlan.model_validate(plan()).time_slices == "quarter"


def test_plan_rejects_unknown_time_slices():
    with pytest.raises(ValidationError):
        QueryPlan.model_validate({**plan(), "time_slices": "week"})


def test_sha_covers_time_slices_and_treats_the_default_as_explicit():
    default = query_plan_sha256(plan())
    assert query_plan_sha256({**plan(), "time_slices": "quarter"}) == default
    assert query_plan_sha256({**plan(), "time_slices": "none"}) != default
    assert query_plan_sha256({**plan(), "time_slices": "month"}) != default
