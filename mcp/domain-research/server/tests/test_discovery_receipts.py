import pytest

from app.discovery_receipts import (
    issue_discovery_receipt,
    issue_stats_receipt,
    verify_discovery_receipt,
    verify_stats_receipt,
)
from app.errors import ToolFailure

KEY = "test-bundle-receipt-key-000000000000"
STATS = {"raw_rows": 3, "unique_rows": 2, "queries": [{"id": "q01", "rows": 3}]}


def evidence(**overrides):
    value = {
        "request_id": "disc-1",
        "source_id": "a" * 64,
        "matched_query_ids": ["q02", "q01"],
    }
    value["discovery_receipt"] = issue_discovery_receipt(
        value["request_id"], value["source_id"], value["matched_query_ids"], KEY
    )
    value.update(overrides)
    return value


def test_discovery_receipt_accepts_ids_in_any_order():
    value = evidence()
    value["matched_query_ids"] = ["q01", "q02"]
    verify_discovery_receipt(value, KEY)


@pytest.mark.parametrize(
    "overrides",
    [
        {"matched_query_ids": ["q01"]},
        {"matched_query_ids": []},
        {"matched_query_ids": ["q01", "q01"]},
        {"matched_query_ids": "q01"},
        {"source_id": "b" * 64},
        {"request_id": "disc-2"},
        {"discovery_receipt": "v1.tampered"},
        {"discovery_receipt": None},
    ],
)
def test_discovery_receipt_rejects_changed_fields(overrides):
    with pytest.raises(ToolFailure) as caught:
        verify_discovery_receipt(evidence(**overrides), KEY)
    assert caught.value.code == "INPUT_INVALID"


def test_discovery_receipt_rejects_other_key():
    with pytest.raises(ToolFailure):
        verify_discovery_receipt(evidence(), "another-key-with-32-bytes-at-least!!")


@pytest.mark.parametrize(
    "non_dict_evidence",
    [
        None,
        ["not", "a", "dict"],
        "text",
    ],
)
def test_discovery_receipt_rejects_non_dict_evidence(non_dict_evidence):
    with pytest.raises(ToolFailure) as caught:
        verify_discovery_receipt(non_dict_evidence, KEY)
    assert caught.value.code == "INPUT_INVALID"


def test_discovery_receipt_rejects_int_request_id():
    value = evidence(request_id=123)
    with pytest.raises(ToolFailure) as caught:
        verify_discovery_receipt(value, KEY)
    assert caught.value.code == "INPUT_INVALID"


def test_stats_receipt_round_trip_and_tamper():
    receipt = issue_stats_receipt("disc-1", "c" * 64, STATS, KEY)
    verify_stats_receipt("disc-1", "c" * 64, STATS, receipt, KEY)
    with pytest.raises(ToolFailure):
        verify_stats_receipt("disc-1", "c" * 64, {**STATS, "raw_rows": 4}, receipt, KEY)
    with pytest.raises(ToolFailure):
        verify_stats_receipt("disc-1", "d" * 64, STATS, receipt, KEY)
    with pytest.raises(ToolFailure):
        verify_stats_receipt("disc-1", "c" * 64, "not a dict", receipt, KEY)
