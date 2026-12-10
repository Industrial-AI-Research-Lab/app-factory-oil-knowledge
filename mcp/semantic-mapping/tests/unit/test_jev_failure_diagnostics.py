"""Transport diagnostics preserve safe categories, never provider text."""
import json
import logging

import pytest

from mcp_transport.isolated_diagnostics import WorkerFailed
from semantic_mapping_adapter import jev_transport


@pytest.mark.parametrize("stage,kind,status", [
    ("request", "ConnectionError", None),
    ("body", "TimeoutError", 200),
    ("decode", "ValueError", 200),
])
def test_failure_stage_is_logged_without_body(monkeypatch, caplog, stage, kind, status):
    monkeypatch.setattr(jev_transport, "run_isolated", lambda *args, **kwargs: json.dumps({
        "error": True, "stage": stage, "error_type": kind, "status": status,
        "message": "PRIVATE_PROVIDER_DETAIL",
    }))
    with caplog.at_level(logging.WARNING), pytest.raises(WorkerFailed):
        jev_transport.post("https://provider.invalid", json={}, headers={}, timeout=1)
    assert f"stage={stage}" in caplog.text and f"error_type={kind}" in caplog.text
    assert "PRIVATE_PROVIDER_DETAIL" not in caplog.text


def test_worker_supplied_unlisted_fields_are_not_logged(monkeypatch, caplog):
    monkeypatch.setattr(jev_transport, "run_isolated", lambda *args, **kwargs: json.dumps({
        "error": True, "stage": "PRIVATE", "error_type": "PRIVATE", "status": "PRIVATE",
    }))
    with caplog.at_level(logging.WARNING), pytest.raises(WorkerFailed):
        jev_transport.post("https://provider.invalid", json={}, headers={}, timeout=1)
    assert "PRIVATE" not in caplog.text
