"""Jev's synchronous HTTP exchange with a hard wall-clock limit, including DNS and response streaming."""

from pathlib import Path
import time
import logging

from mcp_transport.isolated_process import log_cleanup, run_isolated
from mcp_transport.isolated_diagnostics import WorkerFailed

logger = logging.getLogger(__name__)


class Response:
    def __init__(self, document):
        self.status_code = document["status"]
        self.headers = document["headers"]
        self._body = document.get("body")

    def json(self):
        return self._body


def post(url, *, json: dict, headers: dict, timeout: float, new_session: bool = True):
    import json as codec

    output = run_isolated(
        Path(__file__).with_name("jev_worker.py"), {"url": url, "body": json, "headers": headers, "timeout": timeout},
        time.monotonic() + timeout, 1_100_000,
        new_session=new_session,
    )
    document = codec.loads(output)
    log_cleanup(document)
    if document.get("error"):
        stage = document.get("stage")
        if stage not in ("request", "body", "decode"):
            stage = None
        kind = document.get("error_type")
        if kind not in ("TimeoutError", "ConnectionError", "ValueError", "RuntimeError"):
            kind = "WorkerFailed"
        status = document.get("status")
        if type(status) is not int or not 100 <= status <= 599:
            status = None
        logger.warning("[SEMANTIC_GRAPH][JEV] stage=%s error_type=%s status=%s -- exchange failed",
                       stage, kind, status)
        raise WorkerFailed()
    return Response(document)
