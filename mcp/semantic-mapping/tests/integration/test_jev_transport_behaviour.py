"""Jev reached through build_typed_chooser and the isolated transport against a loopback HTTP server (no external requests)."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from semantic_mapping_adapter.config import RuntimeSettings
from semantic_mapping_adapter.typed_choice import build_typed_chooser

OPTIONS = {"c1": "Бетон", "none": "NONE"}
ANSWER = {"answers": {"match": {"choice": "c1", "confidence": 0.99, "probabilities": {"c1": 0.99, "none": 0.01}}}}


class StubJev:
    """Local stand-in for the Jev endpoint: `answer` replies at once; `stall` sends a body one byte at a time, never done."""

    def __init__(self, mode: str):
        self.mode, self.requests = mode, []
        self.stop = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                owner.requests.append({
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "body": json.loads(self.rfile.read(length) or b"{}"),
                })
                if owner.mode == "answer":
                    body = json.dumps(ANSWER).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "100000")
                self.end_headers()
                try:
                    while not owner.stop.is_set():
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        time.sleep(0.2)
                except OSError:
                    pass  # the client gave up, as it must at the timeout

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()


def _settings(url: str, timeout: int) -> RuntimeSettings:
    return RuntimeSettings(
        SEMANTIC_NORMATIVE_CATALOG="/catalog.json",
        TYPESAFE_API_KEY="test-key",
        TYPESAFE_BASE_URL=url,
        JEV_TIMEOUT_SECONDS=timeout,
    )


def test_a_valid_answer_comes_back_through_the_isolated_transport():
    with StubJev("answer") as jev:
        chooser = build_typed_chooser(_settings(jev.url, timeout=10))
        result = chooser.choose("Бетон, m3 || ", OPTIONS, "Pick one", deadline=time.monotonic() + 30)
    assert result.choice == "c1"
    request = jev.requests[0]
    assert request["path"] == "/v1/systemone"
    assert request["authorization"] == "Bearer test-key"
    assert request["body"]["model"] == "jev-1.13.0"


def test_a_body_that_never_completes_fails_at_the_timeout():
    """The body trickles in, so no per-read timeout ever fires; only the bounded transport ends the call."""
    with StubJev("stall") as jev:
        chooser = build_typed_chooser(_settings(jev.url, timeout=2))
        started = time.monotonic()
        with pytest.raises(ValueError, match="^E_GRAPH_CHOICE_FAILED$"):
            chooser.choose("Бетон, m3 || ", OPTIONS, "Pick one")
        elapsed = time.monotonic() - started
    assert elapsed < 60  # the outcome (a failure, not an answer) does not depend on the host's speed
