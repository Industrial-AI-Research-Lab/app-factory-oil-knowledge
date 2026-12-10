import pytest
from app.models import WebSearchRequest
from pydantic import ValidationError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "sent_query"),
    [
        ("DART Dimorphos", '"DART Dimorphos"'),
        ('DART "Dimorphos', '"DART Dimorphos"'),
        ("цифровая оптимизация", '"цифровая оптимизация"'),
    ],
)
async def test_search_quotes_unquoted_exact_match_query(
    tavily_transport, query, sent_query
):
    await tavily_transport.search(WebSearchRequest(query=query, exact_match=True))

    sent = tavily_transport.json_request()
    assert sent["query"] == sent_query
    assert sent["exact_match"] is True


@pytest.mark.asyncio
async def test_search_keeps_quoted_exact_match_query(tavily_transport):
    await tavily_transport.search(
        WebSearchRequest(query='"DART" Dimorphos impact', exact_match=True)
    )

    assert tavily_transport.json_request()["query"] == '"DART" Dimorphos impact'


@pytest.mark.asyncio
async def test_search_keeps_query_without_exact_match(tavily_transport):
    result = await tavily_transport.search(WebSearchRequest(query="DART Dimorphos"))

    sent = tavily_transport.json_request()
    assert sent["query"] == "DART Dimorphos"
    assert sent["exact_match"] is False
    assert result.filters.exact_match is False


@pytest.mark.parametrize("query", ["x" * 399, '"', '""', '" "'])
def test_search_request_rejects_exact_match_query_without_sendable_phrase(query):
    with pytest.raises(ValidationError, match="exact_match"):
        WebSearchRequest(query=query, exact_match=True)


def test_search_request_accepts_exact_match_query_at_provider_limit():
    request = WebSearchRequest(query="x" * 398, exact_match=True)

    assert request.provider_query() == '"' + "x" * 398 + '"'
