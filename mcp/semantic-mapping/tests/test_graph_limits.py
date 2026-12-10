"""Input limits of `map_project_graph`: each bound is accepted at `n` and refused at `n + 1`.

The numbers come from the constants of the code, so a changed limit moves the test with it. What the test pins is the
off-by-one at the edge and the code that comes back (`E_GRAPH_LIMIT_EXCEEDED`), which the agent bundle names.
"""

import json

import pytest

from semantic_mapping_adapter.graph_csv import build_planning_csv
from semantic_mapping_adapter.graph_models import (
    GRAPH_MAX_EDGES_PER_WORK,
    GRAPH_MAX_NODES,
    GRAPH_MAX_TEXT_CHARS,
    GRAPH_MAX_WORKS,
)
from semantic_mapping_adapter.graph_validation import parse_project_graph, validate_project_graph
from semantic_mapping_adapter.reference_catalog import ReferenceWork

PER_TEXT_LIMIT = 4096  # a literal in graph_validation.py: no single id, name, measurement or reference may be longer


def _validate(graph: dict):
    return validate_project_graph(parse_project_graph(graph))


def _refused(graph: dict, hint: str) -> None:
    with pytest.raises(ValueError, match="E_GRAPH_LIMIT_EXCEEDED") as raised:
        _validate(graph)
    assert hint in str(raised.value)


def _work(index: int, name: str = "w", edges: list | None = None) -> dict:
    return {"id": f"w{index}", "name": name, "volume": 1, "measurement": "m", "hierarchy_id": "O", "edges": edges or []}


def _graph(works: list[dict], hierarchy: list[dict] | None = None) -> dict:
    return {
        "schema_version": "project-graph/v1",
        "hierarchy": hierarchy or [{"id": "O", "name": "N", "level": 1}],
        "works": works,
    }


def test_works_bound():
    _validate(_graph([_work(i) for i in range(GRAPH_MAX_WORKS)]))
    _refused(_graph([_work(i) for i in range(GRAPH_MAX_WORKS + 1)]), "too many works or nodes")


def test_hierarchy_nodes_bound():
    def nodes(count: int) -> list[dict]:  # one root and (count - 1) children: the levels stay legal
        return [{"id": "O", "name": "N", "level": 1}] + [
            {"id": f"s{i}", "name": "N", "level": 2, "parent_id": "O"} for i in range(count - 1)
        ]

    _validate(_graph([_work(0)], nodes(GRAPH_MAX_NODES)))
    _refused(_graph([_work(0)], nodes(GRAPH_MAX_NODES + 1)), "too many works or nodes")


def test_edges_per_work_bound():
    def with_edges(count: int) -> dict:  # work w{count} depends on w0 .. w{count-1}
        predecessors = [_work(i) for i in range(count)]
        return _graph(predecessors + [_work(count, edges=[[f"w{i}", "FS", 0] for i in range(count)])])

    _validate(with_edges(GRAPH_MAX_EDGES_PER_WORK))
    _refused(with_edges(GRAPH_MAX_EDGES_PER_WORK + 1), "too many edges")


def test_one_text_bound():
    _validate(_graph([_work(0, name="x" * PER_TEXT_LIMIT)]))
    _refused(_graph([_work(0, name="x" * (PER_TEXT_LIMIT + 1))]), "text budget exceeded")


def _graph_with_text_total(total: int) -> dict:
    """A graph whose counted texts (ids, names, measurements, references, edge predecessors) add up to exactly
    `total`."""
    count = 8  # 8 works of at most PER_TEXT_LIMIT characters each cover the budget
    fixed = len("O") + len("N") + count * (len("w0") + len("m") + len("O"))
    names = [PER_TEXT_LIMIT] * (count - 1)
    last = total - fixed - sum(names)
    assert 1 <= last <= PER_TEXT_LIMIT, "the helper's own arithmetic no longer fits the limits"
    return _graph([_work(i, name="x" * size) for i, size in enumerate(names + [last])])


def test_total_text_budget_bound():
    _validate(_graph_with_text_total(GRAPH_MAX_TEXT_CHARS))
    _refused(_graph_with_text_total(GRAPH_MAX_TEXT_CHARS + 1), "text budget exceeded")


CSV_CELL_LIMIT = 16000  # a literal in graph_csv.py: the longest cell Planning's loader is meant to receive


def _csv_for_edges_cell_of(length: int) -> str:
    """Render one work whose `edges` cell is exactly `length` characters long."""

    def edges(pad: int) -> list:
        return [["p" * pad, "FS", 0]]

    pad = length - len(json.dumps(edges(1), ensure_ascii=False)) + 1
    assert len(json.dumps(edges(pad), ensure_ascii=False)) == length
    work = {"id": "w0", "name": "w", "volume": 1, "measurement": "m", "hierarchy_id": "O", "edges": edges(pad)}
    request = parse_project_graph(_graph([work]))
    node = request.hierarchy[0]
    standard = ReferenceWork(work_id="C", name="N", unit="m", category="K")
    return build_planning_csv(request, {"w0": standard}, {"O": node})


def test_csv_cell_bound():
    assert _csv_for_edges_cell_of(CSV_CELL_LIMIT)
    with pytest.raises(ValueError, match="E_GRAPH_LIMIT_EXCEEDED") as raised:
        _csv_for_edges_cell_of(CSV_CELL_LIMIT + 1)
    assert "cell limit" in str(raised.value)
