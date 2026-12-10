"""Replay recorded Jev responses offline (tests/fixtures/jev/) and verify the mapping outcomes.

The recorded requests were sent with the alias `jev-latest`; the recorded responses report `jev-1.13.0`. The client here stays
on `jev-latest` so that the replayed requests match the captured wire data.

The files in `tests/fixtures/jev/` are requests and responses captured by
`scripts/capture_jev_samples.py` with synthetic data. These tests replay them offline to verify:

* the client parses the recorded wire response format;
* the client and mapping step build the same request payload as the recorded samples;
* each response produces the expected outcome (mapped / unmapped / ambiguous).

If a test here fails after changing the prompt format, re-run the capture script and review the diff.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

from semantic_mapping_adapter.candidate_choice import (  # noqa: E402
    CHOICE_INSTRUCTIONS,
    E_CHOICE_AMBIGUOUS,
    E_CHOICE_NONE,
    choose_candidate,
)
from semantic_mapping_adapter.typed_choice import NONE_KEY, JevChoice  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "jev"
MIN_CONFIDENCE = 0.85  # the default JEV_MIN_CONFIDENCE
# What the mapping step is given for each recorded case: (work name, unit, hierarchy context).
WORKS = {
    "confident_choice": ("Weld pipe", "m", ["Field", "Pump station", "Piping"]),
    "none_of_candidates": ("Paint fence", "m2", ["Field", "Camp", "Fencing"]),
    "ambiguous_candidates": ("Install valve", "pcs", ["Field", "Pump station", "Piping"]),
}


def recorded(case: str) -> dict:
    return json.loads((FIXTURES / f"{case}.json").read_text(encoding="utf-8"))


class RecordedJev:

    def __init__(self, sample: dict):
        self.sample, self.sent = sample, []

    def post(self, url, json, headers, timeout):
        self.sent.append(json)
        sample = self.sample
        return SimpleNamespace(status_code=sample["status"], headers={}, json=lambda: sample["response"])


def jev_replaying(case: str) -> JevChoice:
    return JevChoice(
        "test-key",
        base_url="https://api.typesafe.ai",
        model="jev-latest",
        timeout=15,
        post=RecordedJev(recorded(case)).post,
        max_retries=0,
    )


def units_offered(case: str) -> list:
    criteria = recorded(case)["request"]["questions"]["match"]["criteria"]
    units = []
    for key, text in criteria.items():
        if key != NONE_KEY:
            name, unit, category = text.split(" | ")
            units.append(
                SimpleNamespace(name=name, measurement=unit[len("unit: ") :], category=category[len("category: ") :])
            )
    return units


def map_work(case: str):
    name, measurement, context = WORKS[case]
    chooser = jev_replaying(case)
    pick = choose_candidate(name, measurement, context, units_offered(case), chooser, MIN_CONFIDENCE, 24)
    return pick, chooser._post.__self__.sent[0]


@pytest.mark.parametrize("case", sorted(WORKS))
def test_mapping_step_asks_jev_exactly_what_was_recorded(case):
    """Same question wording and candidates as at recording time; otherwise the samples are stale."""
    _, asked = map_work(case)
    assert asked == recorded(case)["request"], "question changed: re-run scripts/capture_jev_samples.py and review"
    assert asked["questions"]["match"]["instructions"] == CHOICE_INSTRUCTIONS


@pytest.mark.parametrize("case", sorted(WORKS))
def test_client_reads_the_real_answer_format(case):
    answer = recorded(case)["response"]["answers"]["match"]
    result = jev_replaying(case).choose("any query", recorded(case)["request"]["questions"]["match"]["criteria"], "any")
    assert (result.choice, result.confidence) == (answer["choice"], answer["confidence"])
    assert result.probabilities == answer["probabilities"]


def test_a_confident_answer_maps_the_work_to_the_chosen_candidate():
    pick, _ = map_work("confident_choice")
    assert pick.unit.name == "Pipe welding" and pick.reject is None
    assert pick.confidence >= MIN_CONFIDENCE


def test_none_of_the_candidates_leaves_the_work_unmapped():
    pick, _ = map_work("none_of_candidates")
    assert pick.unit is None and pick.reject == E_CHOICE_NONE


def test_two_equally_plausible_candidates_are_reported_as_ambiguous():
    pick, _ = map_work("ambiguous_candidates")
    assert recorded("ambiguous_candidates")["response"]["answers"]["match"]["choice"] != NONE_KEY
    assert pick.unit is None and pick.reject == E_CHOICE_AMBIGUOUS and pick.confidence < MIN_CONFIDENCE


@pytest.mark.parametrize("case,status", [("invalid_key", 401), ("malformed_request", 422)])
def test_real_error_replies_become_one_safe_error(case, status):
    assert recorded(case)["status"] == status
    with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$") as exc:
        jev_replaying(case).choose("query", {"c1": "x", NONE_KEY: "none"}, "instructions")
    detail = json.dumps(recorded(case)["response"])
    assert not any(part in str(exc.value) for part in (detail, "authentication_error", "Field required"))
