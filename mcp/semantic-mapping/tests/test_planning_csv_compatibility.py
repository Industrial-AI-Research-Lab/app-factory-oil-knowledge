"""Exercise the actual Planning CSV parser, not SAMPO, under an isolated namespace.

Avoid planning_adapter.__init__ (SAMPO requires Python 3.10). The unchanged
parser/model modules use only stdlib/Pydantic; no source text is rewritten.
"""

import importlib
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


@pytest.fixture
def planning_parser(monkeypatch):
    namespace = "semantic_planning_csv_contract"
    source = Path(__file__).resolve().parents[2] / "planning" / "server" / "src" / "planning_adapter"
    package = ModuleType(namespace)
    package.__path__ = [str(source)]
    monkeypatch.setitem(sys.modules, namespace, package)
    try:
        yield importlib.import_module(f"{namespace}.input_loader")
    finally:
        for key in list(sys.modules):
            if key.startswith(f"{namespace}."):
                sys.modules.pop(key, None)


def test_mapping_csv_round_trips_through_current_planning_parser(
    monkeypatch,
    planning_parser,
    mapped_graph,
):
    # Substitute only the download boundary; use real cell parsing/models/limits.
    monkeypatch.setattr(
        planning_parser, "download_planning_csv", lambda *a, **k: SimpleNamespace(content=mapped_graph.planning_csv)
    )
    rows = planning_parser.load_planning_rows("s3://mapping-test/graph/planning.csv")
    assert [row.activity_id for row in rows] == ["W1", "W2"]
    assert [row.volume for row in rows] == [2.75, 5.0]
    assert rows[1].edges == [("W1", "SS", -2)]
    assert rows[0].structure[-1] == ("B1", "Конструкции", 3, 7)
    assert rows[0].enriched.name == mapped_graph.mapped_works[0].standard_name
    assert rows[0].enriched.category == "Бетонные работы"
