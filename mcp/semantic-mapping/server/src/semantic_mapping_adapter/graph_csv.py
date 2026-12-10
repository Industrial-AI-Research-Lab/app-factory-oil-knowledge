
import csv
import io
import json

from .graph_models import (
    E_GRAPH_LIMIT_EXCEEDED,
    E_GRAPH_MAPPING_FAILED,
    PLANNING_CELL_LIMIT,
    GraphMappingRequest,
    HierarchyNodeInput,
)
from .graph_validation import ancestor_chain
from .reference_catalog import ReferenceWork


class PlanningCellLimitExceeded(ValueError):
    """Planning rejects a cell or the whole output as too large; retrying cannot help."""

    def __init__(self) -> None:
        super().__init__(f"{E_GRAPH_LIMIT_EXCEEDED}: Planning cell limit exceeded")


PLANNING_HEADER = ("activity_id", "activity_name", "volume", "measurement", "structure", "edges", "granular_unit")
PLANNING_OUTPUT_LIMIT = 10_000_000  # Planning's download ceiling, in characters and UTF-8 bytes.


class _CsvBuffer(io.StringIO):
    def __init__(self):
        super().__init__()
        self.byte_count = 0

    def write(self, text):
        size = len(text.encode("utf-8"))
        if self.tell() + len(text) > PLANNING_OUTPUT_LIMIT or self.byte_count + size > PLANNING_OUTPUT_LIMIT:
            raise PlanningCellLimitExceeded()
        written = super().write(text)
        self.byte_count += size
        return written


def build_planning_csv(
    request: GraphMappingRequest,
    standards: dict[str, ReferenceWork],
    node_by_id: dict[str, HierarchyNodeInput],
) -> str:
    """Render UTF-8-ready CSV accepted by the existing Planning input_loader.

    Source IDs, hierarchy names and dependency triples are retained; Planning finds the norm by `code` in
    granular_unit.
    """
    output = _CsvBuffer()
    writer = csv.writer(output, delimiter=";", lineterminator="\n")
    writer.writerow(PLANNING_HEADER)
    for work in request.works:
        standard = standards.get(work.id)
        if standard is None:
            raise RuntimeError(E_GRAPH_MAPPING_FAILED)
        structure = [
            [node.id, node.name, node.level, node.priority if node.priority is not None else 1]
            for node in ancestor_chain(work, node_by_id)
        ]
        granular = {
            "code": standard.code,
            "name": standard.name,
            "measurement": standard.measurement,
            "category": standard.category,
        }
        row = [
            work.id,
            work.name,
            repr(float(work.volume)),
            work.measurement,
            json.dumps(structure, ensure_ascii=False),
            json.dumps(work.edges, ensure_ascii=False),
            json.dumps(granular, ensure_ascii=False),
        ]
        if any(len(cell) > PLANNING_CELL_LIMIT for cell in row):
            raise PlanningCellLimitExceeded()
        writer.writerow(row)
    return output.getvalue()
