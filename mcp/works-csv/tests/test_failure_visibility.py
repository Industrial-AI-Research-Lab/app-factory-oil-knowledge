"""Failure visibility in works-csv: every refused or failed upload is logged with its step and class as record fields,
the content limit stops early, a busy service refuses, and the S3 worker names only the failure class."""

import io
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

import mcp_transport.s3_worker as worker  # noqa: E402
import works_csv_adapter.service as svc  # noqa: E402
import works_csv_adapter.storage as sto  # noqa: E402
import works_csv_mcp.server as srv  # noqa: E402
from works_csv_adapter.config import (  # noqa: E402
    E_LIMIT_CONTENT,
    E_UPLOAD_FAILED,
    MAX_DOWNLOAD_BYTES,
    S3_RESULT_BUCKET,
    S3_RESULT_PREFIX,
    WORKS_CSV_ALLOWED_S3_BUCKETS,
)
from works_csv_adapter.models import CsvRow, DownloadRequest  # noqa: E402

ENV = {WORKS_CSV_ALLOWED_S3_BUCKETS: "result-bucket", S3_RESULT_BUCKET: "result-bucket"}


def _warnings(caplog, logger_name: str) -> list:
    """Argument tuples of the WARNING records from one logger: the fields the message formats."""
    return [r.args for r in caplog.records if r.name == logger_name and r.levelname == "WARNING"]


class NoCredentials(Exception):
    pass


class Client:
    def __init__(self, fail_at: str):
        self.fail_at = fail_at
        self.deleted = []

    def put_object(self, **kwargs):
        if self.fail_at == "put":
            raise NoCredentials("secret-token-in-message")

    def generate_presigned_url(self, *args, **kwargs):
        if self.fail_at == "presign":
            raise NoCredentials("secret-token-in-message")
        return "http://not-https.invalid/x"  # refused by the https check

    def delete_object(self, **kwargs):
        self.deleted.append(kwargs)
        raise OSError("secret-token-in-message")


@pytest.mark.parametrize("step", ["put", "presign"])
def test_an_upload_failure_names_the_step_and_the_class_and_never_the_message(step, caplog):
    with caplog.at_level("WARNING"), pytest.raises(RuntimeError, match=E_UPLOAD_FAILED):
        sto.upload_normalized_csv("a;b\n", environ=ENV, s3_client=Client(step))
    assert (step, "NoCredentials") in _warnings(caplog, sto.logger.name)
    assert "secret-token" not in caplog.text


def test_a_link_that_is_not_https_is_logged_and_the_object_cleanup_failure_too(caplog):
    with caplog.at_level("WARNING"), pytest.raises(RuntimeError, match=E_UPLOAD_FAILED):
        sto.upload_normalized_csv("a;b\n", environ=ENV, s3_client=Client("none"))
    fields = _warnings(caplog, sto.logger.name)
    assert ("presign", "RuntimeError") in fields and ("cleanup", "OSError") in fields
    assert "secret-token" not in caplog.text


def _row(n: int) -> CsvRow:
    return CsvRow(activity_id=f"A{n}", activity_name="x" * 40, volume=1.0, measurement="m")


def test_the_content_limit_stops_at_the_first_row_over_it(monkeypatch):
    monkeypatch.setattr(svc, "MAX_CONTENT_CHARS", 200)
    built = []
    real = svc._row_cells

    def counting(row, pos):
        built.append(pos)
        return real(row, pos)

    monkeypatch.setattr(svc, "_row_cells", counting)
    with pytest.raises(ValueError, match=E_LIMIT_CONTENT):
        svc.works_csv_write_normalized([_row(n) for n in range(500)])
    assert len(built) < 10, f"{len(built)} rows were serialized before the limit stopped it"


def test_content_under_the_limit_is_untouched():
    result = svc.works_csv_write_normalized([_row(1), _row(2)])
    assert result.row_count == 2 and result.content.count("\n") == 3


def test_no_download_slot_in_time_is_refused_as_busy(monkeypatch, caplog):
    monkeypatch.setattr(srv, "_DOWNLOAD_SLOTS", threading.BoundedSemaphore(0))
    monkeypatch.setattr(srv, "ADMISSION_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(srv, "_works_csv_download_normalize_upload", lambda request, **kwargs: pytest.fail("ran without a slot"))
    with caplog.at_level("WARNING"), pytest.raises(ValueError, match="^E_DOWNLOAD_FAILED: busy$"):
        srv._download_in_slot(DownloadRequest(csv_url="https://files.invalid/a.csv"))
    assert any(r.name == srv.logger.name and r.args[0] == "busy" for r in caplog.records)


def test_the_slot_is_given_back_after_the_work_and_after_a_failure(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(srv, "_DOWNLOAD_SLOTS", slots)
    monkeypatch.setattr(srv, "_works_csv_download_normalize_upload", lambda request, **kwargs: "done")
    request = DownloadRequest(csv_url="https://files.invalid/a.csv")
    assert srv._download_in_slot(request) == "done" and slots.acquire(blocking=False)
    slots.release()

    def boom(_, **kwargs):
        raise ValueError("E_DOWNLOAD_FAILED")

    monkeypatch.setattr(srv, "_works_csv_download_normalize_upload", boom)
    with pytest.raises(ValueError):
        srv._download_in_slot(request)
    assert slots.acquire(blocking=False)


class ClientErrorLike(Exception):
    def __init__(self, code):
        super().__init__("a message with a secret: AKIA-SECRET")
        self.response = {"Error": {"Code": code, "Message": "another secret"}}


@pytest.mark.parametrize(
    "exc,expected",
    [
        (NoCredentials("secret"), "NoCredentials"),
        (ClientErrorLike("AccessDenied"), "ClientErrorLike:AccessDenied"),
        (ClientErrorLike("bad code; rm -rf /"), "ClientErrorLike"),
        (KeyError("secret"), "KeyError"),
    ],
)
def test_the_worker_names_a_failure_without_its_message(exc, expected):
    assert worker.describe(exc) == expected


def test_the_worker_writes_that_identifier_to_stderr_and_failed_to_stdout(monkeypatch, capsysbinary):
    def failing(_request):
        raise ClientErrorLike("AccessDenied")

    monkeypatch.setattr(worker, "_download", failing)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"{}")))
    worker.main()
    out = capsysbinary.readouterr()
    assert out.out == worker.FAILED and out.err == b"ClientErrorLike:AccessDenied"


class BrokenEnv(dict):
    def get(self, key, default=None):
        raise OSError("secret-token-in-env")


@pytest.mark.parametrize(
    "environ,content,expected,error",
    [
        (BrokenEnv(), "a;b\n", ("env", "OSError"), RuntimeError),
        (ENV, "a\ud800;b\n", ("encode", "UnicodeEncodeError"), ValueError),
        (ENV, 123, ("content", "invalid_type"), ValueError),
        (ENV, "x" * (MAX_DOWNLOAD_BYTES + 1), ("content", "payload_too_large"), ValueError),
        ({WORKS_CSV_ALLOWED_S3_BUCKETS: "result-bucket"}, "a;b\n", ("config", "missing_bucket"), ValueError),
        ({WORKS_CSV_ALLOWED_S3_BUCKETS: "other", S3_RESULT_BUCKET: "result-bucket"}, "a;b\n",
         ("config", "bucket_not_allowlisted"), ValueError),
        ({**ENV, S3_RESULT_PREFIX: "../escape"}, "a;b\n", ("config", "invalid_prefix"), ValueError),
    ],
    ids=["env", "encode", "non-str-content", "oversize", "missing-bucket", "bucket-not-allowlisted", "invalid-prefix"],
)
def test_each_refused_upload_branch_logs_its_step_and_reason_as_fields(environ, content, expected, error, caplog):
    with caplog.at_level("WARNING"), pytest.raises(error):
        sto.upload_normalized_csv(content, environ=environ, s3_client=Client("none"))
    assert expected in _warnings(caplog, sto.logger.name)
    assert "secret-token" not in caplog.text
