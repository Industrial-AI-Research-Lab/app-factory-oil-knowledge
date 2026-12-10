
import json
from collections import deque

from pydantic import ValidationError

from .graph_models import (
    E_GRAPH_CYCLE,
    E_GRAPH_DUPLICATE_ID,
    E_GRAPH_EMPTY,
    E_GRAPH_HIERARCHY_INVALID,
    E_GRAPH_LIMIT_EXCEEDED,
    E_GRAPH_SCHEMA_INVALID,
    E_GRAPH_UNKNOWN_HIERARCHY,
    E_GRAPH_UNKNOWN_PARENT,
    E_GRAPH_UNKNOWN_PREDECESSOR,
    GRAPH_MAX_EDGES_PER_WORK,
    GRAPH_MAX_NODES,
    GRAPH_MAX_TEXT_CHARS,
    GRAPH_MAX_WORKS,
    PLANNING_CELL_LIMIT,
    GraphMappingRequest,
    HierarchyNodeInput,
    WorkNodeInput,
)


def _fail(code: str, hint: str) -> ValueError:
    return ValueError(f"{code}: {hint}")


def parse_project_graph(project: GraphMappingRequest | dict) -> GraphMappingRequest:
    """Validate the schema without echoing Pydantic inputs in error messages."""
    try:
        if isinstance(project, GraphMappingRequest):
            return project
        return GraphMappingRequest.model_validate(project)
    except (ValidationError, TypeError, ValueError):
        raise _fail(E_GRAPH_SCHEMA_INVALID, "invalid project graph") from None


def validate_project_graph(
    request: GraphMappingRequest,
) -> tuple[dict[str, HierarchyNodeInput], dict[str, WorkNodeInput]]:
    """Check limits, references, hierarchy levels and dependency DAG before I/O."""
    if not request.works:
        raise _fail(E_GRAPH_EMPTY, "empty graph")
    if len(request.works) > GRAPH_MAX_WORKS or len(request.hierarchy) > GRAPH_MAX_NODES:
        raise _fail(E_GRAPH_LIMIT_EXCEEDED, "too many works or nodes")
    texts = []
    for node in request.hierarchy:
        texts.extend((node.id, node.name, node.parent_id or ""))
    for work in request.works:
        if len(work.edges) > GRAPH_MAX_EDGES_PER_WORK:
            raise _fail(E_GRAPH_LIMIT_EXCEEDED, "too many edges")
        # Planning refuses two links of one type between the same works; SS and FF of one pair are fine.
        if len({edge[:2] for edge in work.edges}) != len(work.edges):
            raise _fail(E_GRAPH_SCHEMA_INVALID, "repeated link")
        # The edges cell is known from the input; the structure and standard cells only after mapping.
        if len(json.dumps(work.edges, ensure_ascii=False)) > PLANNING_CELL_LIMIT:
            raise _fail(E_GRAPH_LIMIT_EXCEEDED, "edges do not fit one cell of the Planning table")
        texts.extend((work.id, work.name, work.measurement, work.hierarchy_id))
        texts.extend(edge[0] for edge in work.edges)
    if any(len(text) > 4096 for text in texts) or sum(map(len, texts)) > GRAPH_MAX_TEXT_CHARS:
        raise _fail(E_GRAPH_LIMIT_EXCEEDED, "text budget exceeded")
    node_by_id = {node.id: node for node in request.hierarchy}
    work_by_id = {work.id: work for work in request.works}
    # Planning rejects IDs duplicated after whitespace stripping. Do not rewrite IDs.
    if len({node.id.strip() for node in request.hierarchy}) != len(request.hierarchy):
        raise _fail(E_GRAPH_DUPLICATE_ID, "duplicate node id")
    if len({work.id.strip() for work in request.works}) != len(request.works):
        raise _fail(E_GRAPH_DUPLICATE_ID, "duplicate work id")
    for node in request.hierarchy:
        if node.parent_id is not None and node.parent_id not in node_by_id:
            raise _fail(E_GRAPH_UNKNOWN_PARENT, "unknown parent")
    for work in request.works:
        if work.hierarchy_id not in node_by_id:
            raise _fail(E_GRAPH_UNKNOWN_HIERARCHY, "unknown hierarchy")
        if any(edge[0] not in work_by_id for edge in work.edges):
            raise _fail(E_GRAPH_UNKNOWN_PREDECESSOR, "unknown predecessor")
    for node in request.hierarchy:
        if node.parent_id is None:
            if node.level != 1:
                raise _fail(E_GRAPH_HIERARCHY_INVALID, "root level must be 1")
        elif node_by_id[node.parent_id].level + 1 != node.level:
            raise _fail(E_GRAPH_HIERARCHY_INVALID, "child level must be parent level + 1")
    # Strict level increase excludes hierarchy cycles and bounds ancestor walks.
    for work in request.works:
        minimum_structure = [
            [node.id, "", node.level, node.priority if node.priority is not None else 1]
            for node in ancestor_chain(work, node_by_id)
        ]
        if len(json.dumps(minimum_structure, ensure_ascii=False)) > PLANNING_CELL_LIMIT:
            raise _fail(E_GRAPH_LIMIT_EXCEEDED, "structure does not fit one cell of the Planning table")
    successors: dict[str, list[str]] = {work.id: [] for work in request.works}
    indegree = {work.id: 0 for work in request.works}
    for work in request.works:
        for predecessor, _, _ in work.edges:
            successors[predecessor].append(work.id)
            indegree[work.id] += 1
    queue = deque(work_id for work_id, degree in indegree.items() if degree == 0)
    visited = 0
    while queue:
        current = queue.popleft()
        visited += 1
        for successor in successors[current]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                queue.append(successor)
    if visited != len(request.works):
        raise _fail(E_GRAPH_CYCLE, "dependency cycle")
    return node_by_id, work_by_id


def ancestor_chain(work: WorkNodeInput, node_by_id: dict[str, HierarchyNodeInput]) -> list[HierarchyNodeInput]:
    """Return every ancestor root-first; call only after graph validation."""
    chain = []
    current = node_by_id[work.hierarchy_id]
    while True:
        chain.append(current)
        if current.parent_id is None:
            break
        current = node_by_id[current.parent_id]
    return list(reversed(chain))

