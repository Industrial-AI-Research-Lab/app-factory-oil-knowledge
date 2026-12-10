from __future__ import annotations

import hashlib
import hmac
from datetime import date

import httpx

from .discovery_receipts import sign_receipt
from .errors import ToolFailure
from .tavily_response import canonical_url

_SEARCH_DOMAIN = b"AppFactory.web-search-result.v1\x00"


def issue_search_receipt(evidence: dict, signing_key: str | bytes) -> str:
    return sign_receipt(
        _SEARCH_DOMAIN,
        {
            key: evidence[key]
            for key in ("request_id", "source_id", "url", "published_date")
        },
        signing_key,
    )


def verify_search_evidence(evidence: object, signing_key: str | bytes) -> dict:
    fields = {"request_id", "source_id", "url", "published_date", "search_receipt"}
    try:
        if not isinstance(evidence, dict) or set(evidence) != fields:
            raise ValueError
        request_id = evidence["request_id"]
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
            raise ValueError
        if request_id != request_id.strip() or "\x00" in request_id:
            raise ValueError
        request_id.encode("utf-8")
        url = canonical_url(evidence["url"])
        if (
            url != evidence["url"]
            or evidence["source_id"] != hashlib.sha256(url.encode()).hexdigest()
        ):
            raise ValueError
        published = evidence["published_date"]
        if published is not None and (
            not isinstance(published, str)
            or len(published) != 10
            or date.fromisoformat(published).isoformat() != published
        ):
            raise ValueError
        receipt = evidence["search_receipt"]
        if (
            not isinstance(receipt, str)
            or len(receipt) != 46
            or not hmac.compare_digest(
                receipt, issue_search_receipt(evidence, signing_key)
            )
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, UnicodeError, httpx.InvalidURL):
        raise ToolFailure("INPUT_INVALID", "Search evidence is invalid") from None
    return evidence


def saved_search_evidence(source: dict) -> dict | None:
    fields = ("search_published_date", "search_request_id", "search_receipt")
    if all(source.get(key) is None for key in fields):
        return None
    return {
        "request_id": source.get("search_request_id"),
        "source_id": source["source_id"],
        "url": source["url"],
        "published_date": source.get("search_published_date"),
        "search_receipt": source.get("search_receipt"),
    }
