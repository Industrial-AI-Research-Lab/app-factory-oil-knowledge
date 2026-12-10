"""Configured admission must also bound live supervised processes."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, BoundedSemaphore

import pytest

from works_csv_adapter import pipeline_execution, runtime_limits
from works_csv_adapter.models import DownloadRequest


@pytest.fixture(autouse=True)
def reset_limits():
    runtime_limits.max_concurrent.cache_clear()
    runtime_limits._cached_process_slots.cache_clear()
    yield
    runtime_limits.max_concurrent.cache_clear()
    runtime_limits._cached_process_slots.cache_clear()


@pytest.mark.parametrize("raw", ["0", "9", "-1", "x", "2.5", ""])
def test_invalid_capacity_fails_closed(monkeypatch, raw):
    monkeypatch.setenv("WORKS_CSV_MAX_CONCURRENT", raw)
    with pytest.raises(RuntimeError, match="WORKS_CSV_MAX_CONCURRENT"):
        runtime_limits.max_concurrent()


def test_default_and_configured_process_slots(monkeypatch):
    monkeypatch.delenv("WORKS_CSV_MAX_CONCURRENT", raising=False)
    assert runtime_limits.max_concurrent() == 2
    slots = runtime_limits.process_slots()
    assert slots is runtime_limits.process_slots()
    assert slots.acquire(blocking=False)
    assert slots.acquire(blocking=False)
    assert not slots.acquire(blocking=False)
    slots.release()
    assert slots.acquire(blocking=False)


def test_pipeline_passes_its_own_slots_to_supervisor(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(pipeline_execution, "process_slots", lambda: slots)
    seen = {}

    def isolated(*args, **kwargs):
        seen.update(kwargs)
        return json.dumps({"error": "E_LIMIT_ROWS", "validation": True}).encode()

    monkeypatch.setattr(pipeline_execution, "run_isolated", isolated)
    with pytest.raises(ValueError, match="E_LIMIT_ROWS"):
        pipeline_execution.run_pipeline(DownloadRequest(csv_url="s3://bucket/input.csv"), float("inf"))
    assert seen["slots"] is slots


def test_first_concurrent_requests_share_one_process_budget(monkeypatch):
    monkeypatch.setenv("WORKS_CSV_MAX_CONCURRENT", "2")
    ready = Barrier(8)

    def first_request(_):
        ready.wait(timeout=5)
        return runtime_limits.process_slots()

    with ThreadPoolExecutor(max_workers=8) as pool:
        slots = list(pool.map(first_request, range(8)))
    assert all(slot is slots[0] for slot in slots)
