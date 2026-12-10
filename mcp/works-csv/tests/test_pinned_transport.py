"""PinnedHttpClient against a real local TLS server, driven through the production call site `download._fetch_https`.

A failed exchange closes its socket, a silent or trickling body cannot outlive the download budget.

No DNS: the host is the literal 127.0.0.1. Two public seams are replaced for this file only: the trust store
(`ssl.create_default_context`, so the throwaway certificate is accepted) and `download.public_address` (so loopback
passes the address policy the production code applies to real answers).
"""

import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

import works_csv_adapter.download as dl  # noqa: E402
from works_csv_adapter.config import E_DOWNLOAD_FAILED  # noqa: E402
from works_csv_adapter.http_transport import PinnedHttpClient  # noqa: E402

NAME = "allowed.invalid"
LOOPBACK = "127.0.0.1"


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    directory = tmp_path_factory.mktemp("tls")
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "1", "-subj", f"/CN={NAME}", "-addext", f"subjectAltName=DNS:{NAME},IP:{LOOPBACK}"],
        check=True, capture_output=True,
    )
    return cert, key


@pytest.fixture
def trusted(monkeypatch, certificate):
    cert, _ = certificate
    original = ssl.create_default_context
    monkeypatch.setattr(ssl, "create_default_context", lambda *args, **kwargs: original(cafile=str(cert)))
    monkeypatch.setattr(dl, "public_address", lambda raw: True)


class TlsServer:
    """One connection, one behaviour: `drop` closes after the request; `silent` sends nothing after it; `trickle`
    sends one byte every 50 ms; `stall` sends the headers and then nothing."""

    def __init__(self, certificate, behaviour: str, *, header_delay: float = 0.0):
        cert, key = certificate
        self.behaviour = behaviour
        self.header_delay = header_delay
        self.release = threading.Event()
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(str(cert), str(key))
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            raw, _ = self.listener.accept()
        except OSError:
            return
        with raw:
            try:
                with self.context.wrap_socket(raw, server_side=True) as tls:
                    request = b""
                    while b"\r\n\r\n" not in request:
                        chunk = tls.recv(1024)
                        if not chunk:
                            return
                        request += chunk
                    if self.behaviour == "drop":
                        return
                    if self.behaviour == "silent":
                        self.release.wait(20)
                        return
                    time.sleep(self.header_delay)
                    tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\nConnection: close\r\n\r\n")
                    if self.behaviour == "stall":
                        self.release.wait(20)
                        return
                    for _ in range(200):
                        tls.sendall(b"x")
                        time.sleep(0.05)
            except (OSError, ssl.SSLError):
                return

    def close(self):
        self.release.set()
        self.listener.close()
        self.thread.join(timeout=15)


def _get(port: int, timeout: float):
    return PinnedHttpClient().get(
        f"https://{NAME}:{port}/a.csv",
        timeout=timeout,
        stream=True,
        allow_redirects=False,
        resolved_ip="127.0.0.1",
        tls_hostname=NAME,
        host_header=f"{NAME}:{port}",
    )


def _open_sockets() -> set:
    """Socket descriptors of this process, by kernel identity; other descriptors are ignored."""
    found = set()
    for name in os.listdir("/proc/self/fd"):
        try:
            target = os.readlink(f"/proc/self/fd/{name}")
        except OSError:
            continue
        if target.startswith("socket:"):
            found.add(target)
    return found


@pytest.mark.skipif(sys.platform != "linux", reason="counts socket descriptors through /proc/self/fd")
def test_a_failed_exchange_releases_its_socket_while_its_exception_is_still_alive(trusted, certificate):
    """The exception keeps its traceback, and the traceback keeps the frame's locals. The socket must be closed by
    the failure itself, not left to the traceback's lifetime."""
    server = TlsServer(certificate, "silent")
    try:
        before = _open_sockets()
        with pytest.raises(OSError) as failure:
            _get(server.port, timeout=0.5)
        server.release.set()
        server.thread.join(timeout=15)
        still_open = _open_sockets() - before
        assert failure.value is not None
    finally:
        server.close()
    assert still_open == set(), "the socket of the failed exchange is open while its exception is alive"


def _fetch(port: int, budget: float):
    """The production HTTPS read: the same call the download path makes, with the same arm hook."""
    return dl._fetch_https(f"https://{LOOPBACK}:{port}/a.csv", frozenset({LOOPBACK}), PinnedHttpClient(),
                           time.monotonic() + budget)


def test_a_trickling_body_is_stopped_at_the_budget(trusted, certificate):
    server = TlsServer(certificate, "trickle")
    try:
        started = time.monotonic()
        with pytest.raises(ValueError, match=E_DOWNLOAD_FAILED):
            _fetch(server.port, budget=1.0)
        elapsed = time.monotonic() - started
    finally:
        server.close()
    # The budget is 1 s; one byte arrives every 50 ms, so a per-chunk check fails within about 1 s. Reading the
    # whole 65536-byte block would have waited for the server to finish its 10 s of trickle.
    assert elapsed < 3.0, elapsed


def test_a_silent_stall_is_stopped_at_the_budget(trusted, certificate):
    """Headers arrive 1.8 s into a 2.0 s budget, then no body byte. The connection timeout is the 2.0 s budget as
    of the request, so a body read started at 1.8 s would wait until 3.8 s unless it is armed to the time left.
    If `_fetch_https` stops passing its arm hook, this test fails with about 3.8 s."""
    server = TlsServer(certificate, "stall", header_delay=1.8)
    try:
        started = time.monotonic()
        with pytest.raises(ValueError, match=E_DOWNLOAD_FAILED):
            dl._fetch_https(f"https://{LOOPBACK}:{server.port}/a.csv", frozenset({LOOPBACK}), PinnedHttpClient(),
                            time.monotonic() + 2.0)
        elapsed = time.monotonic() - started
    finally:
        server.close()
    assert elapsed < 3.0, elapsed
