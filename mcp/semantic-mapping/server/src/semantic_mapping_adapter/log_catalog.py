"""Allowlisted worker log formats. tests/unit/test_log_catalog.py checks that this set matches the source;
any new or changed worker log call must be updated here in the same change."""

UNLISTED_TEMPLATE = "unlisted log template"

TEMPLATES = frozenset({
    UNLISTED_TEMPLATE,
    '[NETWORK_WORKER] stage=admission -- deadline exceeded',
    '[NETWORK_WORKER] stage=body_close error_type=%s -- response body close failed',
    '[NETWORK_WORKER] stage=cleanup error_type=%s -- client close failed',
    '[NETWORK_WORKER] stage=cleanup error_type=%s -- exit unknown, retaining admission',
    '[NETWORK_WORKER] stage=cleanup error_type=%s -- pipe close failed',
    '[NETWORK_WORKER] stage=dependency error_type=%s -- child reported diagnostics',
    '[NETWORK_WORKER] stage=execution -- deadline exceeded',
    '[NETWORK_WORKER] stage=execution error_type=%s -- failed',
    '[NETWORK_WORKER] stage=kill error_type=%s -- termination failed',
    '[NETWORK_WORKER] stage=pipe stream=%s -- output limit exceeded',
    '[NETWORK_WORKER] stage=reap error_type=%s -- could not start, retaining admission',
    '[NETWORK_WORKER] stage=reap error_type=%s -- retaining admission',
    '[S3_TRANSFER] error_type=worker_failure cause=%s -- transfer failed',
    '[SEMANTIC_GRAPH][JEV] reason=%s status=%s error_type=%s -- typed choice failed',
    '[SEMANTIC_GRAPH][JEV] reason=budget -- choice stopped at the end of the budget',
    '[SEMANTIC_GRAPH][JEV] stage=%s error_type=%s status=%s -- exchange failed',
    '[SEMANTIC_MCP][ADAPTER] op=map_project_graph diagnostics=%d -- Planning output blocked',
    '[SEMANTIC_MCP][ADAPTER] op=map_project_graph diagnostics=%d -- finished',
    '[SEMANTIC_MCP][ADAPTER] op=map_project_graph works=%d nodes=%d -- start',
    '[SEMANTIC_MCP][CATALOG] error_type=%s -- normative catalog cannot be used',
    '[SEMANTIC_MCP][MAPPING] op=worker error_type=%s -- mapping failed',
    '[SEMANTIC_MCP][MAPPING] scope=works no_reference=%d -- the catalog has no work in the unit',
    '[SEMANTIC_MCP][MAPPING] scope=works choice_failed=%d out_of_time=%d -- works left unmapped',
    '[SEMANTIC_MCP][MAPPING] scope=works error_type=%s in_a_row=%d -- typed choice failed',
    'planning cell limit exceeded',
})

# Exception class names that the worker may log as `error_type`. Anything else is relayed as <redacted>.
ERROR_TYPES = frozenset({
    "ValueError", "TypeError", "KeyError", "IndexError", "AttributeError", "RuntimeError", "OSError",
    "TimeoutError", "ConnectionError", "ConnectionRefusedError", "ConnectionResetError", "BrokenPipeError",
    "JSONDecodeError", "WorkerFailed", "Timeout", "ConnectTimeout", "ReadTimeout", "HTTPError", "RequestException",
    "PlanningCellLimitExceeded", "ValidationError", "FileNotFoundError", "PermissionError",
})
