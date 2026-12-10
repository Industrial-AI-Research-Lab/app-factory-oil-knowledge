import json

import pytest
from news_attribute_test_support import (
    ACME,
    BETA,
    PILOT,
    attributed_bundle,
    rejection,
    stored_event,
    uploaded,
)
from news_test_support import (
    SOURCE_A,
    SOURCE_B,
    NewsObjectTransport,
    reviewed_decisions,
)


def decisions_without_source_b() -> dict:
    decisions = reviewed_decisions()
    decisions["publications"][1].update(
        decision="exclude",
        reason="The report covers another field",
        categories=[],
        evidence=[],
    )
    event = decisions["events"][0]
    event["source_ids"] = [SOURCE_A]
    event["evidence"] = [{"source_id": SOURCE_A, "quote": "improved oil recovery"}]
    return decisions


def cited(field: str, item: dict) -> dict:
    return {field: [item] if field == "companies" else item}


@pytest.mark.asyncio
async def test_event_without_attributes_gets_no_companies_and_null_adoption():
    transport = NewsObjectTransport()

    async with transport.client:
        await transport.finalize()

    event = json.loads(transport.uploaded_bytes())["events"][0]
    assert event["companies"] == []
    assert event["adoption"] is None


@pytest.mark.asyncio
async def test_writes_cited_company_and_adoption_to_canonical_event():
    event = await stored_event(companies=[ACME], adoption=PILOT)

    assert event["companies"] == [ACME]
    assert event["adoption"] == PILOT


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["companies", "adoption"])
@pytest.mark.parametrize(
    "citation",
    [
        {"source_id": SOURCE_A, "quote": "invented partnership"},
        {"source_id": SOURCE_A, "quote": "acme energy began a polymer pilot"},
        {"source_id": SOURCE_B, "quote": "Acme Energy began a polymer pilot"},
    ],
    ids=["invented", "case_changed", "quote_from_other_event_source"],
)
async def test_rejects_quote_absent_from_cited_source(field, citation):
    item = (ACME if field == "companies" else PILOT) | citation

    assert await rejection(**cited(field, item)) == ("NEWS_EVIDENCE_INVALID", ["GET"])


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["companies", "adoption"])
@pytest.mark.parametrize(
    "citation",
    [
        {"source_id": SOURCE_B, "quote": "внедрил полимерное заводнение"},
        {"source_id": "f" * 64, "quote": "improved oil recovery"},
    ],
    ids=["saved_source_outside_event", "unsaved_source"],
)
async def test_rejects_citation_of_source_outside_event(field, citation):
    item = (ACME if field == "companies" else PILOT) | citation

    assert await rejection(decisions_without_source_b(), **cited(field, item)) == (
        "NEWS_EVIDENCE_INVALID",
        ["GET"],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "names",
    [
        ("Acme Energy", "Acme Energy"),
        ("Acme Energy", "ACME ENERGY"),
        ("Нефтегаз", "НЕФТЕГАЗ"),
    ],
)
async def test_rejects_same_company_twice_in_one_role(names):
    companies = [ACME | {"name": name} for name in names]

    assert await rejection(companies=companies) == ("NEWS_SCHEMA_INVALID", [])


@pytest.mark.asyncio
async def test_canonical_bytes_do_not_depend_on_company_order():
    forward = await uploaded(companies=[ACME, BETA])
    reverse = await uploaded(companies=[BETA, ACME])

    assert reverse == forward


@pytest.mark.asyncio
async def test_accepts_same_company_in_different_roles():
    adopter = ACME | {"name": "ACME ENERGY", "role": "adopter"}

    event = await stored_event(companies=[ACME, adopter])

    assert event["companies"] == [adopter, ACME]


@pytest.mark.asyncio
async def test_accepts_cyrillic_company_and_adoption_quotes():
    company = {
        "name": "Нефтегаз",
        "role": "adopter",
        "source_id": SOURCE_B,
        "quote": "«Нефтегаз» внедрил полимерное заводнение",
    }
    adoption = {
        "stage": "deployed",
        "source_id": SOURCE_B,
        "quote": "внедрил полимерное заводнение",
    }

    event = await stored_event(companies=[company], adoption=adoption)

    assert event["companies"] == [company]
    assert event["adoption"] == adoption


@pytest.mark.asyncio
async def test_accepts_explicit_null_adoption_next_to_companies():
    event = await stored_event(companies=[ACME], adoption=None)

    assert event["companies"] == [ACME]
    assert event["adoption"] is None


@pytest.mark.asyncio
async def test_reviewed_events_keep_companies_and_adoption():
    decisions = reviewed_decisions()
    decisions["events"][0].update(companies=[ACME], adoption=PILOT)
    critique = {
        "correction_cycle": 1,
        "reviewed_events": decisions["events"],
        "notes": [],
    }
    transport = NewsObjectTransport(attributed_bundle())

    async with transport.client:
        await transport.finalize(decisions=decisions, critique=critique)

    reviewed = json.loads(transport.uploaded_bytes())["critique"]["reviewed_events"]
    assert reviewed[0]["companies"] == [ACME]
    assert reviewed[0]["adoption"] == PILOT
