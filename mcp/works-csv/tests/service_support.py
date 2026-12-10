
import csv
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

import works_csv_adapter.service as svc  # noqa: E402
from works_csv_adapter.config import E_INTERNAL  # noqa: E402
from works_csv_adapter.models import CsvRow  # noqa: E402

HDR = ["activity_id", "activity_name", "volume", "measurement", "structure", "edges", "granular_unit"]


def _row(**o):
    b = {"activity_id": "A1", "activity_name": "Excavation", "volume": 2.5, "measurement": "m3"}
    b.update(o)
    return CsvRow(**b)


def _cells(c, delimiter=";"):
    return list(csv.reader(io.StringIO(c), delimiter=delimiter))


def _vol_row(v):
    return CsvRow.model_construct(
        activity_id="A1", activity_name="n", volume=v, measurement="m3", structure=[], edges=[], granular_unit=None
    )


def _is_internal(exc, secret=""):
    assert str(exc.value) == E_INTERNAL
    assert exc.value.__cause__ is None
    if secret:
        assert secret not in str(exc.value)


def patch_service_module(monkeypatch, module_name, **replacements):
    """Replace functions in the service module's own view of `csv`/`json` only.

    `svc.json` is process-wide, so patching `dumps` on it would also break plugins that serialise during teardown.
    """
    module = {"csv": csv, "json": json}[module_name]
    monkeypatch.setattr(svc, module_name, SimpleNamespace(**{**vars(module), **replacements}))
