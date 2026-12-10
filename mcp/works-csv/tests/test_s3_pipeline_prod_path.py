"""The production S3 path end to end: `works_csv_download_normalize_upload` -> `run_pipeline` -> the real
`pipeline_worker.py` subprocess -> boto3 over TLS to a local S3 stand-in with a self-signed CA.

This is the path the stand runs. Unit tests inject clients and never start the worker, which is how a
supervisor-side regression escaped. No DNS: the endpoint is the literal 127.0.0.1 with an IP SAN.
"""

import logging
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

from works_csv_adapter.config import (  # noqa: E402
    S3_RESULT_BUCKET,
    WORKS_CSV_ALLOWED_HOSTS,
    WORKS_CSV_ALLOWED_S3_BUCKETS,
)
from works_csv_adapter.errors import ServiceError  # noqa: E402
from works_csv_adapter.models import DownloadRequest, UploadResult  # noqa: E402
from works_csv_adapter.service import works_csv_download_normalize_upload  # noqa: E402

TABLE = b"activity_id;activity_name;volume;measurement\nA1;N1;2.5;m3\n"
# Generous on purpose: a cold start (interpreter, boto3 and adapter import) takes several seconds and must not decide
# the outcome. These tests check the S3 path and the error codes, not the machine's speed.
BUDGET_SECONDS = 120


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    directory = tmp_path_factory.mktemp("s3tls")
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost"],
        check=True, capture_output=True,
    )
    return cert, key


class FakeS3:
    """Answers HEAD, GET and PUT over TLS with one object; each connection is served in its own thread."""

    def __init__(self, certificate, *, get_error=None):
        cert, key = certificate
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(str(cert), str(key))
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.closed = False
        self.get_error = get_error
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self.closed:
            try:
                raw, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(raw,), daemon=True).start()

    def _serve(self, raw):
        with raw:
            try:
                with self.context.wrap_socket(raw, server_side=True) as tls:
                    head, body = b"", b""
                    while b"\r\n\r\n" not in head:
                        chunk = tls.recv(4096)
                        if not chunk:
                            return
                        head += chunk
                    head, _, body = head.partition(b"\r\n\r\n")
                    method = head.split(b" ", 1)[0]
                    length = 0
                    for line in head.split(b"\r\n"):
                        if line.lower().startswith(b"content-length:"):
                            length = int(line.split(b":", 1)[1])
                    while len(body) < length:
                        chunk = tls.recv(65536)
                        if not chunk:
                            break
                        body += chunk
                    if method == b"GET":
                        reply, payload = f"Content-Length: {len(TABLE)}".encode(), TABLE
                    elif method == b"HEAD":
                        reply, payload = f"Content-Length: {len(TABLE)}".encode(), b""
                    else:
                        reply, payload = b"Content-Length: 0", b""
                    status = b"200 OK"
                    if method == b"GET" and self.get_error:
                        status = b"403 Forbidden"
                        payload = f"<Error><Code>{self.get_error}</Code><Message>private-bucket secret-key</Message></Error>".encode()
                        reply = f"Content-Length: {len(payload)}".encode()
                    tls.sendall(b"HTTP/1.1 " + status + b"\r\n" + reply + b"\r\nETag: \"x\"\r\nConnection: close\r\n\r\n" + payload)
            except (OSError, ssl.SSLError):
                return

    def close(self):
        self.closed = True
        self.listener.close()


@pytest.fixture
def s3_env(monkeypatch, certificate, tmp_path):
    cert, _ = certificate
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_CA_BUNDLE", str(cert))
    monkeypatch.setenv(WORKS_CSV_ALLOWED_S3_BUCKETS, "inputs,results")
    monkeypatch.setenv(S3_RESULT_BUCKET, "results")
    monkeypatch.setenv(WORKS_CSV_ALLOWED_HOSTS, "example.invalid")


def test_a_table_read_from_s3_over_tls_is_normalized_and_uploaded_by_the_real_worker(s3_env, monkeypatch, certificate):
    server = FakeS3(certificate)
    monkeypatch.setenv("AWS_ENDPOINT_URL", f"https://127.0.0.1:{server.port}")
    try:
        result = works_csv_download_normalize_upload(
            DownloadRequest(csv_url="s3://inputs/works.csv"), deadline=time.monotonic() + BUDGET_SECONDS
        )
    finally:
        server.close()
    assert isinstance(result, UploadResult)
    assert result.rows_count == 1
    assert result.csv_url.startswith("https://127.0.0.1:")


def test_an_unreachable_endpoint_is_logged_by_the_parent_with_the_sdk_class(s3_env, monkeypatch, caplog):
    probe = socket.create_server(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv("AWS_ENDPOINT_URL", f"https://127.0.0.1:{port}")
    with caplog.at_level(logging.WARNING, logger="works_csv_adapter.pipeline_execution"):
        with pytest.raises(ServiceError, match="E_DOWNLOAD_FAILED"):
            works_csv_download_normalize_upload(
                DownloadRequest(csv_url="s3://inputs/works.csv"), deadline=time.monotonic() + BUDGET_SECONDS
            )
    fields = [r.args for r in caplog.records if r.name == "works_csv_adapter.pipeline_execution"]
    assert any(args[:3] == ("download", "EndpointConnectionError", "E_DOWNLOAD_FAILED") for args in fields), fields


def test_access_denied_reaches_parent_as_a_safe_service_code(s3_env, monkeypatch, certificate, caplog):
    server = FakeS3(certificate, get_error="AccessDenied")
    monkeypatch.setenv("AWS_ENDPOINT_URL", f"https://127.0.0.1:{server.port}")
    try:
        with caplog.at_level(logging.WARNING), pytest.raises(ServiceError, match="E_DOWNLOAD_FAILED"):
            works_csv_download_normalize_upload(DownloadRequest(csv_url="s3://inputs/works.csv"),
                                               deadline=time.monotonic() + BUDGET_SECONDS)
    finally:
        server.close()
    assert any(r.args == ("download", "ClientError:AccessDenied", "E_DOWNLOAD_FAILED") for r in caplog.records)
    assert "private-bucket" not in caplog.text and "secret-key" not in caplog.text


@pytest.mark.parametrize("change,value,reason,code", [
    (S3_RESULT_BUCKET, "", "missing_bucket", "E_UPLOAD_FAILED"),
    (S3_RESULT_BUCKET, "forbidden", "bucket_not_allowlisted", "E_URL_FORBIDDEN"),
    ("S3_RESULT_PREFIX", "../secret", "invalid_prefix", "E_UPLOAD_FAILED"),
])
def test_upload_config_reasons_survive_the_real_pipeline(s3_env, monkeypatch, certificate, caplog, change, value, reason, code):
    server = FakeS3(certificate)
    monkeypatch.setenv("AWS_ENDPOINT_URL", f"https://127.0.0.1:{server.port}")
    monkeypatch.setenv(change, value)
    try:
        with caplog.at_level(logging.WARNING), pytest.raises(ServiceError, match=code):
            works_csv_download_normalize_upload(DownloadRequest(csv_url="s3://inputs/works.csv"),
                                               deadline=time.monotonic() + BUDGET_SECONDS)
    finally:
        server.close()
    assert any(r.args == ("config", reason) for r in caplog.records)
    assert "../secret" not in caplog.text
