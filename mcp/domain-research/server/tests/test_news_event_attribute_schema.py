import pytest
from app.server import mcp
from fastmcp import Client
from news_attribute_test_support import ACME, PILOT, rejection, stored_event

COMPANY_WITHOUT_SOURCE = {
    key: value for key, value in ACME.items() if key != "source_id"
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"companies": [ACME | {"role": "investor"}]},
        {"companies": [ACME | {"role": "Developer"}]},
        {"adoption": PILOT | {"stage": "commercial"}},
        {"adoption": PILOT | {"stage": "Pilot"}},
    ],
    ids=["unknown_role", "capitalized_role", "unknown_stage", "capitalized_stage"],
)
async def test_rejects_role_or_stage_outside_vocabulary(fields):
    assert await rejection(**fields) == ("NEWS_SCHEMA_INVALID", [])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    ["", " ", "　", " Acme Energy", "Acme Energy\n", "Acme\x00", "A" * 201],
    ids=["empty", "space", "ideographic_space", "leading", "trailing", "nul", "201"],
)
async def test_rejects_empty_untrimmed_or_overlong_company_name(name):
    companies = [ACME | {"name": name}]

    assert await rejection(companies=companies) == ("NEWS_SCHEMA_INVALID", [])


@pytest.mark.asyncio
async def test_accepts_company_name_at_length_limit():
    name = "A" * 200

    event = await stored_event(companies=[ACME | {"name": name}])

    assert event["companies"][0]["name"] == name


@pytest.mark.asyncio
async def test_accepts_twenty_companies():
    companies = [ACME | {"name": f"Company {index}"} for index in range(20)]

    event = await stored_event(companies=companies)

    assert len(event["companies"]) == 20


@pytest.mark.asyncio
async def test_rejects_twenty_one_companies():
    companies = [ACME | {"name": f"Company {index}"} for index in range(21)]

    assert await rejection(companies=companies) == ("NEWS_SCHEMA_INVALID", [])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"companies": None},
        {"companies": ACME},
        {"companies": [ACME | {"confidence": "high"}]},
        {"companies": [COMPANY_WITHOUT_SOURCE]},
        {"companies": [ACME | {"quote": ""}]},
        {"adoption": "pilot"},
        {"adoption": [PILOT]},
        {"adoption": {}},
        {"adoption": PILOT | {"quote": " began a polymer pilot"}},
    ],
    ids=[
        "null_companies",
        "company_object",
        "extra_company_key",
        "company_without_source",
        "empty_company_quote",
        "adoption_string",
        "adoption_list",
        "empty_adoption",
        "untrimmed_adoption_quote",
    ],
)
async def test_rejects_malformed_company_or_adoption(fields):
    assert await rejection(**fields) == ("NEWS_SCHEMA_INVALID", [])


@pytest.mark.asyncio
async def test_news_finalizer_advertises_optional_companies_and_adoption():
    async with Client(mcp) as client:
        tools = await client.list_tools()
    schema = next(t for t in tools if t.name == "finalize_news_research").inputSchema

    def resolve(value):
        reference = value.get("$ref")
        return schema["$defs"][reference.rsplit("/", 1)[-1]] if reference else value

    decisions = resolve(schema["properties"]["decisions"])
    event = resolve(decisions["properties"]["events"]["items"])
    company = resolve(event["properties"]["companies"]["items"])
    adoption = next(
        resolve(option)
        for option in event["properties"]["adoption"]["anyOf"]
        if option.get("type") != "null"
    )
    assert {"companies", "adoption"}.isdisjoint(event["required"])
    assert event["properties"]["companies"]["maxItems"] == 20
    assert set(company["required"]) == {"name", "role", "source_id", "quote"}
    assert company["properties"]["role"]["enum"] == ["developer", "adopter", "partner"]
    assert set(adoption["required"]) == {"stage", "source_id", "quote"}
    assert adoption["properties"]["stage"]["enum"] == ["announced", "pilot", "deployed"]
