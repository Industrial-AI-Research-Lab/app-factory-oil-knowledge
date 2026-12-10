import json

import pytest
from news_test_support import (
    SOURCE_A,
    SOURCE_B,
    reviewed_decisions,
)
from quote_test_support import BundleServer
from test_finalize_news_research import Transport, broad_bundle

from app.errors import ToolFailure
from app.quote_receipts import issue_quote_receipt

KEY = "test-bundle-receipt-key-000000000000"
TEXT = (
    "NASA said the [Orion](https://nasa.test/orion) spacecraft passed "
    "its heat-shield test, which improved oil recovery hopes."
)
START = TEXT.index("(https")
END = TEXT.index(" its")
LINKED = TEXT[START:END]


def bundle_with(text=TEXT, created_at=None):
    bundle = json.loads(broad_bundle())
    for source in bundle["sources"]:
        source["text"] = text
    if created_at is not None:
        bundle["created_at"] = created_at
    return json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()


def signed(source_id, start=START, end=END, text=TEXT, **changes):
    return {
        "quote": text[start:end],
        "start": start,
        "end": end,
        "quote_receipt": issue_quote_receipt(
            source_id=source_id,
            text=text,
            start=start,
            end=end,
            quote=text[start:end],
            signing_key=KEY,
        ),
        **changes,
    }


def decisions_citing(publication_a=None, event_b=None):
    decisions = reviewed_decisions()
    for publication in decisions["publications"]:
        publication["evidence"] = [{"quote": "improved oil recovery"}]
    decisions["events"][0]["evidence"] = [
        {"source_id": SOURCE_A, "quote": "improved oil recovery"},
        {"source_id": SOURCE_B, "quote": "improved oil recovery"},
    ]
    if publication_a is not None:
        decisions["publications"][0]["evidence"] = publication_a
    if event_b is not None:
        decisions["events"][0]["evidence"][1] = event_b
    return decisions


async def rejection(decisions, bundle=None):
    transport = Transport(bundle or bundle_with())
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(decisions=decisions)
    return caught.value


@pytest.mark.asyncio
async def test_signed_quote_inside_a_markdown_link_passes_without_normalisation():
    transport = Transport(bundle_with())
    await transport.finalize(
        decisions=decisions_citing(
            publication_a=[signed(SOURCE_A)],
            event_b={"source_id": SOURCE_B, **signed(SOURCE_B)},
        )
    )
    stored = transport.stored()
    by_id = {item["source_id"]: item for item in stored["publications"]}
    assert by_id[SOURCE_A]["evidence"] == [signed(SOURCE_A)]
    assert by_id[SOURCE_B]["evidence"] == [{"quote": "improved oil recovery"}]
    assert stored["events"][0]["evidence"][1] == {
        "source_id": SOURCE_B,
        **signed(SOURCE_B),
    }


@pytest.mark.asyncio
async def test_the_same_quote_without_a_receipt_is_rejected():
    failure = await rejection(decisions_citing(publication_a=[{"quote": LINKED}]))
    assert failure.code == "NEWS_EVIDENCE_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"start": START + 1},
        {"end": END - 1},
        {"quote": LINKED[:-1] + "X"},
        {"quote_receipt": "v1." + "A" * 43},
    ],
)
async def test_tampered_signed_quote_is_named_by_its_path(changes):
    failure = await rejection(
        decisions_citing(
            publication_a=[
                {"quote": "improved oil recovery"},
                {**signed(SOURCE_A), **changes},
            ]
        )
    )
    assert (failure.code, failure.path) == (
        "NEWS_EVIDENCE_INVALID",
        "$.decisions.publications[0].evidence[1]",
    )


@pytest.mark.asyncio
async def test_receipt_of_another_source_is_rejected():
    failure = await rejection(decisions_citing(publication_a=[signed(SOURCE_B)]))
    assert failure.path == "$.decisions.publications[0].evidence[0]"


@pytest.mark.asyncio
async def test_receipt_stays_valid_in_a_rebuilt_bundle_with_the_same_text():
    rebuilt = bundle_with(created_at="2026-09-20T10:00:00+00:00")
    assert rebuilt != bundle_with()
    transport = Transport(rebuilt)
    result = await transport.finalize(
        decisions=decisions_citing(publication_a=[signed(SOURCE_A)])
    )
    assert result.publication_count == 2


@pytest.mark.asyncio
async def test_receipt_fails_when_the_saved_text_differs_by_one_character():
    edited = TEXT.replace("passed", "Passed")
    failure = await rejection(
        decisions_citing(publication_a=[signed(SOURCE_A)]), bundle_with(edited)
    )
    assert failure.path == "$.decisions.publications[0].evidence[0]"


FORGED = {"source_id": SOURCE_B, **signed(SOURCE_B), "start": START + 1}


def cite_in_evidence(event):
    event["evidence"][1] = FORGED


def cite_in_companies(event):
    event["companies"] = [{**FORGED, "name": "NASA", "role": "developer"}]


def cite_in_adoption(event):
    event["adoption"] = {**FORGED, "stage": "pilot"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cite", "path"),
    [
        (cite_in_evidence, "$.decisions.events[0].evidence[1]"),
        (cite_in_companies, "$.decisions.events[0].companies[0]"),
        (cite_in_adoption, "$.decisions.events[0].adoption"),
    ],
)
async def test_forged_event_citation_is_named_by_its_path(cite, path):
    decisions = decisions_citing()
    cite(decisions["events"][0])
    assert (await rejection(decisions)).path == path


@pytest.mark.asyncio
async def test_path_follows_input_order_not_canonical_order():
    good = signed(SOURCE_A, start=TEXT.index("which"), end=len(TEXT))
    bad = {**signed(SOURCE_A), "start": START + 1}
    assert bad["quote"] < good["quote"]
    failure = await rejection(decisions_citing(publication_a=[good, bad]))
    assert failure.path == "$.decisions.publications[0].evidence[1]"


@pytest.mark.asyncio
async def test_publication_evidence_naming_another_source_is_rejected():
    failure = await rejection(
        decisions_citing(publication_a=[{"source_id": SOURCE_B, **signed(SOURCE_B)}])
    )
    assert (failure.code, failure.path) == (
        "NEWS_EVIDENCE_INVALID",
        "$.decisions.publications[0].evidence[0]",
    )


@pytest.mark.asyncio
async def test_signed_quote_with_surrounding_whitespace_is_accepted():
    start = TEXT.index(" spacecraft")
    transport = Transport(bundle_with())
    await transport.finalize(
        decisions=decisions_citing(
            publication_a=[signed(SOURCE_A, start=start, end=start + 25)]
        )
    )
    evidence = {
        item["source_id"]: item["evidence"]
        for item in transport.stored()["publications"]
    }[SOURCE_A]
    assert evidence[0]["quote"].startswith(" spacecraft")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "partial",
    [
        {"quote": LINKED, "start": START},
        {"quote": LINKED, "start": START, "end": END},
        {"quote": LINKED, "quote_receipt": "v1." + "A" * 43},
    ],
)
async def test_partial_receipt_fields_are_rejected_before_download(partial):
    transport = Transport(bundle_with())
    with pytest.raises(ToolFailure) as caught:
        await transport.finalize(decisions=decisions_citing(publication_a=[partial]))
    assert (caught.value.code, caught.value.path) == (
        "NEWS_SCHEMA_INVALID",
        "$.decisions.publications[0].evidence[0]",
    )
    assert transport.requests == []


@pytest.mark.asyncio
async def test_receipt_over_a_quote_that_is_not_the_slice_is_rejected():
    quote = "improved oil recovery hopes."
    end = START + len(quote)
    evidence = {
        "quote": quote,
        "start": START,
        "end": end,
        "quote_receipt": issue_quote_receipt(
            source_id=SOURCE_A,
            text=TEXT,
            start=START,
            end=end,
            quote=quote,
            signing_key=KEY,
        ),
    }
    failure = await rejection(decisions_citing(publication_a=[evidence]))
    assert failure.path == "$.decisions.publications[0].evidence[0]"


@pytest.mark.asyncio
async def test_quotes_signed_by_the_tool_pass_finalization():
    payload = bundle_with()
    result = await BundleServer(payload).sign(
        source_id=SOURCE_A, quotes=[{"start": START, "end": END}]
    )
    transport = Transport(payload)
    await transport.finalize(decisions=decisions_citing(publication_a=result["quotes"]))
    by_id = {item["source_id"]: item for item in transport.stored()["publications"]}
    assert by_id[SOURCE_A]["evidence"] == result["quotes"]
