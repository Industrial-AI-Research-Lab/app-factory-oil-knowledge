import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from news_test_support import SOURCE_A, SOURCE_B, reviewed_decisions
from pydantic import ValidationError
from test_finalize_news_research import Transport, broad_bundle

from app.errors import ToolFailure
from app.news.cards import PublicationCard

SCHEMA_FIXTURE = Path(__file__).parent / "fixtures" / "publication_card_schema.json"


def card(source_id=SOURCE_A, **changes):
    return {
        "source_id": source_id,
        "relevance": "relevant",
        "summary": "Полимерное заводнение повысило нефтеотдачу на опытном участке.",
        "keywords": ["полимерное заводнение", "нефтеотдача", "ПНП"],
        "entities": {
            "companies": ["Газпром нефть"],
            "products": [],
            "objects": ["опытный участок"],
            "technologies": ["polymer flooding"],
        },
        "dates_in_text": ["2026-09-10", "2026-09", "2026"],
        "category_hint": "polymer-flooding",
        "event_hint": {"present": True, "description": "Испытание завершено"},
        "quotes": [
            {
                "start": 0,
                "end": 21,
                "quote": "Field trial improved ",
                "quote_receipt": "v1." + "A" * 43,
            }
        ],
        "limitations": [],
        **changes,
    }


def test_card_schema_is_pinned():
    expected = json.loads(SCHEMA_FIXTURE.read_text(encoding="utf-8"))
    assert PublicationCard.model_json_schema() == expected


def schema_errors(value):
    validator = Draft202012Validator(PublicationCard.model_json_schema())
    return list(validator.iter_errors(value))


def test_full_card_satisfies_the_published_schema():
    assert schema_errors(card()) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"event_hint": {"present": True, "description": None}},
        {"event_hint": {"present": False, "description": "Испытание"}},
        {"keywords": ["нефть", "нефть", "газ"]},
        {"limitations": ["a", "a"]},
        {
            "entities": {
                "companies": ["X", "X"],
                "products": [],
                "objects": [],
                "technologies": [],
            }
        },
        {"dates_in_text": ["2026-9-1"]},
    ],
)
def test_published_schema_rejects_what_the_model_rejects(changes):
    with pytest.raises(ValidationError):
        PublicationCard.model_validate(card(**changes))
    assert schema_errors(card(**changes)) != []


def test_full_card_is_accepted():
    assert PublicationCard.model_validate(card()).source_id == SOURCE_A


def test_card_without_quotes_is_accepted():
    value = card()
    value.pop("quotes")
    assert PublicationCard.model_validate(value).quotes == []


@pytest.mark.parametrize(
    "changes",
    [
        {"keywords": ["a", "b", "c"]},
        {"keywords": [f"k{n}" for n in range(10)]},
        {"summary": "я" * 700},
        {"dates_in_text": ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]},
        {"event_hint": {"present": False, "description": None}},
        {"category_hint": None},
        {"relevance": "off_topic", "quotes": []},
        {
            "entities": {
                k: [f"e{n}" for n in range(10)]
                for k in ("companies", "products", "objects", "technologies")
            }
        },
    ],
)
def test_card_bounds_are_accepted(changes):
    parsed = PublicationCard.model_validate(card(**changes))
    assert parsed.model_dump(mode="json", include=set(changes)) == changes


@pytest.mark.parametrize(
    "changes",
    [
        {"keywords": ["a", "b"]},
        {"keywords": [f"k{n}" for n in range(11)]},
        {"keywords": ["Нефть", "нефть", "газ"]},
        {"summary": "я" * 701},
        {"summary": " leading space"},
        {
            "dates_in_text": [
                "2026-01",
                "2026-02",
                "2026-03",
                "2026-04",
                "2026-05",
                "2026-06",
            ]
        },
        {"dates_in_text": ["2026-9-1"]},
        {"dates_in_text": ["2026-02-30"]},
        {"dates_in_text": ["2026-13"]},
        {"dates_in_text": ["٢٠٢٦-٠٩"]},
        {"event_hint": {"present": True, "description": None}},
        {"event_hint": {"present": False, "description": "Испытание"}},
        {"relevance": "unknown"},
        {
            "entities": {
                "companies": [f"e{n}" for n in range(11)],
                "products": [],
                "objects": [],
                "technologies": [],
            }
        },
        {"quotes": [card()["quotes"][0]] * 5},
        {"limitations": ["a", "a"]},
        {"extra": 1},
    ],
)
def test_card_outside_the_contract_is_rejected(changes):
    with pytest.raises(ValidationError):
        PublicationCard.model_validate(card(**changes))


async def finalized(cards):
    decisions = reviewed_decisions()
    if cards is not None:
        decisions["cards"] = cards
    transport = Transport(broad_bundle())
    await transport.finalize(decisions=decisions)
    return transport.stored()


@pytest.mark.asyncio
async def test_canonical_cards_drop_quotes_and_sort_by_source():
    stored = await finalized([card(SOURCE_B), card(SOURCE_A)])
    assert [item["source_id"] for item in stored["cards"]] == sorted(
        [SOURCE_A, SOURCE_B]
    )
    assert all("quotes" not in item for item in stored["cards"])
    expected = card(SOURCE_A)
    expected.pop("quotes")
    assert expected in stored["cards"]
    assert stored["statistics"]["card_count"] == 2


@pytest.mark.asyncio
async def test_research_without_cards_has_an_empty_list():
    stored = await finalized(None)
    assert (stored["cards"], stored["statistics"]["card_count"]) == ([], 0)


@pytest.mark.asyncio
async def test_card_for_an_unknown_source_is_named_by_its_path():
    decisions = reviewed_decisions()
    decisions["cards"] = [card("c" * 64)]
    with pytest.raises(ToolFailure) as caught:
        await Transport(broad_bundle()).finalize(decisions=decisions)
    assert (caught.value.code, caught.value.path) == (
        "NEWS_SCHEMA_INVALID",
        "$.decisions.cards[0].source_id",
    )


@pytest.mark.asyncio
async def test_second_card_for_a_source_is_rejected_before_download():
    decisions = reviewed_decisions()
    decisions["cards"] = [card(SOURCE_A), card(SOURCE_B), card(SOURCE_A)]
    transport = Transport(broad_bundle())
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(decisions=decisions)
    assert (caught.value.code, caught.value.path) == (
        "NEWS_ID_DUPLICATE",
        "$.decisions.cards[2].source_id",
    )
    assert transport.requests == []


@pytest.mark.asyncio
async def test_malformed_card_is_named_by_its_field_path():
    decisions = reviewed_decisions()
    decisions["cards"] = [card(), card(SOURCE_B, keywords=["a"])]
    with pytest.raises(ToolFailure) as caught:
        await Transport(broad_bundle()).finalize(decisions=decisions)
    assert (caught.value.code, caught.value.path) == (
        "NEWS_SCHEMA_INVALID",
        "$.decisions.cards[1].keywords",
    )


@pytest.mark.asyncio
async def test_more_than_160_cards_are_rejected_before_download():
    decisions = reviewed_decisions()
    decisions["cards"] = [card(f"{n:064x}") for n in range(161)]
    transport = Transport(broad_bundle())
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(decisions=decisions)
    assert (caught.value.code, caught.value.path) == (
        "NEWS_SCHEMA_INVALID",
        "$.decisions.cards",
    )
    assert transport.requests == []
