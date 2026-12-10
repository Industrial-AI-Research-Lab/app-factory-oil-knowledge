"""Pipeline outcomes survive SDK cleanup failures without exposing private details."""

import time
from unittest.mock import Mock

import pytest
from works_csv_adapter import pipeline_worker, service
from mcp_transport import s3_worker


@pytest.fixture
def request_data(wait_seconds):
    return {
        "csv_url": "https://input.test.invalid/table.csv",
        "timeout": wait_seconds,
        "deadline": time.monotonic() + wait_seconds,
    }


@pytest.mark.parametrize(
    "operation_failed", [False, True], ids=["success", "validation-failure"]
)
def test_close_failure_preserves_pipeline_outcome(
    monkeypatch,
    invoke_worker,
    request_data,
    completed_result,
    private_detail,
    operation_failed,
):
    client = Mock()
    client.close.side_effect = OSError(private_detail)
    operation = Mock(return_value=completed_result)
    operation.side_effect = (
        ValueError("E_VOLUME_INVALID: " + private_detail) if operation_failed else None
    )
    monkeypatch.setattr(s3_worker, "create_client", lambda timeout: client)
    monkeypatch.setattr(service, "works_csv_download_normalize_upload", operation)

    reply = invoke_worker(pipeline_worker, request_data)

    if operation_failed:
        assert reply.body["error"] == "E_VOLUME_INVALID"
        assert reply.body["validation"] is True
    else:
        assert reply.body["result"] == {"value": "completed"}
    assert reply.body["cleanup_error_type"] == "OSError"
    assert private_detail not in reply.output


def test_unavailable_client_reports_a_safe_error_at_the_client_stage(
    monkeypatch, invoke_worker, request_data, private_detail
):
    monkeypatch.setattr(
        s3_worker, "create_client", Mock(side_effect=RuntimeError(private_detail))
    )

    reply = invoke_worker(pipeline_worker, request_data)

    assert reply.body["error"] == "E_DOWNLOAD_FAILED"
    assert reply.body["stage"] == "client"
    assert reply.body["error_type"] == "RuntimeError"
    assert private_detail not in reply.output
