from __future__ import annotations

import hashlib
import hmac

from .discovery_receipts import sign_receipt
from .web_source_receipts import valid_bundle_receipt

_QUOTE_DOMAIN = b"AppFactory.web-snapshot-quote.v1\x00"
MIN_QUOTE_CHARS = 20
MAX_QUOTE_CHARS = 1200


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def issue_quote_receipt(
    *,
    source_id: str,
    text: str,
    start: int,
    end: int,
    quote: str,
    signing_key: str | bytes,
) -> str:
    """Binds the source text, not the bundle: a later discovery round rebuilds
    the bundle around verbatim copies of earlier sources, and their quotes
    must stay valid."""
    return sign_receipt(
        _QUOTE_DOMAIN,
        {
            "source_id": source_id,
            "text_sha256": _sha256(text),
            "start": start,
            "end": end,
            "quote_sha256": _sha256(quote),
        },
        signing_key,
    )


def verify_quote_receipt(
    *,
    source_id: str,
    text: str,
    start: int,
    end: int,
    quote: str,
    receipt: object,
    signing_key: str | bytes,
) -> bool:
    return valid_bundle_receipt(receipt) and hmac.compare_digest(
        receipt,
        issue_quote_receipt(
            source_id=source_id,
            text=text,
            start=start,
            end=end,
            quote=quote,
            signing_key=signing_key,
        ),
    )
