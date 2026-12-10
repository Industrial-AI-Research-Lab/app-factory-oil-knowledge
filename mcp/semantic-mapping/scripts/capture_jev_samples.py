"""Record real Jev responses as test fixtures (`tests/fixtures/jev/*.json`).

Sends 5 requests with synthetic data (no client data) and spends API credit. Needs TYPESAFE_API_KEY in the
environment. Only the request body, status, content type and response body are saved: never headers, cookies
or the key. Re-run to refresh the fixtures after Jev changes; the contract tests then show what changed.

    TYPESAFE_API_KEY=... python scripts/capture_jev_samples.py
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared_code"))

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server" / "src"))

from semantic_mapping_adapter.candidate_choice import CHOICE_INSTRUCTIONS  # noqa: E402
from semantic_mapping_adapter.typed_choice import NONE_KEY, JevChoice  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "jev"
URL = "https://api.typesafe.ai"
PINNED_MODEL = "jev-1.13.0"  # same pin as RuntimeSettings.jev_model; the recorded fixtures come from it
NONE_TEXT = "None of the candidates is the same activity"

CASES = {
    "confident_choice": (
        "Project work: Weld pipe (unit: m). Context: Field > Pump station > Piping.",
        {"c1": "Pipe welding | unit: m | category: Pipes", "c2": "Pipe laying | unit: m | category: Pipes"},
    ),
    "none_of_candidates": (
        "Project work: Paint fence (unit: m2). Context: Field > Camp > Fencing.",
        {"c1": "Pipe welding | unit: m | category: Pipes", "c2": "Concrete pouring | unit: m3 | category: Concrete"},
    ),
    "ambiguous_candidates": (
        "Project work: Install valve (unit: pcs). Context: Field > Pump station > Piping.",
        {
            "c1": "Install ball valve | unit: pcs | category: Valves",
            "c2": "Install gate valve | unit: pcs | category: Valves",
        },
    ),
}


class Recorder(requests.Session):
    """Keeps the last request body and response; the Authorization header is never read."""

    last = None

    def post(self, url, **kwargs):
        response = super().post(url, **kwargs)
        Recorder.last = (kwargs["json"], response)
        return response


def _save(name, body, response):
    try:
        payload = response.json()
    except ValueError:
        payload = response.text[:2000]
    OUT.mkdir(parents=True, exist_ok=True)
    record = {
        "captured_at": date.today().isoformat(),
        "case": name,
        "request": body,
        "status": response.status_code,
        "content_type": response.headers.get("content-type"),
        "response": payload,
    }
    (OUT / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{name}: status={response.status_code} response={json.dumps(payload, ensure_ascii=False)[:160]}")


def _client(key):
    return JevChoice(key, base_url=URL, model=PINNED_MODEL, timeout=30, post=Recorder().post, max_retries=0)


def main():
    key = os.environ.get("TYPESAFE_API_KEY")
    if not key:
        raise SystemExit("TYPESAFE_API_KEY is not set")
    for name, (query, options) in CASES.items():
        try:
            _client(key).choose(query, {**options, NONE_KEY: NONE_TEXT}, CHOICE_INSTRUCTIONS)
        except ValueError:
            pass  # a rejected answer is still a sample worth keeping
        _save(name, *Recorder.last)
    # Wrong key: the key is replaced by an obviously invalid value before anything is sent.
    query, options = CASES["confident_choice"]
    try:
        _client("invalid-key-for-fixture").choose(query, {**options, NONE_KEY: NONE_TEXT}, CHOICE_INSTRUCTIONS)
    except ValueError:
        pass
    _save("invalid_key", *Recorder.last)
    # Malformed request: the questions block is missing.
    body = {"state": "Project work: Weld pipe (unit: m).", "model": PINNED_MODEL}
    response = requests.post(
        f"{URL}/v1/systemone",
        json=body,
        timeout=30,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    _save("malformed_request", body, response)


if __name__ == "__main__":
    main()
