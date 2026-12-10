import json

import pytest
from test_web_snapshot import (
    KEY,
    PLAN_SHA,
    STATS,
    Transports,
    evidence_for,
    snapshot,
    urls,
)

from app.discovery_receipts import issue_stats_receipt
from app.errors import ToolFailure
from app.web_snapshot import SnapshotRequest, verify_snapshot_evidence

SECOND_STATS = {**STATS, "raw_rows": 5, "queries": [{"id": "q01", "rows": 5}]}
REQUESTED_AT = "2026-09-26T08:30:00+00:00"


def discovery_round(request_id, stats=STATS, signed_plan=PLAN_SHA, **extra):
    return {
        "request_id": request_id,
        "stats": stats,
        "stats_receipt": issue_stats_receipt(request_id, signed_plan, stats, KEY),
        **extra,
    }


def two_rounds():
    return [discovery_round("disc-1"), discovery_round("disc-2", SECOND_STATS)]


def rounds_request(evidence, rounds, **overrides):
    values = {
        "search_evidence": evidence,
        "upload_url": "https://objects.test/bundle",
        "query": "digital twin",
        "query_plan_sha256": PLAN_SHA,
        "discovery_rounds": rounds,
        "requested_at": REQUESTED_AT,
    }
    return SnapshotRequest(**(values | overrides))


def mixed_evidence():
    return evidence_for(urls(2)) + evidence_for(["https://x.test/r2"], "disc-2")


def rejected(evidence, rounds, **overrides):
    with pytest.raises(ToolFailure) as caught:
        verify_snapshot_evidence(rounds_request(evidence, rounds, **overrides), KEY)
    assert caught.value.code == "INPUT_INVALID"
    return caught.value


@pytest.mark.asyncio
async def test_evidence_from_two_rounds_is_saved_with_both_rounds():
    transports = Transports()
    result = await snapshot(transports, rounds_request(mixed_evidence(), two_rounds()))
    bundle = json.loads(transports.uploads[0])
    assert len(result.source_ids) == 3
    assert bundle["discovery_rounds"] == [
        {"request_id": "disc-1", "plan_sha256": PLAN_SHA, "stats": STATS},
        {"request_id": "disc-2", "plan_sha256": PLAN_SHA, "stats": SECOND_STATS},
    ]
    assert (bundle["discovery_request_id"], bundle["discovery_stats"]) == (
        "disc-1",
        STATS,
    )
    by_url = {source["url"]: source for source in bundle["sources"]}
    assert by_url["https://x.test/r2"]["search_request_id"] == "disc-2"


@pytest.mark.asyncio
async def test_response_echoes_the_rounds_and_names_the_first():
    rounds = two_rounds()
    result = await snapshot(Transports(), rounds_request(mixed_evidence(), rounds))
    assert result.discovery_request_id == "disc-1"
    assert result.discovery_rounds == [
        {**item, "plan_sha256": PLAN_SHA} for item in rounds
    ]


@pytest.mark.asyncio
async def test_round_without_evidence_is_still_recorded():
    transports = Transports()
    await snapshot(transports, rounds_request(evidence_for(urls(1)), two_rounds()))
    bundle = json.loads(transports.uploads[0])
    assert [item["request_id"] for item in bundle["discovery_rounds"]] == [
        "disc-1",
        "disc-2",
    ]


def test_evidence_from_a_round_not_listed_names_its_request_id():
    failure = rejected(mixed_evidence(), [discovery_round("disc-1")])
    assert failure.path == "$.search_evidence[2].request_id"


def test_round_whose_receipt_signs_another_request_names_its_receipt():
    rounds = [discovery_round("disc-1"), discovery_round("disc-9")]
    rounds[1]["request_id"] = "disc-2"
    failure = rejected(mixed_evidence(), rounds)
    assert failure.path == "$.discovery_rounds[1].stats_receipt"


def test_round_may_carry_the_plan_hash_its_receipt_signs():
    rounds = [
        discovery_round("disc-1"),
        discovery_round("disc-2", signed_plan="d" * 64, plan_sha256="d" * 64),
    ]
    evidence = verify_snapshot_evidence(rounds_request(mixed_evidence(), rounds), KEY)
    assert len(evidence) == 3


def test_round_signed_for_another_plan_without_saying_so_is_rejected():
    rounds = [
        discovery_round("disc-1"),
        discovery_round("disc-2", signed_plan="d" * 64),
    ]
    failure = rejected(mixed_evidence(), rounds)
    assert failure.path == "$.discovery_rounds[1].stats_receipt"


def test_first_round_must_run_the_snapshot_plan():
    rounds = [
        discovery_round("disc-1", signed_plan="d" * 64, plan_sha256="d" * 64),
        discovery_round("disc-2"),
    ]
    with pytest.raises(ToolFailure) as caught:
        rounds_request([], rounds)
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == "$.discovery_rounds[0].plan_sha256"


def test_first_round_may_name_the_snapshot_plan_explicitly():
    rounds = [discovery_round("disc-1", plan_sha256=PLAN_SHA)]
    assert verify_snapshot_evidence(rounds_request([], rounds), KEY) == {}


@pytest.mark.parametrize("rounds", [None, []])
def test_missing_or_empty_rounds_are_rejected(rounds):
    with pytest.raises(ToolFailure) as caught:
        rounds_request([], rounds)
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == "$.discovery_rounds"


def test_more_than_three_rounds_are_rejected():
    rounds = [discovery_round(f"disc-{n}") for n in range(1, 5)]
    with pytest.raises(ToolFailure) as caught:
        rounds_request([], rounds)
    assert caught.value.path == "$.discovery_rounds"


def test_three_rounds_are_accepted():
    rounds = [discovery_round(f"disc-{n}") for n in range(1, 4)]
    assert verify_snapshot_evidence(rounds_request([], rounds), KEY) == {}


def test_repeated_round_request_id_is_rejected():
    with pytest.raises(ToolFailure) as caught:
        rounds_request([], [discovery_round("disc-1"), discovery_round("disc-1")])
    assert caught.value.path == "$.discovery_rounds[1].request_id"


@pytest.mark.parametrize(
    ("mutate", "path"),
    [
        (lambda item: item.update(stats="stats"), "$.discovery_rounds[0].stats"),
        (lambda item: item.update(request_id=""), "$.discovery_rounds[0].request_id"),
        (lambda item: item.pop("stats_receipt"), "$.discovery_rounds[0].stats_receipt"),
        (lambda item: item.update(extra=1), "$.discovery_rounds[0].extra"),
        (
            lambda item: item.update(plan_sha256="xyz"),
            "$.discovery_rounds[0].plan_sha256",
        ),
    ],
)
def test_malformed_round_names_its_field(mutate, path):
    rounds = [discovery_round("disc-1")]
    mutate(rounds[0])
    with pytest.raises(ToolFailure) as caught:
        rounds_request([], rounds)
    assert caught.value.code == "INPUT_INVALID"
    assert caught.value.path == path


def test_round_that_is_not_an_object_names_its_index():
    with pytest.raises(ToolFailure) as caught:
        rounds_request([], ["disc-1"])
    assert caught.value.path == "$.discovery_rounds[0]"
