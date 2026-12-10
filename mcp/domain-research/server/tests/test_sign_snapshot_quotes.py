import hashlib

import pytest
from quote_test_support import KEY, SOURCE_ID, TEXT, BundleServer, bundle_bytes

from app.errors import ToolFailure
from app.quote_receipts import verify_quote_receipt


async def rejected(server, **changes):
    with pytest.raises(ToolFailure) as caught:
        await server.sign(**changes)
    return caught.value


@pytest.mark.asyncio
async def test_spans_are_signed_as_raw_slices_in_request_order():
    payload = bundle_bytes()
    spans = [{"start": 100, "end": 140}, {"start": 14, "end": 90}]
    result = await BundleServer(payload).sign(quotes=spans)
    assert result["status"] == "ok"
    assert result["request_id"] == "req-1"
    assert result["source_id"] == SOURCE_ID
    assert result["bundle_sha256"] == hashlib.sha256(payload).hexdigest()
    assert [(q["start"], q["end"], q["quote"]) for q in result["quotes"]] == [
        (100, 140, TEXT[100:140]),
        (14, 90, TEXT[14:90]),
    ]
    assert "[Orion](https://nasa.test/orion) spacecraft" in result["quotes"][1]["quote"]
    assert all(
        verify_quote_receipt(
            source_id=SOURCE_ID,
            text=TEXT,
            start=q["start"],
            end=q["end"],
            quote=q["quote"],
            receipt=q["quote_receipt"],
            signing_key=KEY,
        )
        for q in result["quotes"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("length", [20, 1200])
async def test_span_lengths_at_the_bounds_are_signed(length):
    result = await BundleServer(bundle_bytes()).sign(
        quotes=[{"start": 5, "end": 5 + length}]
    )
    assert len(result["quotes"][0]["quote"]) == length


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "span",
    [
        {"start": 5, "end": 24},
        {"start": 5, "end": 1206},
        {"start": 30, "end": 30},
        {"start": 40, "end": 30},
        {"start": -1, "end": 30},
        {"start": True, "end": 30},
        {"start": 5.0, "end": 30},
        {"start": 5},
        {"start": 5, "end": 30, "quote": "x"},
        {},
        {"quote": "too short"},
        {"quote": "x" * 1201},
        {"quote": 17},
        [5, 30],
    ],
)
async def test_malformed_span_is_named_by_its_index_before_download(span):
    server = BundleServer(bundle_bytes())
    failure = await rejected(server, quotes=[{"start": 0, "end": 40}, span])
    assert (failure.code, failure.path) == ("INPUT_INVALID", "$.quotes[1]")
    assert server.requests == []


@pytest.mark.asyncio
async def test_repeated_span_is_named_at_its_second_occurrence():
    span = {"start": 0, "end": 40}
    failure = await rejected(BundleServer(bundle_bytes()), quotes=[span, dict(span)])
    assert failure.path == "$.quotes[1]"


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 5])
async def test_span_count_outside_one_to_four_names_the_list(count):
    spans = [{"start": 30 * n, "end": 30 * n + 25} for n in range(count)]
    failure = await rejected(BundleServer(bundle_bytes()), quotes=spans)
    assert (failure.code, failure.path) == ("INPUT_INVALID", "$.quotes")


@pytest.mark.asyncio
async def test_four_spans_are_signed():
    spans = [{"start": 30 * n, "end": 30 * n + 25} for n in range(4)]
    result = await BundleServer(bundle_bytes()).sign(quotes=spans)
    assert len(result["quotes"]) == 4


@pytest.mark.asyncio
async def test_span_ending_at_the_text_end_is_signed():
    end = len(TEXT)
    result = await BundleServer(bundle_bytes()).sign(
        quotes=[{"start": end - 30, "end": end}]
    )
    assert result["quotes"][0]["quote"] == TEXT[-30:]


@pytest.mark.asyncio
async def test_span_past_the_text_end_is_named_after_download():
    end = len(TEXT) + 1
    server = BundleServer(bundle_bytes())
    failure = await rejected(
        server,
        quotes=[{"start": 0, "end": 40}, {"start": end - 30, "end": end}],
    )
    assert (failure.code, failure.path) == ("INPUT_INVALID", "$.quotes[1]")
    assert len(server.requests) == 1


@pytest.mark.asyncio
async def test_unknown_source_is_named_without_listing_the_bundle():
    failure = await rejected(BundleServer(bundle_bytes()), source_id="c" * 64)
    assert (failure.code, failure.path, failure.detail) == (
        "INPUT_INVALID",
        "$.source_id",
        None,
    )
    assert SOURCE_ID not in failure.public_message


@pytest.mark.asyncio
@pytest.mark.parametrize("source_id", ["", "x" * 65, None, "C" * 64, "g" * 64])
async def test_malformed_source_id_is_rejected_before_download(source_id):
    server = BundleServer(bundle_bytes())
    failure = await rejected(server, source_id=source_id)
    assert failure.path == "$.source_id"
    assert server.requests == []


@pytest.mark.asyncio
async def test_forged_bundle_receipt_is_rejected_before_download():
    server = BundleServer(bundle_bytes())
    failure = await rejected(server, bundle_receipt="v1." + "A" * 43)
    assert failure.code == "BUNDLE_RECEIPT_INVALID"
    assert server.requests == []


@pytest.mark.asyncio
async def test_offsets_count_code_points_through_emoji_and_combining_marks():
    text = "Буровая 👷 бригада Кафе́ завершила испытание насоса за 12 дней."
    result = await BundleServer(bundle_bytes(text=text)).sign(
        quotes=[{"start": 8, "end": 40}]
    )
    assert result["quotes"][0]["quote"] == text[8:40]
    assert result["quotes"][0]["quote"].startswith("👷 бригада Кафе́")


GAPPED = "Intro sentence." + " " * 20 + "\n" * 17 + "abc and a longer tail sentence."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "span",
    [
        {"start": 15, "end": 35},
        {"start": 35, "end": 55},
        {"quote": " " * 20},
    ],
)
async def test_span_with_under_twenty_visible_characters_is_rejected(span):
    server = BundleServer(bundle_bytes(text=GAPPED))
    failure = await rejected(server, quotes=[span])
    assert (failure.code, failure.path) == ("INPUT_INVALID", "$.quotes[0]")
    assert len(server.requests) == 1


@pytest.mark.asyncio
async def test_verbatim_quote_is_located_at_its_first_occurrence():
    quote = "Padding sentence for long spans."
    result = await BundleServer(bundle_bytes()).sign(quotes=[{"quote": quote}])
    signed = result["quotes"][0]
    start = TEXT.find(quote)
    assert TEXT.find(quote, start + 1) > start
    assert (signed["start"], signed["end"], signed["quote"]) == (
        start,
        start + len(quote),
        quote,
    )
    assert verify_quote_receipt(
        source_id=SOURCE_ID,
        text=TEXT,
        start=start,
        end=start + len(quote),
        quote=quote,
        receipt=signed["quote_receipt"],
        signing_key=KEY,
    )


@pytest.mark.asyncio
async def test_verbatim_quote_absent_from_the_text_names_nothing_from_it():
    failure = await rejected(
        BundleServer(bundle_bytes()),
        quotes=[{"start": 0, "end": 40}, {"quote": "The spacecraft passed its test"}],
    )
    assert (failure.code, failure.path) == ("INPUT_INVALID", "$.quotes[1]")
    assert failure.detail is not None
    for fragment in ("Orion", "NASA", "Padding"):
        assert fragment not in failure.detail + failure.public_message


@pytest.mark.asyncio
async def test_verbatim_quote_resolving_to_a_signed_span_is_a_repeat():
    failure = await rejected(
        BundleServer(bundle_bytes()),
        quotes=[{"start": 14, "end": 90}, {"quote": TEXT[14:90]}],
    )
    assert failure.path == "$.quotes[1]"
