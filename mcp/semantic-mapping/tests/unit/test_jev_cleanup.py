"""A completed Jev reply survives response/session cleanup; failed exchanges remain failures."""

import json
import logging
from unittest.mock import Mock

import pytest
import requests

from mcp_transport.isolated_diagnostics import WorkerFailed
from semantic_mapping_adapter import jev_transport, jev_worker


@pytest.mark.parametrize("operation", ["success", "post-failure", "read-failure", "invalid-json"])
@pytest.mark.parametrize("cleanup", ["none", "body", "session", "both"])
def test_cleanup_is_relayed_without_replacing_the_exchange(
    monkeypatch, invoke_worker, private_detail, caplog, operation, cleanup
):
    answer = {"answers": {"match": {"choice": "c1", "confidence": 0.99}}}
    response = Mock(status_code=200, headers={"retry-after": "3"})
    response.iter_content.return_value = [json.dumps(answer).encode()]
    session = Mock()
    session.post.return_value = response
    if operation == "post-failure":
        session.post.side_effect = requests.ConnectionError(private_detail)
    elif operation == "read-failure":
        response.iter_content.side_effect = requests.ReadTimeout(private_detail)
    elif operation == "invalid-json":
        response.iter_content.return_value = [b"not-json: " + private_detail.encode()]
    if cleanup in ("body", "both"):
        response.close.side_effect = OSError(private_detail)
    if cleanup in ("session", "both"):
        session.close.side_effect = RuntimeError(private_detail)
    monkeypatch.setattr(requests, "Session", lambda: session)
    request = {"url": private_detail, "body": {}, "headers": {"Authorization": private_detail}, "timeout": 10}

    reply = invoke_worker(jev_worker, request)
    session.close.assert_called_once_with()
    if operation != "post-failure":
        response.close.assert_called_once_with()
    monkeypatch.setattr(jev_transport, "run_isolated", lambda *args, **kwargs: json.dumps(reply.body))
    with caplog.at_level(logging.WARNING):
        if operation == "success":
            result = jev_transport.post(request["url"], json={}, headers={}, timeout=10)
            assert result.status_code == 200 and result.json() == answer
            assert result.headers == {"retry-after": "3"}
        else:
            with pytest.raises(WorkerFailed):
                jev_transport.post(request["url"], json={}, headers={}, timeout=10)
            assert reply.body["error"] is True

    diagnostics = [record.args for record in caplog.records if record.name == "mcp_transport.isolated_diagnostics"]
    body_failed = operation != "post-failure" and cleanup in ("body", "both")
    if body_failed:
        assert ("OSError",) in diagnostics
    if cleanup in ("session", "both"):
        assert ("RuntimeError",) in diagnostics
    assert len(diagnostics) == int(body_failed) + int(cleanup in ("session", "both"))
    assert private_detail not in reply.output + caplog.text
