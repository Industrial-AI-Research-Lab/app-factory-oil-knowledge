"""FastMCP transport for semantic mapping: one tool, `map_project_graph`.

Transport-only concerns: concurrency and where settings are loaded. Mapping logic lives in `semantic_mapping_adapter`.
"""

import argparse
import logging
import os
import threading

from mcp.server.fastmcp import FastMCP

from mcp_transport import stateless_http_enabled
from semantic_mapping_adapter import load_reference_catalog, load_runtime_settings

from .graph_tool import register_graph_tool
from .transport_security import build_transport_security

logger = logging.getLogger(__name__)

HOST = "0.0.0.0"
try:
    PORT = int(os.environ.get("PORT", "8080"))
except ValueError:
    PORT = 8080
if not 1 <= PORT <= 65535:
    PORT = 8080
MCP_PATH = "/mcp"
# Peak worker footprint is MAX_CONCURRENT_REQUESTS * (1 + JEV_CONCURRENCY) Python processes inside 1Gi.
MAX_CONCURRENT_REQUESTS = 4

mcp = FastMCP(
    "semantic-mapping",
    host=HOST,
    port=PORT,
    stateless_http=stateless_http_enabled(),
    transport_security=build_transport_security(PORT),
)
request_slots = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)


def load_settings():
    """Settings of one call; an unusable catalog is a configuration error here, not a mapping failure in the worker."""
    settings = load_runtime_settings()
    load_reference_catalog(settings.normative_catalog)
    return settings


register_graph_tool(mcp, request_slots, load_settings)


def main(argv: list[str] | None = None) -> None:
    """Serve streamable-HTTP on http://0.0.0.0:PORT/mcp; the only accepted transport is streamable-http."""
    parser = argparse.ArgumentParser(prog="semantic_mapping_mcp")
    parser.add_argument(
        "--transport",
        default="streamable-http",
        choices=("streamable-http",),
        help="MCP transport (AppFactory mode: streamable-http)",
    )
    parser.parse_args(argv)
    logger.info("[SEMANTIC_MCP][SERVE] host=%s port=%d path=%s -- starting", HOST, PORT, MCP_PATH)
    mcp.run(transport="streamable-http")
