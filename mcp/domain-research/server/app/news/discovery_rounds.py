from __future__ import annotations

from ..errors import ToolFailure


def _valid_round(item: object) -> bool:
    return (
        isinstance(item, dict)
        and isinstance(item.get("request_id"), str)
        and isinstance(item.get("stats"), dict)
        and isinstance(item["stats"].get("queries"), list)
    )


def bundle_rounds(bundle: dict) -> list[dict]:
    """Snapshots saved before multi-round discovery carry one round in the
    discovery_request_id and discovery_stats fields."""
    rounds = bundle.get("discovery_rounds")
    if rounds is None:
        rounds = [
            {
                "request_id": bundle.get("discovery_request_id"),
                "stats": bundle.get("discovery_stats"),
            }
        ]
    if not isinstance(rounds, list) or not rounds or not all(map(_valid_round, rounds)):
        raise ToolFailure(
            "SOURCE_BUNDLE_INVALID", "Saved snapshot lacks discovery statistics"
        )
    return rounds


def count(values: dict, key: str) -> int:
    return int(values.get(key, 0) or 0)


def _queries(discovery_round: dict) -> list[dict]:
    return [
        item for item in discovery_round["stats"]["queries"] if isinstance(item, dict)
    ]


def round_summary(discovery_round: dict, snapshot_plan_sha256: str) -> dict:
    stats = discovery_round["stats"]
    return {
        "request_id": discovery_round["request_id"],
        "plan_sha256": discovery_round.get("plan_sha256") or snapshot_plan_sha256,
        "raw_rows": count(stats, "raw_rows"),
        "unique_rows": count(stats, "unique_rows"),
        "returned": count(stats, "returned"),
        "dropped_out_of_window": count(stats, "dropped_out_of_window"),
        "per_query": [
            {
                "id": item.get("id"),
                "rows": count(item, "rows"),
                "new_rows": count(item, "new_rows"),
                "failed": item.get("failed"),
                "slices": int(item.get("slices", 1) or 1),
            }
            for item in _queries(discovery_round)
        ],
    }


def query_totals(rounds: list[dict]) -> dict[str, dict]:
    seen: dict[str, list[dict]] = {}
    for discovery_round in rounds:
        for item in _queries(discovery_round):
            seen.setdefault(item.get("id"), []).append(item)
    return {
        query_id: {
            "rows": sum(count(item, "rows") for item in items),
            "failed": (
                items[0].get("failed")
                if all(item.get("failed") is not None for item in items)
                else None
            ),
        }
        for query_id, items in seen.items()
    }
