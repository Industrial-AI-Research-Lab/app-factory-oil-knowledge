"""Exhausting the time budget with the real supervisor, worker process and JevChoice.

Contract (RuntimeSettings.jev_total_seconds): works the budget did not reach stay unmapped (E_GRAPH_UNMAPPED), so the
project ends in `needs_review`, not in an error. A worker that never returns is killed by the supervisor at the hard
deadline, and the call fails with E_GRAPH_MAPPING_FAILED.

Two kinds of test:
- Deterministic (fake clock): the budget clock is moved only by the test, so which works get a Jev call never depends on
  host load. The supervisor's hard limit is far away in these tests.
- Real time: the budget is a real 10 s, and the outcome does not depend on timing: a Jev that never answers leaves every
  work for review whether or not any call started, and a worker that never returns is killed at the hard deadline.

Stand-in: the Jev HTTP endpoint. Production code: supervisor, `graph_worker.main`, `graph_mapping`, `JevChoice` and its
transport.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from semantic_mapping_adapter import graph_execution
from mcp_transport import isolated_process
from semantic_mapping_adapter.config import RuntimeSettings
from semantic_mapping_adapter.graph_models import GraphMappingRequest

SRC = Path(graph_execution.__file__).resolve().parents[1]  # package under test (/app/src in the image)
FAKE_BUDGET_SECONDS = 600  # hard limit only: the fake budget clock decides the cut-off, not wall time
REAL_BUDGET_SECONDS = 10
WORKS = 6

HEADER = """
import io
import json
import sys
import time
import types

sys.path.insert(0, {src!r})
raw = sys.stdin.buffer.read()
request = json.loads(raw)
sys.stdin = io.TextIOWrapper(io.BytesIO(raw))

from semantic_mapping_adapter import graph, graph_mapping, graph_worker, typed_choice
"""

FAKE_CLOCK = """
class Clock:
    now = request["deadline"] - {budget!r}

    @classmethod
    def monotonic(cls):
        return cls.now


import threading

LATE_CALLS = set({late!r})
calls = {{"n": 0}}
calls_lock = threading.Lock()
original_init = typed_choice.JevChoice.__init__
original_choose = typed_choice.JevChoice.choose


def init(self, *args, **kwargs):
    original_init(self, *args, clock=Clock.monotonic, **kwargs)


def choose(self, *args, **kwargs):
    with calls_lock:
        calls["n"] += 1
        call_no = calls["n"]
    answer = original_choose(self, *args, **kwargs)
    if call_no in LATE_CALLS:
        # Same outcome as JevChoice when the budget ends during the HTTP call: the answer is dropped.
        Clock.now = request["deadline"] + 1
        raise typed_choice._failed("budget")
    return answer


typed_choice.JevChoice.__init__ = init
typed_choice.JevChoice.choose = choose
graph_mapping.time = types.SimpleNamespace(monotonic=Clock.monotonic)
"""

MAIN = """
{stall}
graph_worker.main()
"""


def build_worker(*, src, fake_budget=None, late=(), stall=False):
    """Source of the replacement for graph_worker.py: real worker, optional fake clock or stall."""
    clock = FAKE_CLOCK.format(budget=fake_budget, late=sorted(late)) if fake_budget is not None else ""
    stall_line = "time.sleep(3600)" if stall else "pass"
    return HEADER.format(src=src) + clock + MAIN.format(stall=stall_line)


class FakeJev:
    """A local Jev stand-in: answers the same valid choice, or never answers when `hold` is set (released on exit)."""

    def __init__(self, hold: bool = False):
        self.calls, self.hold_flag = 0, hold
        self._lock = threading.Lock()
        self.release = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with owner._lock:
                    owner.calls += 1
                if owner.hold_flag:
                    owner.release.wait(120)
                    return
                body = json.dumps(
                    {"answers": {"match": {"choice": "c1", "confidence": 0.99, "probabilities": {"c1": 0.99, "none": 0.01}}}}
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def worker_file(tmp_path, monkeypatch):
    """Where the supervisor looks for its worker script; the caller writes the source it needs."""
    monkeypatch.setattr(graph_execution, "__file__", str(tmp_path / "isolated_process.py"))
    return tmp_path / "graph_worker.py"


def project():
    return GraphMappingRequest.model_validate(
        {
            "schema_version": "project-graph/v1",
            "hierarchy": [
                {"id": "O1", "name": "Месторождение", "level": 1},
                {"id": "S1", "name": "Насосная", "level": 2, "parent_id": "O1"},
                {"id": "B1", "name": "Конструкции", "level": 3, "parent_id": "S1"},
            ],
            "works": [
                {"id": f"W{i}", "name": f"Работа {i}", "volume": 1, "measurement": "m3", "hierarchy_id": "B1"}
                for i in range(1, WORKS + 1)
            ],
        }
    )


def settings(jev_url: str, budget: int, catalog_file: str, *, concurrency: int = 2) -> RuntimeSettings:
    return RuntimeSettings(
        SEMANTIC_NORMATIVE_CATALOG=catalog_file,
        TYPESAFE_API_KEY="test-key",
        TYPESAFE_BASE_URL=jev_url,
        JEV_CONCURRENCY=concurrency,
        JEV_TIMEOUT_SECONDS=15,
        JEV_TOTAL_SECONDS=budget,
    )


def _diagnostic_codes(result):
    return {item.code for item in result.diagnostics}


def test_budget_ending_before_the_first_answer_leaves_every_work_for_review(worker_file, catalog_file):
    worker_file.write_text(build_worker(src=str(SRC), fake_budget=FAKE_BUDGET_SECONDS, late=[1]), encoding="utf-8")
    with FakeJev() as jev:
        result = graph_execution.run_mapping(project(), settings(jev.url, FAKE_BUDGET_SECONDS, catalog_file))
        calls = jev.calls

    assert calls == 1  # the first answer came after the budget; no later work is sent to Jev
    assert result.planning_csv is None
    assert [item.work_id for item in result.diagnostics] == [f"W{i}" for i in range(1, WORKS + 1)]
    assert _diagnostic_codes(result) == {"E_GRAPH_UNMAPPED"}
    assert all(entry.standard_code is None for entry in result.mapped_works)


def test_budget_ending_in_the_middle_keeps_the_works_already_mapped(worker_file, catalog_file):
    worker_file.write_text(build_worker(src=str(SRC), fake_budget=FAKE_BUDGET_SECONDS, late=[3]), encoding="utf-8")
    with FakeJev() as jev:
        result = graph_execution.run_mapping(
            project(), settings(jev.url, FAKE_BUDGET_SECONDS, catalog_file, concurrency=1)
        )
        calls = jev.calls

    assert calls == 3  # the third answer comes after the budget; the works after it get no call
    assert [entry.standard_code for entry in result.mapped_works[:2]] == ["T", "T"]
    assert [item.work_id for item in result.diagnostics] == [f"W{i}" for i in range(3, WORKS + 1)]
    assert _diagnostic_codes(result) == {"E_GRAPH_UNMAPPED"}
    assert all("time budget" in item.message for item in result.diagnostics)
    assert result.planning_csv is None


def test_every_work_gets_a_call_while_the_budget_lasts(worker_file, catalog_file):
    worker_file.write_text(build_worker(src=str(SRC), fake_budget=FAKE_BUDGET_SECONDS), encoding="utf-8")
    with FakeJev() as jev:
        result = graph_execution.run_mapping(project(), settings(jev.url, FAKE_BUDGET_SECONDS, catalog_file))
        calls = jev.calls

    assert calls == WORKS
    assert result.diagnostics == []
    assert [entry.standard_code for entry in result.mapped_works] == ["T"] * WORKS


def test_a_jev_that_never_answers_leaves_every_work_for_review_in_real_time(worker_file, catalog_file):
    """Real 10 s budget, real supervisor. Whether or not the first call started before the budget ended, every work
    ends unmapped: the outcome does not depend on how fast the host is."""
    worker_file.write_text(build_worker(src=str(SRC)), encoding="utf-8")
    with FakeJev(hold=True) as jev:
        started = time.monotonic()
        result = graph_execution.run_mapping(project(), settings(jev.url, REAL_BUDGET_SECONDS, catalog_file))
        elapsed = time.monotonic() - started
        calls = jev.calls

    assert calls <= 1
    assert result.planning_csv is None
    assert [item.work_id for item in result.diagnostics] == [f"W{i}" for i in range(1, WORKS + 1)]
    assert _diagnostic_codes(result) == {"E_GRAPH_UNMAPPED"}
    assert elapsed < REAL_BUDGET_SECONDS + isolated_process.CLEANUP_SECONDS + 2


def test_a_worker_that_never_returns_is_killed_at_the_hard_deadline(worker_file, catalog_file):
    """Real time: the supervisor, not the budget logic, ends the call. The failure is the redacted mapping error."""
    worker_file.write_text(build_worker(src=str(SRC), stall=True), encoding="utf-8")
    with FakeJev() as jev:
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="^E_GRAPH_MAPPING_FAILED$"):
            graph_execution.run_mapping(project(), settings(jev.url, REAL_BUDGET_SECONDS, catalog_file))
        elapsed = time.monotonic() - started

    assert REAL_BUDGET_SECONDS - 1 <= elapsed < REAL_BUDGET_SECONDS + isolated_process.CLEANUP_SECONDS + 2
