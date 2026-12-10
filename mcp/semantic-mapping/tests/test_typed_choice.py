
import logging
import sys
from pathlib import Path

import pytest
import requests
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

from semantic_mapping_adapter.config import RuntimeSettings
from semantic_mapping_adapter.typed_choice import JevChoice, NONE_KEY, build_typed_chooser

KEY, QUERY = "sk-test-secret", "Project work: Weld pipe (unit: m)."
OPTIONS = {
    "c1": "Pipe welding | unit: m | category: Pipes",
    "c2": "Pipe laying | unit: m | category: Pipes",
    NONE_KEY: "None of the candidates is the same activity",
}
ANSWER = {"type": "choice", "choice": "c1", "probabilities": {"c1": 0.9, "c2": 0.1, "none": 0.0}, "confidence": 0.81}


class Response:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class Session:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def post(self, url, json, headers, timeout):
        self.requests.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        reply = self.responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class Clock:
    """A monotonic clock that only moves when a test says so (or when the client sleeps)."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def sent(jev):
    """Requests the fake transport received; `post` is the fake Session's bound method in these tests."""
    return jev._post.__self__.requests


def client(*responses, sleeps=None, retries=2, clock=None):
    extra = {"clock": clock} if clock is not None else {}
    return JevChoice(
        KEY,
        base_url="https://api.typesafe.ai/",
        model="jev-latest",
        timeout=7,
        max_retries=retries,
        post=Session(*responses).post,
        sleep=(sleeps.append if sleeps is not None else (lambda s: None)),
        **extra,
    )


def ask(jev, deadline=None):
    return jev.choose(QUERY, OPTIONS, "Pick one", deadline=deadline)


def test_request_matches_the_documented_contract():
    jev = client(Response(body={"answers": {"match": ANSWER}}))
    result = ask(jev)
    request = sent(jev)[0]
    assert request["url"] == "https://api.typesafe.ai/v1/systemone" and request["timeout"] == 7
    assert request["headers"]["Authorization"] == f"Bearer {KEY}"
    assert request["json"] == {
        "state": QUERY,
        "model": "jev-latest",
        "questions": {"match": {"type": "choice", "instructions": "Pick one", "criteria": OPTIONS}},
    }
    assert (result.choice, result.confidence, result.probabilities["c2"]) == ("c1", 0.81, 0.1)


@pytest.mark.parametrize("body", [{"answers": {"match": ANSWER}}, {"match": ANSWER}, ANSWER])
def test_all_plausible_response_envelopes_are_accepted(body):
    assert ask(client(Response(body=body))).choice == "c1"


def test_retries_on_rate_limit_and_honours_retry_after():
    sleeps = []
    jev = client(Response(429, headers={"retry-after": "3"}), Response(529), Response(body=ANSWER), sleeps=sleeps)
    assert ask(jev).choice == "c1"
    assert sleeps == [3.0, 2.0]  # retry-after, then exponential backoff
    assert len(sent(jev)) == 3


def test_gives_up_after_the_retry_budget():
    jev = client(Response(429), Response(429), Response(429), retries=2)
    with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$"):
        ask(jev)
    assert len(sent(jev)) == 3


@pytest.mark.parametrize(
    "reply",
    [
        Response(401),
        Response(422),
        Response(500),
        Response(body=ValueError("not json")),
        Response(body=[ANSWER]),
        Response(body={}),
        Response(body={**ANSWER, "choice": "c9"}),
        Response(body={**ANSWER, "confidence": 1.5}),
        Response(body={**ANSWER, "confidence": True}),
        Response(body={**ANSWER, "probabilities": {"c1": float("nan")}}),
        Response(body={k: v for k, v in ANSWER.items() if k != "probabilities"}),
        requests.ConnectionError(f"cannot reach host with {KEY}"),
    ],
)
def test_failures_are_one_safe_error_without_secrets(reply, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$") as exc:
        ask(client(reply, Response(500), Response(500)))
    logged = caplog.text + str(exc.value)
    assert KEY not in logged and QUERY not in logged and "Pipe welding" not in logged


CATALOG = "/catalog.json"


def test_settings_defaults_and_secret_redaction():
    settings = RuntimeSettings(SEMANTIC_NORMATIVE_CATALOG=CATALOG, TYPESAFE_API_KEY=KEY)
    assert (settings.jev_model, settings.jev_min_confidence, settings.jev_options_per_call) == ("jev-1.13.0", 0.85, 24)
    assert settings.typesafe_base_url == "https://api.typesafe.ai"
    assert KEY not in repr(settings)


@pytest.mark.parametrize(
    "field,value",
    [
        ("TYPESAFE_BASE_URL", "ftp://api.typesafe.ai"),
        ("TYPESAFE_BASE_URL", "https://user:pw@api.typesafe.ai"),
        ("TYPESAFE_BASE_URL", "https://api.typesafe.ai?x=1"),
        ("JEV_MIN_CONFIDENCE", 1.2),
        ("JEV_OPTIONS_PER_CALL", 1),
        ("JEV_OPTIONS_PER_CALL", 65),
        ("TYPESAFE_API_KEY", "  "),
    ],
)
def test_invalid_settings_are_rejected(field, value):
    with pytest.raises(ValidationError):
        RuntimeSettings(**{"SEMANTIC_NORMATIVE_CATALOG": CATALOG, "TYPESAFE_API_KEY": KEY, field: value})


@pytest.mark.parametrize("status", [502, 503, 504])
def test_gateway_errors_are_retried_like_rate_limits(status):
    jev = client(Response(status), Response(body=ANSWER))
    assert ask(jev).choice == "c1" and len(sent(jev)) == 2


def test_other_server_errors_are_not_retried():
    jev = client(Response(500), Response(body=ANSWER))
    with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$"):
        ask(jev)
    assert len(sent(jev)) == 1


def test_a_request_never_runs_past_the_deadline():
    clock = Clock()
    jev = client(Response(body=ANSWER), clock=clock)
    ask(jev, deadline=clock.now + 3)
    assert sent(jev)[0]["timeout"] == 3, "the per-request timeout (7) is cut to what is left of the budget"


def test_no_request_starts_after_the_deadline():
    clock = Clock()
    jev = client(Response(body=ANSWER), clock=clock)
    with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$"):
        ask(jev, deadline=clock.now - 1)
    assert sent(jev) == []


def test_a_retry_that_would_not_finish_before_the_deadline_is_not_made():
    clock = Clock()
    sleeps = []
    jev = client(Response(503, headers={"retry-after": "5"}), Response(body=ANSWER), sleeps=sleeps, clock=clock)
    with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$"):
        ask(jev, deadline=clock.now + 4)  # the wait alone (5 s) is longer than the budget
    assert len(sent(jev)) == 1 and sleeps == []


def test_the_production_chooser_posts_through_the_isolated_transport():
    """Graph path: Jev runs in a supervised child with a hard wall-clock limit (DNS and body included), never in-process."""
    from semantic_mapping_adapter import jev_transport

    settings = RuntimeSettings(SEMANTIC_NORMATIVE_CATALOG=CATALOG, TYPESAFE_API_KEY=KEY)
    assert build_typed_chooser(settings)._post is jev_transport.post
