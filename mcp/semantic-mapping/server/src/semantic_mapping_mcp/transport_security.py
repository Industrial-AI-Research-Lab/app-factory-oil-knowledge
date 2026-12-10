"""DNS-rebinding allow-lists (exact Host and Origin) for the streamable-HTTP transport.

Defaults are loopback on the served port and on the published port (`MCP_PUBLISHED_PORT`); `MCP_ALLOWED_HOSTS` and
`MCP_ALLOWED_ORIGINS` replace them entirely. Entries are canonical `host[:port]` and `scheme://host[:port]`, never wildcards.
"""

import os
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings

_MCP_ALLOWED_HOSTS_ENV = "MCP_ALLOWED_HOSTS"
_MCP_ALLOWED_ORIGINS_ENV = "MCP_ALLOWED_ORIGINS"

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def _published_port() -> int | None:
    """Host port the container is published on (MCP_PUBLISHED_PORT), if any.

    The image cannot know the deployment, so the port comes from the environment; host clients send it in Host.
    """
    raw = os.environ.get("MCP_PUBLISHED_PORT", "").strip()
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= 65535 else None


def _default_hosts(port: int) -> tuple[str, ...]:
    """Loopback authorities on the served port and on the published port; bare loopback when served on 80/443."""
    ports = tuple(dict.fromkeys(value for value in (port, _published_port()) if value))
    hosts = [f"{host}:{value}" for value in ports for host in _LOOPBACK_HOSTS]
    if port in (80, 443):
        hosts += list(_LOOPBACK_HOSTS)
    return tuple(dict.fromkeys(hosts))


def _normalize_host(value: str) -> str:
    """Validate and canonicalize one exact Host authority; wildcards are forbidden."""
    if not value or value != value.strip() or "*" in value:
        raise ValueError("MCP allow-list entries must be exact hosts")
    try:
        parts = urlsplit(f"//{value}")
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError("invalid MCP Host allow-list entry") from None
    if not hostname or parts.username or parts.password or parts.path or parts.query or parts.fragment:
        raise ValueError("invalid MCP Host allow-list entry")
    normalized = f"[{hostname.lower()}]" if ":" in hostname else hostname.lower()
    if port is not None:
        normalized += f":{port}"
    if normalized != value.lower():
        raise ValueError("MCP Host allow-list entries must use canonical host:port syntax")
    return normalized


def _normalize_origin(value: str) -> str:
    """Validate one exact HTTP(S) origin without path, credentials, or wildcard."""
    if not value or value != value.strip() or "*" in value:
        raise ValueError("MCP allow-list entries must be exact origins")
    try:
        parts = urlsplit(value)
        scheme = parts.scheme.lower()
        authority = _normalize_host(parts.netloc)
    except ValueError:
        raise ValueError("invalid MCP Origin allow-list entry") from None
    if scheme not in {"http", "https"} or not parts.netloc or parts.path or parts.query or parts.fragment:
        raise ValueError("invalid MCP Origin allow-list entry")
    normalized = f"{scheme}://{authority}"
    if normalized != value.lower():
        raise ValueError("MCP Origin allow-list entries must use canonical origin syntax")
    return normalized


def _allow_list(
    raw: str | None,
    default: tuple[str, ...],
    *,
    normalize,
) -> list[str]:
    """Parse exact comma-separated entries or use service-local defaults."""
    if raw is None or not raw.strip():
        return [*default]
    entries = [part.strip() for part in raw.split(",")]
    if any(not part for part in entries):
        raise ValueError("MCP allow-list contains an empty entry")
    normalized = [normalize(part) for part in entries]
    return [*dict.fromkeys(normalized)]


def build_transport_security(port: int) -> TransportSecuritySettings:
    """DNS-rebinding protection for a server bound to `port` (the server itself binds 0.0.0.0)."""
    default_hosts = _default_hosts(port)
    default_origins = tuple(f"{scheme}://{host}" for scheme in ("http", "https") for host in default_hosts)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allow_list(os.environ.get(_MCP_ALLOWED_HOSTS_ENV), default_hosts, normalize=_normalize_host),
        allowed_origins=_allow_list(
            os.environ.get(_MCP_ALLOWED_ORIGINS_ENV), default_origins, normalize=_normalize_origin
        ),
    )
