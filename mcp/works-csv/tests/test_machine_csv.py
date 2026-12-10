"""Machine export must preserve identity even when spreadsheet formula guards would change it."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

from works_csv_adapter.models import CsvRow
from works_csv_adapter import service


def test_formula_like_ids_and_dependencies_survive_two_round_trips():
    rows = [
        CsvRow(activity_id="=A", activity_name="=work", volume=1, measurement="@unit"),
        CsvRow(activity_id="'=A", activity_name="second", volume=1, measurement="m", edges=[("=A", "FS", 0)]),
    ]
    for _ in range(2):
        written = service.works_csv_write_normalized(rows)
        assert written.warnings == []
        rows = service.works_csv_normalize_inline(written.content).rows
        assert [r.activity_id for r in rows] == ["=A", "'=A"]
        assert rows[1].edges == [("=A", "FS", 0)]
        assert (rows[0].activity_name, rows[0].measurement) == ("=work", "@unit")


def test_utf8_budget_stops_before_serializing_all_rows(monkeypatch):
    monkeypatch.setattr(service, "MAX_CONTENT_CHARS", 300)
    visited = []
    original = service._row_cells

    def cells(row, position):
        visited.append(position)
        return original(row, position)

    monkeypatch.setattr(service, "_row_cells", cells)
    rows = [CsvRow(activity_id=str(i), activity_name="я" * 40, volume=1, measurement="m") for i in range(20)]
    with pytest.raises(ValueError, match="E_LIMIT_CONTENT"):
        service.works_csv_write_normalized(rows)
    assert len(visited) < 5
