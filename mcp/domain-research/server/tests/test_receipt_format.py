from app.discovery_receipts import issue_discovery_receipt, issue_stats_receipt
from app.search_evidence import issue_search_receipt
from app.web_source_receipts import issue_bundle_receipt

KEY = "test-bundle-receipt-key-000000000000"


def test_search_receipt_wire_format_is_pinned():
    evidence = {
        "request_id": "disc-1",
        "source_id": "a" * 64,
        "url": "https://x.test/é",
        "published_date": None,
    }
    assert (
        issue_search_receipt(evidence, KEY)
        == "v1.xlu4-pNUedaT7bBOGN7rQLTA9hfLn6u6P8F1v3thrFM"
    )


def test_bundle_receipt_wire_format_is_pinned():
    assert (
        issue_bundle_receipt("ab" * 32, KEY)
        == "v1.8vwl4_PzZbUu2XdS171G4vCUj4wlHGsox9jD9EH61nI"
    )


def test_discovery_receipt_wire_format_is_pinned():
    assert (
        issue_discovery_receipt("disc-1", "a" * 64, ["q02", "q01"], KEY)
        == "v1.PAm0Jluhn9p2hZCQDUtzpy6nmuLN_CcJl4pDnv9252E"
    )


def test_stats_receipt_wire_format_is_pinned():
    assert (
        issue_stats_receipt("disc-1", "c" * 64, {"raw_rows": 1, "queries": []}, KEY)
        == "v1.QJv0hCVYZLbdWPjDvPMC27ya8ZkZV6ZhjsFA9onP3E8"
    )


def test_receipts_accept_the_key_as_bytes_or_text():
    assert issue_bundle_receipt("ab" * 32, KEY) == issue_bundle_receipt(
        "ab" * 32, KEY.encode()
    )
