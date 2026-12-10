"""A crashed graph worker must leave no running Jev child or unreported mapping logs."""

import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path
from threading import BoundedSemaphore

import pytest

from semantic_mapping_adapter import graph_execution
from mcp_transport import isolated_process
from test_graph_deadline_worker import SRC, FakeJev, build_worker, project, settings


@pytest.mark.skipif(sys.platform != "linux", reason="checks process groups and /proc")
def test_crashing_graph_kills_nested_jev_before_returning_capacity(tmp_path, monkeypatch, caplog, catalog_file):
    pids_file = tmp_path / "pids.json"
    source = build_worker(src=str(SRC))
    record_child = f"""
import os
import subprocess
from pathlib import Path
original_popen = subprocess.Popen
def spawn(*args, **kwargs):
    child = original_popen(*args, **kwargs)
    path = Path({str(pids_file)!r})
    path.with_suffix('.tmp').write_text(json.dumps([os.getpid(), child.pid]))
    path.with_suffix('.tmp').replace(path)
    return child
subprocess.Popen = spawn
"""
    (tmp_path / "graph_worker.py").write_text(
        source.replace("graph_worker.main(", record_child + "\ngraph_worker.main("), encoding="utf-8"
    )
    monkeypatch.setattr(graph_execution, "__file__", str(tmp_path / "isolated_process.py"))
    admission = BoundedSemaphore(1)
    monkeypatch.setattr(isolated_process, "_SLOTS", admission)
    failures = []

    def call(url):
        try:
            graph_execution.run_mapping(project(), settings(url, 30, catalog_file))
        except RuntimeError as exc:
            failures.append(str(exc))

    pids = []
    with FakeJev(hold=True) as jev, caplog.at_level(logging.INFO):
        thread = threading.Thread(target=call, args=(jev.url,), daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not pids_file.exists():
                assert time.monotonic() < deadline, "nested Jev did not start"
                time.sleep(0.01)
            pids = json.loads(pids_file.read_text())
            assert not admission.acquire(blocking=False)
            os.kill(pids[0], signal.SIGKILL)
            thread.join(timeout=10)
            assert not thread.is_alive(), "supervisor did not clean up a crashed graph"
            assert failures == ["E_GRAPH_MAPPING_FAILED"]
            assert admission.acquire(blocking=False), "capacity not returned after cleanup"
            try:
                state = Path(f"/proc/{pids[1]}/stat").read_text().rsplit(") ", 1)[-1].split()[0]
            except FileNotFoundError:
                state = None
            assert state in (None, "Z", "X"), "nested Jev survived its graph worker"
            assert any(r.name == "semantic_mapping_adapter.graph" and r.args == (6, 3) for r in caplog.records)
        finally:
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            thread.join(timeout=5)
