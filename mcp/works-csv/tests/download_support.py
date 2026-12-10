
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

from works_csv_adapter.config import WORKS_CSV_ALLOWED_HOSTS, WORKS_CSV_ALLOWED_S3_BUCKETS  # noqa: E402

GOOD_HOST = "allowed.invalid"
OTHER_HOST = "other.invalid"
# Public IP used only as a DNS answer; the fake client never contacts it.
STUB_GLOBAL_IP = "8.8.8.8"


def env_for(hosts: str | None = GOOD_HOST, buckets: str | None = "result-bucket") -> dict:
    """Deterministic environ mapping for download tests; `None` leaves the variable unset."""
    env: dict = {}
    if hosts is not None:
        env[WORKS_CSV_ALLOWED_HOSTS] = hosts
    if buckets is not None:
        env[WORKS_CSV_ALLOWED_S3_BUCKETS] = buckets
    return env


def dns_answers(monkeypatch, *addresses: str) -> list:
    """Replace the system resolver for this test only; returns the list of looked-up host names."""
    looked_up: list = []

    def fake_getaddrinfo(host, *args, **kwargs):
        looked_up.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    return looked_up


class Resp:
    """Fake HTTPS response with controllable status, headers and body."""

    def __init__(self, body: bytes = b"a;b\n", status: int = 200, headers: dict | None = None, chunks=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self._chunks = chunks
        self.closed = False

    def iter_content(self, size: int = 65536):
        if self._chunks is not None:
            yield from self._chunks
            return
        yield self._body

    def arm_read_timeout(self, seconds: float) -> None:
        """The HttpClient contract; a canned body has no socket to bound."""

    def close(self) -> None:
        self.closed = True


class Http:
    """Fake HTTPS client recording GET calls; it never connects."""

    def __init__(self, resp: Resp | None = None, exc: Exception | None = None):
        self.resp = resp or Resp()
        self.exc = exc
        self.calls: list = []

    def get(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        if self.exc is not None:
            raise self.exc
        return self.resp


class Body:
    """Fake S3 streaming body supporting iter_content, read and close."""

    def __init__(self, data: bytes):
        self._data = data
        self.closed = False

    def iter_content(self, size: int = 65536):
        yield self._data

    def read(self, size: int = 65536) -> bytes:
        data, self._data = self._data, b""
        return data

    def close(self) -> None:
        self.closed = True


class S3Down:
    """Fake S3 client with bounded head and get calls."""

    def __init__(self, data: bytes = b"a;b\n", length=None, head_exc=None, get_exc=None):
        self._data = data
        self._length = length
        self._head_exc = head_exc
        self._get_exc = get_exc
        self.head_calls: list = []
        self.get_calls: list = []

    def head_object(self, Bucket: str, Key: str):
        self.head_calls.append((Bucket, Key))
        if self._head_exc is not None:
            raise self._head_exc
        if self._length is not None:
            return {"ContentLength": self._length}
        return {}

    def get_object(self, Bucket: str, Key: str):
        self.get_calls.append((Bucket, Key))
        if self._get_exc is not None:
            raise self._get_exc
        return {"Body": Body(self._data)}
