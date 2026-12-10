
import json
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))
from works_csv_adapter.parser import parse_csv_content as parse  # noqa: E402,F401  (re-exported for the tests)

HEADER = "activity_id;activity_name;volume;measurement"
HEADER_COMMA = "activity_id,activity_name,volume,measurement"
HEADER_FULL = HEADER + ";structure;edges;granular_unit"


def row(activity_id="A1", name="N1", volume="1.5", measurement="pcs", structure="", edges="", granular="", full=False):
    required = f"{activity_id};{name};{volume};{measurement}"
    return f"{required};{structure};{edges};{granular}" if full else required


def table(rows, header=HEADER):
    return "\n".join([header, *rows])


def code_of(error: BaseException) -> str:
    return str(error).split(":", 1)[0].strip()


def quoted(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def quoted_json(value) -> str:
    return quoted(json.dumps(value))


def value_error(content, delimiter=";"):
    try:
        parse(content, delimiter)
    except ValueError as error:
        return code_of(error), str(error), error
    raise AssertionError(f"no ValueError: {content!r}")


def runtime_error(content, delimiter=";"):
    try:
        parse(content, delimiter)
    except RuntimeError as error:
        return str(error), error
    raise AssertionError(f"no RuntimeError: {content!r}")


def validation_error_for(field):
    """A real pydantic ValidationError whose first error sits at `field` (an unknown field for "mystery")."""

    class Probe(BaseModel):
        model_config = ConfigDict(extra="forbid")
        granular_unit: str | None = None
        edges: str | None = None
        structure: str | None = None
        volume: str | None = None
        activity_id: str | None = None
        activity_name: str | None = None
        measurement: str | None = None
        mystery: str | None = None

    try:
        Probe.model_validate({"unknown_field": "x"} if field == "mystery" else {field: 123, "mystery": "ok"})
    except ValidationError as error:
        return error
    raise AssertionError("no ValidationError")
