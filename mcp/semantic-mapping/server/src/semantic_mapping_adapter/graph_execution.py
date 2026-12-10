"""Total mapping budget: Jev calls, retries and cleanup.

Typed choices stop a reserve before the hard deadline, so the worker can return what it mapped.
"""

from pathlib import Path
import json
import logging
import time

from .graph_csv import PlanningCellLimitExceeded
from .graph_models import E_GRAPH_MAPPING_FAILED, MappedGraphResult
from mcp_transport.isolated_process import log_cleanup, run_isolated
from .log_relay import StreamReplay, replay
from .worker_settings import worker_settings


RESERVE_FRACTION = 0.1
logger = logging.getLogger(__name__)
RESERVE_BOUNDS = (3.0, 10.0)  # covers the nested Jev worker's bounded cleanup and the result serialization


def result_reserve(total_seconds):
    return min(max(total_seconds * RESERVE_FRACTION, RESERVE_BOUNDS[0]), RESERVE_BOUNDS[1])


def run_mapping(project, settings):
    configuration = worker_settings(settings)
    deadline = time.monotonic() + settings.jev_total_seconds
    log_stream = StreamReplay()
    try:
        output = run_isolated(
            Path(__file__).with_name("graph_worker.py"),
            {
                "project": project.model_dump(mode="json"),
                "settings": configuration,
                "choice_deadline": deadline - result_reserve(settings.jev_total_seconds),
                "stream_logs": True,
            },
            deadline,
            30_000_000,
            on_stderr=log_stream.feed,
        )
        response = json.loads(output)
        log_cleanup(response)
        replay(response.get("log_records"), dropped=response.get("log_dropped", 0))
    except Exception as exc:  # noqa: BLE001 - redact unexpected worker and decoding failures
        logger.warning(
            "[SEMANTIC_GRAPH][WORKER] op=run_mapping error_type=%s -- worker reply unusable", type(exc).__name__
        )
        raise RuntimeError(E_GRAPH_MAPPING_FAILED) from None
    if response.get("error") == "limit":
        raise PlanningCellLimitExceeded()
    if response.get("error"):
        raise RuntimeError(E_GRAPH_MAPPING_FAILED)
    return MappedGraphResult.model_validate(response["result"])
