"""Whole-project delivery with safe structured failures; artifacts are committed by the store."""

import logging

from pydantic import ValidationError

from .graph import map_project_graph
from .graph_execution import run_mapping
from .graph_artifacts import GraphArtifactLimitError, load_graph_artifact_store
from .graph_csv import PlanningCellLimitExceeded
from .graph_delivery_models import (
    E_GRAPH_ARTIFACT_FAILED,
    E_GRAPH_CAPACITY_EXCEEDED,
    E_GRAPH_CONFIG_INVALID,
    GRAPH_INPUT_CODES,
    GraphToolError,
    GraphToolResponse,
)
from .graph_models import (
    E_GRAPH_LIMIT_EXCEEDED,
    E_GRAPH_MAPPING_FAILED,
    E_GRAPH_SCHEMA_INVALID,
)
from .graph_validation import parse_project_graph, validate_project_graph

logger = logging.getLogger(__name__)


def _error(
    code: str, stage: str, message: str, retryable: bool = False, cause: BaseException | None = None
) -> GraphToolResponse:
    # Only the exception CLASS is logged: its message may carry hosts, paths or credentials.
    logger.warning(
        "[SEMANTIC_MCP][TOOL] tool=map_project_graph code=%s stage=%s error_type=%s -- failed",
        code,
        stage,
        type(cause).__name__ if cause is not None else "-",
    )
    return GraphToolResponse(
        status="error", error=GraphToolError(code=code, stage=stage, message=message, retryable=retryable)
    )


def deliver_project_graph(
    project, slots, load_settings, *, store_loader=load_graph_artifact_store, mapper=map_project_graph
) -> GraphToolResponse:
    """Run in a worker. The worker retains its slot even if the HTTP caller cancels."""
    try:
        request = parse_project_graph(project)
        validate_project_graph(request)
    except ValueError as exc:
        code = str(exc).partition(":")[0]
        return _error(
            code if code in GRAPH_INPUT_CODES else E_GRAPH_SCHEMA_INVALID, "validation", "invalid project graph"
        )
    if not slots.acquire(blocking=False):
        return _error(E_GRAPH_CAPACITY_EXCEEDED, "admission", "mapping capacity exceeded", True)
    store = None
    try:
        try:
            settings = load_settings()
            store = store_loader()
        except (ValidationError, ValueError) as exc:
            return _error(E_GRAPH_CONFIG_INVALID, "configuration", "mapping configuration invalid", cause=exc)
        except Exception as exc:
            return _error(E_GRAPH_ARTIFACT_FAILED, "storage", "artifact store unavailable", True, cause=exc)
        try:
            result = run_mapping(request, settings) if mapper is map_project_graph else mapper(request, settings)
        except PlanningCellLimitExceeded as exc:
            return _error(E_GRAPH_LIMIT_EXCEEDED, "validation", "table size limit exceeded", cause=exc)
        except Exception as exc:
            return _error(E_GRAPH_MAPPING_FAILED, "mapping", "mapping dependency failed", True, cause=exc)
        try:
            graph, planning = store.publish(result)
            response = GraphToolResponse(
                status="needs_review" if result.diagnostics else "ready",
                result=result,
                graph_artifact=graph,
                planning_artifact=planning,
            )
        except GraphArtifactLimitError as exc:
            return _error(E_GRAPH_LIMIT_EXCEEDED, "validation", "artifact size limit exceeded", cause=exc)
        except Exception as exc:
            return _error(E_GRAPH_ARTIFACT_FAILED, "storage", "artifact publication failed", True, cause=exc)
        return response
    finally:
        if store is not None:
            try:
                store.client.close()
            except Exception as exc:
                logger.warning("[SEMANTIC_MCP][ARTIFACT] error_type=%s -- client close failed", type(exc).__name__)
        slots.release()
