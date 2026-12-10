
import asyncio
from typing import Any

from semantic_mapping_adapter import GraphToolResponse, deliver_project_graph
from semantic_mapping_adapter.graph_delivery_models import GRAPH_DIAGNOSTIC_CODES, GRAPH_INPUT_CODES, GRAPH_SERVICE_CODES

GRAPH_TOOL_DESCRIPTION = f"""Map the works of a project-graph/v1 to the works of the normative catalog; ready returns planning_artifact.uri for schedule_project.

Check `status` before scheduling. needs_review: result.diagnostics lists the works left without a reference work
({', '.join(GRAPH_DIAGNOSTIC_CODES)}), there is no planning table. error: {{code, stage, message, retryable}} and no artifact
handles. Codes of a wrong input (stage validation, never retried): {', '.join(GRAPH_INPUT_CODES)}.
Codes of a failing service (retry only when retryable is true): {', '.join(GRAPH_SERVICE_CODES)}.
All model and S3 I/O runs off the event loop. The catalog and the destination are operator config.
"""


def register_graph_tool(mcp, slots, load_settings):
    @mcp.tool(description=GRAPH_TOOL_DESCRIPTION)
    async def map_project_graph(project: dict[str, Any]) -> GraphToolResponse:
        return await asyncio.to_thread(deliver_project_graph, project, slots, load_settings)

    return map_project_graph
