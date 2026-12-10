"""Download contracts for works-csv MCP: request shape, S3 allowlist and bounds, encoding order, and the call signature.

HTTPS download is in test_download_https.py. Uses injected fake clients and monkeypatch only; no real DNS,
network or AWS calls.
"""

import inspect
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import get_type_hints

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

import works_csv_adapter.download as dl  # noqa: E402
import mcp_transport.s3_worker as s3_worker  # noqa: E402
from works_csv_adapter.config import (  # noqa: E402
    CSV_ENCODINGS,
    E_DOWNLOAD_FAILED,
    E_ENCODING_UNSUPPORTED,
    E_LIMIT_DOWNLOAD,
    E_URL_FORBIDDEN,
    FETCH_TIMEOUT_SECONDS,
    MAX_DOWNLOAD_BYTES,
)
from works_csv_adapter.download import DownloadedCsv  # noqa: E402
from works_csv_adapter.models import DownloadRequest  # noqa: E402
from download_support import Body, S3Down, env_for  # noqa: E402


@pytest.mark.parametrize(
    "url",
    [
        "https://allowed.invalid/data/file.csv",
        "https://allowed.invalid:443/a/b?x=1",
        "s3://result-bucket/path/to/file.csv",
    ],
)
def test_download_request_accepts_https_and_s3(url: str):
    assert DownloadRequest(csv_url=url).csv_url == url.strip()


@pytest.mark.parametrize(
    "url",
    [
        "http://allowed.invalid/file.csv",
        "file:///etc/passwd",
        "ftp://allowed.invalid/file.csv",
        "https://user:pass@allowed.invalid/file.csv",
        "https://allowed.invalid/file.csv#frag",
        "s3://bucket/key#frag",
        "https://allowed.invalid",
        "https://allowed.invalid/",
        "s3://bucket",
        "s3://bucket/",
        "",
        "   ",
    ],
)
def test_download_request_rejects_unsafe_shapes(url: object):
    with pytest.raises(ValidationError):
        DownloadRequest(csv_url=url)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [None, 123, True, b"https://allowed.invalid/a"])
def test_download_request_rejects_non_string(bad: object):
    with pytest.raises(ValidationError):
        DownloadRequest(csv_url=bad)  # type: ignore[arg-type]


def test_s3_happy_path_and_bucket_allowlist():
    s3 = S3Down(data=b"a;b\n")
    out = dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=s3)
    assert out.content == "a;b\n" and s3.get_calls == [("result-bucket", "a.csv")]
    with pytest.raises(ValueError, match=E_URL_FORBIDDEN):
        dl.download_csv(DownloadRequest(csv_url="s3://other-bucket/a.csv"), environ=env_for(), s3_client=S3Down())
    with pytest.raises(ValueError, match=E_URL_FORBIDDEN):
        dl.download_csv(
            DownloadRequest(csv_url="s3://result-bucket/a.csv"),
            environ=env_for(hosts="allowed.invalid", buckets=None),
            s3_client=S3Down(),
        )


def test_s3_length_bound_and_empty_payload():
    with pytest.raises(ValueError, match=E_LIMIT_DOWNLOAD):
        dl.download_csv(
            DownloadRequest(csv_url="s3://result-bucket/a.csv"),
            environ=env_for(),
            s3_client=S3Down(length=MAX_DOWNLOAD_BYTES + 1),
        )
    with pytest.raises(ValueError, match=E_DOWNLOAD_FAILED):
        dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=S3Down(data=b""))


def test_s3_deadline_prevents_get_after_slow_head(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(dl.time, "monotonic", lambda: clock[0])

    class SlowHead(S3Down):
        def head_object(self, Bucket: str, Key: str):
            self.head_calls.append((Bucket, Key))
            clock[0] = FETCH_TIMEOUT_SECONDS
            return {"ContentLength": len(self._data)}

    client = SlowHead()
    with pytest.raises(ValueError, match=E_DOWNLOAD_FAILED):
        dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=client)
    assert client.head_calls == [("result-bucket", "a.csv")]
    assert client.get_calls == []


def test_s3_body_is_closed_when_get_exceeds_deadline(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(dl.time, "monotonic", lambda: clock[0])

    class SlowGet(S3Down):
        def get_object(self, Bucket: str, Key: str):
            self.get_calls.append((Bucket, Key))
            body = Body(self._data)
            self.body = body
            clock[0] = FETCH_TIMEOUT_SECONDS
            return {"Body": body}

    client = SlowGet()
    with pytest.raises(ValueError, match=E_DOWNLOAD_FAILED):
        dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=client)
    assert client.body.closed is True


def test_default_s3_client_uses_remaining_budget_and_no_retries(monkeypatch):
    """The default client lives in the SDK worker process: test its code in-process with a fake SDK."""
    captured = {}
    client = S3Down()
    client.close = lambda: None  # a real boto3 client has close(); without it the worker reports a cleanup warning

    class FakeConfig:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    boto3 = ModuleType("boto3")
    boto3.client = lambda service, *, config: client
    botocore = ModuleType("botocore")
    botocore.__path__ = []
    botocore_config = ModuleType("botocore.config")
    botocore_config.Config = FakeConfig
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.config", botocore_config)

    status, payload = s3_worker._download(
        {
            "bucket": "result-bucket",
            "key": "a.csv",
            "deadline": time.monotonic() + FETCH_TIMEOUT_SECONDS,
            "limit": MAX_DOWNLOAD_BYTES,
        }
    )

    assert (status, payload) == (s3_worker.SUCCESS, b"a;b\n")
    assert 0 < captured["connect_timeout"] <= FETCH_TIMEOUT_SECONDS
    assert 0 < captured["read_timeout"] <= FETCH_TIMEOUT_SECONDS
    assert captured["retries"] == {"total_max_attempts": 1, "mode": "standard"}


def test_encoding_fallback_order_is_exact():
    assert CSV_ENCODINGS == ("utf-8-sig", "cp1251")
    s3 = S3Down(data="a;b\n".encode("utf-8"))
    assert (
        dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=s3).encoding
        == "utf-8-sig"
    )
    # Lone 0xE9 is invalid UTF-8 but valid cp1251, so the second encoding wins.
    s3 = S3Down(data=b"a;\xe9\n")
    out = dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=s3)
    assert out.encoding == "cp1251" and out.content == "a;й\n"
    # cp1251 is total over bytes in CPython, so every non-UTF-8 byte falls through to it.
    s3 = S3Down(data=b"\x81")
    out = dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=s3)
    assert out.encoding == "cp1251" and out.content == "Ѓ"


@pytest.mark.parametrize(
    "raw",
    [
        "activity_id;activity_name;volume;measurement\nA1;Работа;1;m\n".encode("utf-16"),
        b"\xff\xfe" + "АБВГ".encode("utf-16-le"),
        b"\xfe\xff" + "АБВГ".encode("utf-16-be"),
        "activity_id;activity_name\n".encode("utf-16-le"),
        "activity_id;activity_name\n".encode("utf-16-be"),
        "activity_id;activity_name\n".encode("utf-32"),
        b"\x00\x00\xfe\xff" + "a;b\n".encode("utf-32-be"),
        b"activity_id;activity_name\x00;volume;measurement\n",
    ],
)
def test_utf16_utf32_and_nul_bytes_are_rejected_as_unsupported_encoding(raw: bytes):
    with pytest.raises(ValueError, match=E_ENCODING_UNSUPPORTED):
        dl.download_csv(DownloadRequest(csv_url="s3://result-bucket/a.csv"), environ=env_for(), s3_client=S3Down(data=raw))


def test_download_csv_signature_and_result_model():
    sig = inspect.signature(dl.download_csv)
    assert list(sig.parameters) == ["request", "environ", "http_client", "s3_client", "deadline"]
    assert sig.parameters["environ"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["deadline"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["deadline"].default is None
    assert get_type_hints(dl.download_csv)["return"] is DownloadedCsv
    assert set(DownloadedCsv.model_fields) == {"content", "encoding"}
    assert DownloadedCsv.model_config.get("frozen") is True
