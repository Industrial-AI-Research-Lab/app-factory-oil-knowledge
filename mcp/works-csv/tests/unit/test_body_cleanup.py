"""The pipeline worker relays body-close failures without changing success or the primary download error."""

import io
import json
import logging
import time
from unittest.mock import Mock

import pytest

from mcp_transport import s3_worker
from works_csv_adapter import pipeline_execution, pipeline_worker
from works_csv_adapter.models import DownloadRequest, UploadResult


@pytest.mark.parametrize("read_failed", [False, True], ids=["success", "read-failure"])
def test_body_close_warning_reaches_parent_with_the_original_outcome(
    monkeypatch, invoke_worker, private_detail, caplog, read_failed
):
    client = Mock()
    stream = io.BytesIO(b"activity_id;activity_name;volume;measurement\nA;Concrete;1;m3\n")
    # Match a boto3 StreamingBody reader without inventing an iter_content method.
    body = Mock(spec=["read", "close"])
    body.read.side_effect = stream.read
    body.close.side_effect = OSError(private_detail)
    if read_failed:
        body.read.side_effect = ConnectionError(private_detail)
    client.head_object.return_value = {}
    client.get_object.return_value = {"Body": body}
    client.generate_presigned_url.return_value = "https://results.invalid/normalized.csv"
    client.close.side_effect = RuntimeError(private_detail)
    monkeypatch.setattr(s3_worker, "create_client", lambda timeout: client)
    monkeypatch.setenv("WORKS_CSV_ALLOWED_S3_BUCKETS", "input,results")
    monkeypatch.setenv("S3_RESULT_BUCKET", "results")
    request = DownloadRequest(csv_url="s3://input/table.csv")
    reply = invoke_worker(pipeline_worker, {"csv_url": request.csv_url, "timeout": 10, "deadline": time.monotonic() + 10})
    body.close.assert_called_once_with()
    client.close.assert_called_once_with()
    assert reply.body["body_cleanup_error_type"] == "OSError"
    assert reply.body["cleanup_error_type"] == "RuntimeError"
    monkeypatch.setattr(pipeline_execution, "run_isolated", lambda *args, **kwargs: json.dumps(reply.body))
    with caplog.at_level(logging.WARNING):
        if read_failed:
            with pytest.raises(ValueError, match="^E_DOWNLOAD_FAILED"):
                pipeline_execution.run_pipeline(request, time.monotonic() + 10)
            assert reply.body["error_type"] == "ConnectionError"
        else:
            result = pipeline_execution.run_pipeline(request, time.monotonic() + 10)
            assert isinstance(result, UploadResult) and result.rows_count == 1
    diagnostics = [record.args for record in caplog.records if record.name == "mcp_transport.isolated_diagnostics"]
    assert ("OSError",) in diagnostics
    assert ("RuntimeError",) in diagnostics
    assert private_detail not in reply.output + caplog.text
