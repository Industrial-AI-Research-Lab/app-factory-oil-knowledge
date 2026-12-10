"""Strictly local, non-mutating MongoDB context reads for the graph demo."""

from __future__ import annotations

import ipaddress
import logging
import os
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo.uri_parser import parse_uri

from local_api import LocalDemoError


logger = logging.getLogger(__name__)
_LOCAL_URI_ERROR = "MONGODB_URI must target a single local loopback host"
_LOOPBACK_IPS = {ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")}


def require_local_mongodb_uri(uri: str) -> None:
    """Reject SRV, multi-host, malformed, and non-loopback MongoDB targets."""
    try:
        scheme = urlsplit(uri).scheme.lower()
    except ValueError:
        raise LocalDemoError(_LOCAL_URI_ERROR) from None
    if scheme != "mongodb":
        raise LocalDemoError(_LOCAL_URI_ERROR)
    try:
        parsed = parse_uri(uri)
    except Exception:
        raise LocalDemoError(_LOCAL_URI_ERROR) from None
    nodes = parsed.get("nodelist")
    if not isinstance(nodes, list) or len(nodes) != 1:
        raise LocalDemoError(_LOCAL_URI_ERROR)
    host = str(nodes[0][0])
    if host.casefold() == "localhost":
        return
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise LocalDemoError(_LOCAL_URI_ERROR) from None
    if address not in _LOOPBACK_IPS:
        raise LocalDemoError(_LOCAL_URI_ERROR)


async def load_required_context(
    project_id: str,
    *,
    environ: Mapping[str, str] = os.environ,
    client_factory: Callable[..., Any] | None = None,
) -> dict:
    """Read persisted demo outputs directly from the local projects collection."""
    uri = environ.get("MONGODB_URI", "").strip()
    database = environ.get("MONGODB_DATABASE", "").strip()
    missing = [
        name
        for name, value in (("MONGODB_URI", uri), ("MONGODB_DATABASE", database))
        if not value
    ]
    if missing:
        raise LocalDemoError(
            f"missing required environment variables: {', '.join(missing)}"
        )
    require_local_mongodb_uri(uri)
    client_factory = client_factory or AsyncIOMotorClient
    client = client_factory(
        uri,
        serverSelectionTimeoutMS=5000,
        directConnection=True,
    )
    try:
        try:
            doc = await client[database].projects.find_one(
                {"project_id": project_id},
                {"context": 1, "_id": 0},
            )
        except Exception:
            raise LocalDemoError(
                f"local MongoDB context read failed for project {project_id}"
            ) from None
    finally:
        try:
            client.close()
        except Exception:
            logger.warning(
                "[GRAPH_DEMO] project_id=%s mongodb_close_failed=true", project_id
            )
    context = doc.get("context") if isinstance(doc, dict) else None
    if not isinstance(context, dict):
        raise LocalDemoError(f"project {project_id} has no persisted SharedContext")
    context.pop("updated_at", None)
    custom_context = context.get("custom_context")
    if not isinstance(custom_context, dict):
        custom_context = {}
    missing_outputs = [
        key
        for key in ("graph_write_result", "graph_analysis_report")
        if not custom_context.get(key)
    ]
    if missing_outputs:
        raise LocalDemoError(
            f"project {project_id} context is missing: {', '.join(missing_outputs)}"
        )
    return context


def require_analysis_report(report: Any, district_rows: list[dict]) -> dict:
    expected = {
        "districts": district_rows,
        "total_capacity": sum(row.get("capacity", 0) for row in district_rows),
    }
    if report != expected:
        raise LocalDemoError(
            f"analysis report mismatch: expected {expected}, got {report}"
        )
    return report
