import pytest
from app.errors import ToolFailure
from news_test_support import (
    NewsObjectTransport,
    reviewed_decisions,
)


@pytest.mark.asyncio
async def test_finalize_rejects_excerpt_absent_from_saved_source():
    decisions = reviewed_decisions()
    decisions["publications"][0]["evidence"] = [{"quote": "invented claim"}]
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(decisions=decisions)

    assert caught.value.code == "NEWS_EVIDENCE_INVALID"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_finalize_rejects_included_publication_without_excerpt():
    decisions = reviewed_decisions()
    decisions["publications"][0]["evidence"] = []
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(decisions=decisions)

    assert caught.value.code == "NEWS_EVIDENCE_INVALID"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_finalize_rejects_event_excerpt_absent_from_saved_source():
    decisions = reviewed_decisions()
    decisions["events"][0]["evidence"][0]["quote"] = "invented event evidence"
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(decisions=decisions)

    assert caught.value.code == "NEWS_EVIDENCE_INVALID"
    assert [request.method for request in transport.requests] == ["GET"]


@pytest.mark.asyncio
async def test_event_excerpt_rejection_names_the_event_source_and_quote():
    decisions = reviewed_decisions()
    evidence = decisions["events"][0]["evidence"][0]
    evidence["quote"] = "invented event evidence"
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(decisions=decisions)

    message = caught.value.public_message
    assert "event-1" in message
    assert evidence["source_id"][:12] in message
    assert "invented event evidence" in message


@pytest.mark.asyncio
async def test_rejected_excerpt_names_its_source_and_quote():
    decisions = reviewed_decisions()
    decisions["publications"][0]["evidence"] = [{"quote": "invented claim"}]
    transport = NewsObjectTransport()

    async with transport.client:
        with pytest.raises(ToolFailure) as caught:
            await transport.finalize(decisions=decisions)

    assert "invented claim" in caught.value.public_message
    assert decisions["publications"][0]["source_id"][:12] in caught.value.public_message
