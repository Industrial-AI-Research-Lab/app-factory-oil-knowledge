"""Direct HTTPS transport pinned to a caller-validated address; ignores proxy settings."""

import http.client
import socket
import ssl
from typing import Protocol
from urllib.parse import urlsplit

__all__ = ("HttpClient", "PinnedHttpClient")


class HttpClient(Protocol):
    """Client contract; implementations must honor every security option.

    The returned response must also offer `arm_read_timeout(seconds)`: `download` passes it to `drain`, which arms it
    before each body read so that a stalled read is bounded by the remaining budget.
    """

    def get(
        self,
        url: str,
        *,
        timeout: float,
        stream: bool,
        allow_redirects: bool,
        resolved_ip: str,
        tls_hostname: str,
        host_header: str,
    ) -> object:
        """GET once from the pre-resolved address without re-resolving."""
        ...


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pre-validated IP; SNI and certificate checks use the original host."""

    def __init__(self, host: str, ip: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self) -> None:
        raw = socket.create_connection((self._ip, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


class _NativeResponse:
    """Minimal response surface over http.client that the downloader needs."""

    def __init__(self, connection: _PinnedHTTPSConnection, response: http.client.HTTPResponse, sock: object):
        # `sock` is kept from before getresponse(): http.client drops its own reference after a `Connection: close`.
        self._connection = connection
        self._response = response
        self._sock = sock
        self.status_code = response.status
        self.headers = dict(response.getheaders())

    def arm_read_timeout(self, seconds: float) -> None:
        """Bound the next socket read by the remaining budget. Named apart from botocore's `set_socket_timeout`, which
        `drain` would otherwise pick up on S3 bodies and call after the stream has closed."""
        if self._sock is not None:
            self._sock.settimeout(seconds)

    def iter_content(self, size: int):
        while chunk := self._response.read1(size):
            yield chunk

    def close(self) -> None:
        self._response.close()
        self._connection.close()
        if self._sock is not None:
            self._sock.close()


class PinnedHttpClient:
    """The default `HttpClient`; redirects are followed by the caller, which revalidates every hop."""

    def get(
        self,
        url: str,
        *,
        timeout: float,
        stream: bool,
        allow_redirects: bool,
        resolved_ip: str,
        tls_hostname: str,
        host_header: str,
    ) -> object:
        parts = urlsplit(url)
        port = parts.port or 443
        target = parts.path + (("?" + parts.query) if parts.query else "")
        connection = _PinnedHTTPSConnection(tls_hostname, resolved_ip, port, timeout)
        sock, response = None, None
        try:
            connection.request("GET", target, headers={"Host": host_header, "Accept-Encoding": "identity"})
            sock = connection.sock
            response = connection.getresponse()
            return _NativeResponse(connection, response, sock)
        except BaseException:
            # http.client may already have dropped its socket reference, so the kept socket and the response are closed here.
            if response is not None:
                response.close()
            connection.close()
            if sock is not None:
                sock.close()
            raise
