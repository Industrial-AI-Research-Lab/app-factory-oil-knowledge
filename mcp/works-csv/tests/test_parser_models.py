
import math
import sys
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))
from works_csv_adapter import models as mm  # noqa: E402
from works_csv_adapter.models import CsvRow, GranularUnit  # noqa: E402

REQUIRED = {"activity_id": "A", "activity_name": "N", "volume": 1.0, "measurement": "m"}


def test_type_aliases():
    assert mm.StructureItem == tuple[str, str, int, int]
    edge = get_args(mm.Edge)
    assert edge[0] is str and sorted(get_args(edge[1])) == ["FF", "FS", "SS"] and edge[2] is int
    assert sorted(get_args(mm.Dialect)) == [",", ";"]
    assert sorted(get_args(mm.NormalizeDelimiter)) == [",", ";", "auto"]


def test_models_are_frozen_and_reject_unknown_fields():
    csv_row = CsvRow(activity_id="A1", activity_name="N", volume=1.0, measurement="m")
    unit = GranularUnit(code="c", name="n", measurement="m")
    warning = mm.CsvWarning(code="W", message="m")
    for model, field in ((csv_row, "activity_id"), (unit, "code"), (warning, "code")):
        with pytest.raises(ValidationError):
            setattr(model, field, "X")
    with pytest.raises(ValidationError):
        CsvRow(**REQUIRED, bogus=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        GranularUnit(code="c", name="n", measurement="m", bogus=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        mm.NormalizeResult(rows=[], dialect=";", oops=1)  # type: ignore[call-arg]


def test_granular_unit_category_defaults_to_empty_and_the_other_fields_may_not_be_blank():
    assert GranularUnit(code="c", name="n", measurement="m").category == ""
    assert GranularUnit(code="c", name="n", measurement="m", category=None).category == ""  # type: ignore[arg-type]
    assert GranularUnit(code="c", name="n", measurement="m", category="x").category == "x"
    for blank in (
        {"code": "", "name": "n", "measurement": "m"},
        {"code": "  ", "name": "n", "measurement": "m"},
        {"code": "c", "name": "", "measurement": "m"},
        {"code": "c", "name": "n", "measurement": "  "},
    ):
        with pytest.raises(ValidationError):
            GranularUnit(**blank)  # type: ignore[arg-type]


def test_defaults_of_one_row_are_not_shared_with_another():
    first = CsvRow(activity_id="A1", activity_name="N", volume=1.0, measurement="m")
    second = CsvRow(activity_id="A2", activity_name="N", volume=2.0, measurement="m")
    assert first.structure == [] and first.edges == [] and first.granular_unit is None and second.structure == []
    # Frozen blocks attribute reassignment; this append checks mutable-default isolation, not deep immutability.
    first.structure.append(("c", "n", 1, 2))
    assert second.structure == []


def test_a_blank_required_text_or_a_non_finite_volume_is_refused():
    for field in ("activity_id", "activity_name", "measurement"):
        with pytest.raises(ValidationError):
            CsvRow(**{**REQUIRED, field: "   "})  # type: ignore[arg-type]
    for volume in (math.inf, -math.inf, math.nan):
        with pytest.raises(ValidationError):
            CsvRow(**{**REQUIRED, "volume": volume})


def test_results_have_the_documented_fields_and_no_warnings_by_default():
    assert mm.NormalizeResult(rows=[], dialect=";").warnings == []
    assert mm.WriteResult(content="h\n", row_count=0, dialect=";").warnings == []
    warning = mm.CsvWarning(code="W", message="h")
    assert warning.row is None and warning.column is None
    assert set(mm.NormalizeResult.model_fields) == {"rows", "dialect", "warnings"}
    assert set(mm.WriteResult.model_fields) == {"content", "row_count", "dialect", "warnings"}
