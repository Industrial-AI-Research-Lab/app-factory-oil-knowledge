"""Parser failures stay safe: no cell values in a message, no chained cause, and an unexpected failure is E_INTERNAL."""

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))
import works_csv_adapter.parser as pm  # noqa: E402
from works_csv_adapter.config import (  # noqa: E402
    E_EDGE_INVALID,
    E_GRANULAR_UNIT_INVALID,
    E_INTERNAL,
    E_REQUIRED_MISSING,
    E_STRUCTURE_INVALID,
    E_VOLUME_INVALID,
)
from works_csv_adapter.models import CsvRow  # noqa: E402
from parser_support import (  # noqa: E402
    HEADER,
    HEADER_FULL,
    quoted_json,
    row,
    runtime_error,
    table,
    validation_error_for,
    value_error,
)


def _raises(error):
    """A replacement for the CsvRow constructor that fails with `error`."""

    def fail(**_):
        raise error

    return fail


def test_messages_carry_a_code_and_never_a_cell_value_or_a_chained_cause():
    many_items = quoted_json([[f"C{i}", "N", 1, 1] for i in range(65)])
    cases = [
        "",
        HEADER + ";nope\nA1;N1;1;m;x",
        HEADER + ";volume\nA1;N1;1;m;2",
        "activity_id;activity_name;volume\nA1;N1;1",
        table(["A1;N1;1;m;EXTRA"]),
        table([row(activity_id="SECRET-ID"), row(activity_id="SECRET-ID")]),
        table([row(volume="SECRET-VOL")]),
        table([row(volume="1e999")]),
        HEADER_FULL + "\nA1;N1;1;m;broken;;",
        HEADER_FULL + f"\nA1;N1;1;m;{many_items};;",
        HEADER_FULL + '\nA1;N1;1;m;;;"SECRET-GRAN"',
    ]
    for content in cases:
        code, message, error = value_error(content, ";")
        assert code.startswith("E_") and error.__cause__ is None
        for secret in ("SECRET-ID", "SECRET-VOL", "SECRET-GRAN"):
            assert secret not in message
    assert "row" not in value_error(HEADER + ";nope\nA1;N1;1;m;x", ";")[1]
    assert "row 1" in value_error(table([row(volume="bad")]), ";")[1]


def test_a_failure_of_the_csv_reader_is_internal_and_leaves_no_cause(monkeypatch):
    monkeypatch.setattr(pm.csv, "reader", lambda *a, **k: (_ for _ in ()).throw(OSError("disk gone")))
    message, error = runtime_error(table([row()]), ";")
    assert message == E_INTERNAL and error.__cause__ is None


def test_an_unexpected_failure_while_building_a_row_is_internal(monkeypatch):
    monkeypatch.setattr(pm, "CsvRow", _raises(OSError("unexpected")))
    assert runtime_error(table([row()]), ";")[0] == E_INTERNAL

    class Weird(ValueError):
        pass

    monkeypatch.setattr(pm, "CsvRow", _raises(Weird("weird")))
    assert runtime_error(table([row()]), ";")[0] == E_INTERNAL


@pytest.mark.parametrize(
    "field,expected",
    [
        ("granular_unit", E_GRANULAR_UNIT_INVALID),
        ("edges", E_EDGE_INVALID),
        ("structure", E_STRUCTURE_INVALID),
        ("volume", E_VOLUME_INVALID),
        ("activity_id", E_REQUIRED_MISSING),
        ("activity_name", E_REQUIRED_MISSING),
        ("measurement", E_REQUIRED_MISSING),
    ],
)
def test_a_model_validation_error_is_reported_by_the_field_it_names(monkeypatch, field, expected):
    monkeypatch.setattr(pm, "CsvRow", _raises(validation_error_for(field)))
    code, message, error = value_error(table([row()]), ";")
    assert code == expected and "row 1" in message and error.__cause__ is None


def test_a_validation_error_about_an_unknown_field_is_internal(monkeypatch):
    unknown = ValidationError.from_exception_data("X", [{"loc": ("mystery",), "type": "missing", "input": "x"}])
    monkeypatch.setattr(pm, "CsvRow", _raises(unknown))
    message, error = runtime_error(table([row()]), ";")
    assert message == E_INTERNAL and error.__cause__ is None


def test_a_validation_error_that_cannot_be_read_is_internal(monkeypatch):
    with pytest.raises(ValidationError) as real:
        CsvRow(activity_id=" ", activity_name="N", volume=1.0, measurement="m")
    with monkeypatch.context() as patch:
        patch.setattr(ValidationError, "errors", lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("broken")))
        patch.setattr(pm, "CsvRow", _raises(real.value))
        assert runtime_error(table([row()]), ";")[0] == E_INTERNAL
