from __future__ import annotations

import hmac
import re

from .discovery_receipts import mac_receipt
from .errors import ToolFailure

_RECEIPT_PATTERN = re.compile(r"v1\.[A-Za-z0-9_-]{43}")
_SHA256_PATTERN = re.compile(r"[0-9a-fA-F]{64}")
_RECEIPT_DOMAIN = b"AppFactory.web-source-bundle.v1\x00"


def valid_bundle_receipt(value: object) -> bool:
    return isinstance(value, str) and _RECEIPT_PATTERN.fullmatch(value) is not None


def valid_bundle_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_PATTERN.fullmatch(value) is not None


def issue_bundle_receipt(bundle_sha256: str, signing_key: str | bytes) -> str:
    return mac_receipt(_RECEIPT_DOMAIN, bytes.fromhex(bundle_sha256), signing_key)


def verify_bundle_receipt(
    bundle_sha256: str,
    receipt: str,
    signing_key: str | bytes,
) -> None:
    expected = issue_bundle_receipt(bundle_sha256, signing_key)
    if not hmac.compare_digest(receipt, expected):
        raise ToolFailure(
            "BUNDLE_RECEIPT_INVALID",
            "Saved source bundle receipt is invalid",
        )
