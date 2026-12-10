from __future__ import annotations

import base64
import hashlib
import hmac

from .errors import ToolFailure
from .json_codec import canonical_json_bytes

_CANDIDATE_DOMAIN = b"AppFactory.web-discovery-candidate.v1\x00"
_STATS_DOMAIN = b"AppFactory.web-discovery-stats.v1\x00"


def mac_receipt(domain: bytes, message: bytes, signing_key: str | bytes) -> str:
    key = signing_key.encode("utf-8") if isinstance(signing_key, str) else signing_key
    signature = hmac.new(key, domain + message, hashlib.sha256).digest()
    return "v1." + base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")


def sign_receipt(domain: bytes, payload: dict, signing_key: str | bytes) -> str:
    return mac_receipt(
        domain, canonical_json_bytes(payload, ensure_ascii=True), signing_key
    )


def issue_discovery_receipt(
    request_id: str,
    source_id: str,
    matched_query_ids: list[str],
    signing_key: str | bytes,
) -> str:
    return sign_receipt(
        _CANDIDATE_DOMAIN,
        {
            "request_id": request_id,
            "source_id": source_id,
            "matched_query_ids": sorted(matched_query_ids),
        },
        signing_key,
    )


def verify_discovery_receipt(
    evidence: object, signing_key: str | bytes, path: str = "evidence"
) -> None:
    if not isinstance(evidence, dict):
        raise ToolFailure(
            "INPUT_INVALID", f"{path} must be an object", path=f"$.{path}"
        )
    request_id = evidence.get("request_id")
    source_id = evidence.get("source_id")
    ids = evidence.get("matched_query_ids")
    receipt = evidence.get("discovery_receipt")
    if (
        not isinstance(ids, list)
        or not ids
        or len(ids) != len(set(ids))
        or not all(isinstance(item, str) for item in ids)
    ):
        raise ToolFailure(
            "INPUT_INVALID",
            f"{path}.matched_query_ids must be a non-empty list of unique strings",
            path=f"$.{path}.matched_query_ids",
        )
    if (
        not isinstance(request_id, str)
        or not isinstance(source_id, str)
        or not isinstance(receipt, str)
        or not hmac.compare_digest(
            receipt, issue_discovery_receipt(request_id, source_id, ids, signing_key)
        )
    ):
        raise ToolFailure(
            "INPUT_INVALID",
            f"{path}.discovery_receipt does not sign its request_id, source_id "
            "and matched_query_ids",
            path=f"$.{path}.discovery_receipt",
        )


def issue_stats_receipt(
    request_id: str, plan_sha256: str, stats: dict, signing_key: str | bytes
) -> str:
    return sign_receipt(
        _STATS_DOMAIN,
        {"request_id": request_id, "plan_sha256": plan_sha256, "stats": stats},
        signing_key,
    )


def verify_stats_receipt(
    request_id: str,
    plan_sha256: str,
    stats: object,
    receipt: object,
    signing_key: str | bytes,
) -> None:
    if (
        not isinstance(stats, dict)
        or not isinstance(receipt, str)
        or not hmac.compare_digest(
            receipt, issue_stats_receipt(request_id, plan_sha256, stats, signing_key)
        )
    ):
        raise ToolFailure(
            "INPUT_INVALID",
            "Discovery statistics receipt is invalid",
            path="$.stats_receipt",
        )
