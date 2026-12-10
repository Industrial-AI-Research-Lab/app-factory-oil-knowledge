import pytest

from app.quote_receipts import issue_quote_receipt, verify_quote_receipt

KEY = "test-bundle-receipt-key-000000000000"
SOURCE = "a" * 64
TEXT = "Field trial of polymer flooding improved oil recovery by 12 percent."
SIGNED = {"source_id": SOURCE, "text": TEXT, "start": 6, "end": 45}


def signed(**changes):
    fields = {**SIGNED, "quote": TEXT[6:45], **changes}
    return issue_quote_receipt(**fields, signing_key=KEY)


def test_receipt_verifies_for_the_span_it_was_issued_for():
    receipt = signed()
    assert receipt.startswith("v1.") and len(receipt) == 46
    assert verify_quote_receipt(
        **SIGNED, quote=TEXT[6:45], receipt=receipt, signing_key=KEY
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"start": 7},
        {"end": 44},
        {"quote": TEXT[6:44] + "X"},
        {"source_id": "b" * 64},
        {"text": TEXT.replace("12", "13")},
    ],
)
def test_receipt_fails_when_any_bound_field_differs(changes):
    fields = {**SIGNED, "quote": TEXT[6:45], **changes}
    assert not verify_quote_receipt(**fields, receipt=signed(), signing_key=KEY)


def test_receipt_fails_under_another_key():
    assert not verify_quote_receipt(
        **SIGNED,
        quote=TEXT[6:45],
        receipt=signed(),
        signing_key="another-bundle-receipt-key-00000000",
    )


@pytest.mark.parametrize("receipt", [None, "", "v1.short", 17, "v1." + "é" * 43])
def test_malformed_receipt_is_rejected_without_raising(receipt):
    assert not verify_quote_receipt(
        **SIGNED, quote=TEXT[6:45], receipt=receipt, signing_key=KEY
    )


def test_receipt_round_trips_over_emoji_and_combining_marks():
    text = "Бригада 👷 Кафе́ закончила испытание насоса за 12 дней."
    span = {"source_id": SOURCE, "text": text, "start": 8, "end": 40}
    receipt = issue_quote_receipt(**span, quote=text[8:40], signing_key=KEY)
    assert verify_quote_receipt(
        **span, quote=text[8:40], receipt=receipt, signing_key=KEY
    )
    assert not verify_quote_receipt(
        **span, quote=text[8:40].replace("́", ""), receipt=receipt, signing_key=KEY
    )


def test_quote_with_lone_surrogate_is_rejected_without_raising():
    assert not verify_quote_receipt(
        **SIGNED, quote="\ud800" * 39, receipt=signed(), signing_key=KEY
    )
