"""HTTPS download on the production path: the default PinnedHttpClient, refusals before any connection.

The resolver is `socket.getaddrinfo`, replaced per test. The pinned connection class is replaced with a tripwire
where a test asserts that nothing connects. The address table at the end must match planning's worker tests.
"""

import socket

import pytest

import works_csv_adapter.download as dl
from works_csv_adapter.config import (
    E_DOWNLOAD_FAILED,
    E_LIMIT_DOWNLOAD,
    E_URL_FORBIDDEN,
    E_URL_INVALID,
    FETCH_TIMEOUT_SECONDS,
    MAX_DOWNLOAD_BYTES,
)
from works_csv_adapter.download import DownloadedCsv
from works_csv_adapter.models import DownloadRequest
from download_support import GOOD_HOST, OTHER_HOST, STUB_GLOBAL_IP, Http, Resp, dns_answers, env_for

HTTPS_URL = f"https://{GOOD_HOST}/a.csv"


def _no_connection(monkeypatch) -> None:
    """Any attempt to open a TCP connection fails the test: the public socket call is the tripwire."""

    def tripwire(*args, **kwargs):
        raise AssertionError("connected before the address was validated")

    monkeypatch.setattr(socket, "create_connection", tripwire)


def test_https_happy_path_uses_fake_client_only(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    client = Http(Resp(body=b"a;b\n"))
    out = dl.download_csv(DownloadRequest(csv_url=f"https://{GOOD_HOST}/data.csv"), environ=env_for(), http_client=client)
    assert isinstance(out, DownloadedCsv) and out.content == "a;b\n" and out.encoding == "utf-8-sig"
    assert len(client.calls) == 1 and client.calls[0][0] == f"https://{GOOD_HOST}/data.csv"
    assert 0 < client.calls[0][1]["timeout"] <= FETCH_TIMEOUT_SECONDS
    assert client.calls[0][1]["allow_redirects"] is False
    assert client.calls[0][1]["resolved_ip"] == STUB_GLOBAL_IP


def test_https_fail_closed_without_allowlist(monkeypatch):
    looked_up = dns_answers(monkeypatch, STUB_GLOBAL_IP)
    client = Http()
    with pytest.raises(ValueError, match=E_URL_FORBIDDEN):
        dl.download_csv(DownloadRequest(csv_url=HTTPS_URL), environ={}, http_client=client)
    assert client.calls == [] and looked_up == []


def test_https_rejects_non_allowlisted_host_before_resolving(monkeypatch):
    looked_up = dns_answers(monkeypatch, STUB_GLOBAL_IP)
    client = Http()
    with pytest.raises(ValueError, match=E_URL_FORBIDDEN):
        dl.download_csv(DownloadRequest(csv_url=f"https://{OTHER_HOST}/a.csv"), environ=env_for(), http_client=client)
    assert client.calls == [] and looked_up == []


@pytest.mark.parametrize(
    "answers",
    [
        ("10.0.0.5",),
        ("127.0.0.1",),
        ("169.254.169.254",),
        ("::1",),
        ("224.0.0.1",),
        ("0.0.0.0",),
        ("100.64.0.1",),
        ("::ffff:127.0.0.1",),
        (STUB_GLOBAL_IP, "10.0.0.5"),
    ],
)
def test_default_client_refuses_any_non_public_dns_answer(monkeypatch, answers):
    """The production client path: DNS answers a private address, so nothing connects."""
    dns_answers(monkeypatch, *answers)
    _no_connection(monkeypatch)
    with pytest.raises(ValueError) as exc:
        dl.download_csv(DownloadRequest(csv_url=HTTPS_URL), environ=env_for())
    assert str(exc.value).split(":")[0] == E_URL_FORBIDDEN


def test_literal_loopback_is_refused_without_dns(monkeypatch):
    looked_up = dns_answers(monkeypatch, STUB_GLOBAL_IP)
    _no_connection(monkeypatch)
    with pytest.raises(ValueError, match=E_URL_FORBIDDEN):
        dl.download_csv(DownloadRequest(csv_url="https://127.0.0.1/data.csv"), environ=env_for(hosts="127.0.0.1"))
    assert looked_up == []


def test_https_redirect_to_forbidden_host_rejected(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    client = Http(Resp(body=b"", status=302, headers={"Location": f"https://{OTHER_HOST}/evil.csv"}))
    with pytest.raises(ValueError, match=E_URL_FORBIDDEN):
        dl.download_csv(DownloadRequest(csv_url=HTTPS_URL), environ=env_for(), http_client=client)
    assert len(client.calls) == 1


def test_every_redirect_hop_is_resolved_and_refused_when_private(monkeypatch):
    """An allowlisted second host that resolves privately is refused on its own hop, not trusted from hop one."""
    looked_up = []

    def resolver(host, *args, **kwargs):
        looked_up.append(host)
        address = "10.0.0.9" if host == "second.invalid" else STUB_GLOBAL_IP
        return [(2, 1, 6, "", (address, 443))]

    monkeypatch.setattr(dl.socket, "getaddrinfo", resolver)
    client = Http(Resp(body=b"", status=302, headers={"Location": "https://second.invalid/b.csv"}))
    with pytest.raises(ValueError, match=E_URL_FORBIDDEN):
        dl.download_csv(
            DownloadRequest(csv_url=HTTPS_URL),
            environ=env_for(hosts=f"{GOOD_HOST},second.invalid"),
            http_client=client,
        )
    assert looked_up == [GOOD_HOST, "second.invalid"]
    assert len(client.calls) == 1


def test_content_length_bound_enforced_before_body(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    big = Resp(body=b"x", headers={"Content-Length": str(MAX_DOWNLOAD_BYTES + 1)})
    with pytest.raises(ValueError, match=E_LIMIT_DOWNLOAD):
        dl.download_csv(DownloadRequest(csv_url=f"https://{GOOD_HOST}/big.csv"), environ=env_for(), http_client=Http(big))


def test_chunked_body_bound_enforced(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    chunk = b"x" * 65536
    count = MAX_DOWNLOAD_BYTES // len(chunk) + 2
    with pytest.raises(ValueError, match=E_LIMIT_DOWNLOAD):
        dl.download_csv(
            DownloadRequest(csv_url=f"https://{GOOD_HOST}/big.csv"),
            environ=env_for(),
            http_client=Http(Resp(chunks=[chunk] * count)),
        )


def test_https_too_many_redirects_failed(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    loop = Resp(body=b"", status=302, headers={"Location": f"https://{GOOD_HOST}/loop.csv"})
    with pytest.raises(ValueError, match=E_DOWNLOAD_FAILED) as exc:
        dl.download_csv(DownloadRequest(csv_url=f"https://{GOOD_HOST}/start.csv"), environ=env_for(), http_client=Http(loop))
    assert "too many redirects" in str(exc.value)


@pytest.mark.parametrize(
    "location,code",
    [
        ("http://allowed.invalid/b.csv", E_URL_INVALID),
        ("  ", E_URL_INVALID),
        ("https://allowed.invalid/", E_URL_INVALID),
    ],
)
def test_https_bad_redirect_targets(monkeypatch, location, code):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    resp = Resp(body=b"", status=302, headers={"Location": location})
    with pytest.raises(ValueError, match=code):
        dl.download_csv(DownloadRequest(csv_url=f"https://{GOOD_HOST}/start.csv"), environ=env_for(), http_client=Http(resp))


def test_https_304_is_not_redirect(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    with pytest.raises(ValueError, match=E_DOWNLOAD_FAILED):
        dl.download_csv(DownloadRequest(csv_url=HTTPS_URL), environ=env_for(), http_client=Http(Resp(status=304)))


def test_https_content_length_lie_caught_by_drain(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    lying = Resp(body=b"z" * (MAX_DOWNLOAD_BYTES + 1), headers={"Content-Length": "10"})
    with pytest.raises(ValueError, match=E_LIMIT_DOWNLOAD):
        dl.download_csv(DownloadRequest(csv_url=HTTPS_URL), environ=env_for(), http_client=Http(lying))


def test_safe_errors_hide_url_canary_and_body(monkeypatch):
    dns_answers(monkeypatch, STUB_GLOBAL_IP)
    canary = "CANARY-9f3a-body"
    url = f"https://{GOOD_HOST}/path-{canary}.csv"
    with pytest.raises(ValueError) as exc:
        dl.download_csv(DownloadRequest(csv_url=url), environ=env_for(), http_client=Http(exc=RuntimeError(f"boom {canary}")))
    assert str(exc.value).split(":")[0] in (E_DOWNLOAD_FAILED, E_URL_FORBIDDEN, E_URL_INVALID)
    assert canary not in str(exc.value) and url not in str(exc.value)
    assert exc.value.__cause__ is None


# Same table as mcp/planning/tests/test_https_worker_security.py::ADDRESS_TABLE. Edit both or neither.
ADDRESS_TABLE = [
    ("8.8.8.8", True),
    ("2001:4860:4860::8888", True),
    ("::ffff:8.8.8.8", True),
    ("10.0.0.5", False),
    ("172.16.0.1", False),
    ("192.168.1.1", False),
    ("127.0.0.1", False),
    ("::1", False),
    ("::ffff:127.0.0.1", False),
    ("169.254.169.254", False),
    ("fe80::1", False),
    ("100.64.0.1", False),
    ("224.0.0.1", False),
    ("0.0.0.0", False),
    ("::", False),
    ("fec0::1", False),
    ("64:ff9b::a00:1", False),
    ("64:ff9b::7f00:1", False),
    ("64:ff9b::808:808", True),
    ("2002:c0a8:101::1", False),
    ("2002:7f00:1::1", False),
    ("2002:808:808::1", True),
    ("240.0.0.1", False),
    ("bad", False),
    ("", False),
]


@pytest.mark.parametrize("address,public", ADDRESS_TABLE)
def test_public_address_table(address, public):
    assert dl.public_address(address) is public
