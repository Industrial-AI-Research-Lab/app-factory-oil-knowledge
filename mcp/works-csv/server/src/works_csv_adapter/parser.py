
import ast
import csv
import io
import json
import re

from .config import (
    E_DELIMITER_INVALID,
    E_EDGE_INVALID,
    E_EMPTY_CONTENT,
    E_GRANULAR_UNIT_INVALID,
    E_LIMIT_CONTENT,
    E_LIMIT_NESTED,
    E_NESTED_INVALID,
    E_STRUCTURE_INVALID,
    MAX_CONTENT_CHARS,
    MAX_EDGES_PER_ROW,
    MAX_NESTED_DEPTH,
    MAX_STRUCTURE_ITEMS,
    NUMERIC_PATTERN_SOURCE,
)
from .csv_text import detect_csv_delimiter
from .models import CsvRow, Dialect, GranularUnit, NormalizeDelimiter

__all__ = ("parse_csv_content",)

_NUMERIC_RE = re.compile(NUMERIC_PATTERN_SOURCE)
_EDGE_TYPES = frozenset({"FS", "SS", "FF"})


def _fail(code: str, hint: str, row: int | None = None) -> ValueError:
    """Build a safe error without echoing raw cell values."""
    if row is None:
        return ValueError(f"{code}: {hint}")
    return ValueError(f"{code}: row {row}: {hint}")


def _check_depth(value: object, depth: int, row: int) -> None:
    if isinstance(value, (dict, list, tuple)):
        if depth > MAX_NESTED_DEPTH:
            raise _fail(E_LIMIT_NESTED, "nested value too deep", row)
        for item in value.values() if isinstance(value, dict) else value:
            _check_depth(item, depth + 1, row)
    elif isinstance(value, (str, int, float, bool)) or value is None:
        return
    else:
        raise _fail(E_NESTED_INVALID, "unsupported nested value", row)


def _load_nested(text: str, row: int) -> object:
    """Parse a structure/edges/granular cell as JSON, else Python literal."""
    try:
        value = json.loads(text)
    except Exception:
        try:
            value = ast.literal_eval(text)
        except Exception:
            raise _fail(E_NESTED_INVALID, "invalid nested value", row) from None
    _check_depth(value, 1, row)
    return value


def _parse_structure(text: str, row: int) -> list:
    if text.strip() == "":
        return []
    value = _load_nested(text, row)
    if not isinstance(value, (list, tuple)):
        raise _fail(E_STRUCTURE_INVALID, "invalid structure value", row)
    if len(value) > MAX_STRUCTURE_ITEMS:
        raise _fail(E_LIMIT_NESTED, "too many structure items", row)
    items = []
    for entry in value:
        if not isinstance(entry, (list, tuple)) or len(entry) != 4:
            raise _fail(E_STRUCTURE_INVALID, "invalid structure value", row)
        code, name, level, priority = entry
        if not isinstance(code, str) or not code.strip():
            raise _fail(E_STRUCTURE_INVALID, "invalid structure value", row)
        if not isinstance(name, str) or not name.strip():
            raise _fail(E_STRUCTURE_INVALID, "invalid structure value", row)
        if type(level) is not int or type(priority) is not int:
            raise _fail(E_STRUCTURE_INVALID, "invalid structure value", row)
        items.append((code, name, level, priority))
    return items


def _parse_edges(text: str, row: int) -> list:
    if text.strip() == "":
        return []
    value = _load_nested(text, row)
    if not isinstance(value, (list, tuple)):
        raise _fail(E_EDGE_INVALID, "invalid edge value", row)
    if len(value) > MAX_EDGES_PER_ROW:
        raise _fail(E_LIMIT_NESTED, "too many edges", row)
    edges = []
    for entry in value:
        if not isinstance(entry, (list, tuple)) or len(entry) != 3:
            raise _fail(E_EDGE_INVALID, "invalid edge value", row)
        predecessor, conn_type, lag = entry
        if not isinstance(predecessor, str) or not predecessor.strip():
            raise _fail(E_EDGE_INVALID, "invalid edge value", row)
        if conn_type == "SF":
            raise _fail(E_EDGE_INVALID, "SF dependency is not supported by planning", row)
        if conn_type not in _EDGE_TYPES:
            raise _fail(E_EDGE_INVALID, "invalid edge value", row)
        if type(lag) is not int:
            raise _fail(E_EDGE_INVALID, "invalid edge value", row)
        edges.append((predecessor, conn_type, lag))
    return edges


def _parse_granular_unit(text: str, row: int) -> GranularUnit | None:
    """
    Parse a granular_unit cell into a GranularUnit or None when blank.

    Accepts a dict (human-written) ({code: , name: , measurement: ,category: })
    or a 4-list [code, name, measurement,category] (backend positional export);
    both yield the same model.
    """
    if text.strip() == "":
        return None
    value = _load_nested(text, row)
    try:
        if isinstance(value, dict):
            if set(value) - {"code", "name", "measurement", "category"}:
                raise _fail(E_GRANULAR_UNIT_INVALID, "invalid granular unit", row)
            code, name = value.get("code"), value.get("name")
            measurement, category = value.get("measurement"), value.get("category", "")
            if category is None:
                category = ""
        elif isinstance(value, (list, tuple)) and len(value) == 4:
            code, name, measurement, category = value
            if category is None:
                category = ""
        else:
            raise _fail(E_GRANULAR_UNIT_INVALID, "invalid granular unit", row)
        if not isinstance(code, str) or not code.strip():
            raise _fail(E_GRANULAR_UNIT_INVALID, "invalid granular unit", row)
        if not isinstance(name, str) or not name.strip():
            raise _fail(E_GRANULAR_UNIT_INVALID, "invalid granular unit", row)
        if not isinstance(measurement, str) or not measurement.strip():
            raise _fail(E_GRANULAR_UNIT_INVALID, "invalid granular unit", row)
        if not isinstance(category, str):
            raise _fail(E_GRANULAR_UNIT_INVALID, "invalid granular unit", row)
        return GranularUnit(code=code, name=name, measurement=measurement, category=category)
    except ValueError:
        raise
    except Exception:
        raise _fail(E_GRANULAR_UNIT_INVALID, "invalid granular unit", row) from None


def parse_csv_content(content: str, delimiter: NormalizeDelimiter = "auto") -> tuple[list[CsvRow], Dialect]:
    """Parse CSV text strictly; return (rows, dialect) with safe E_* errors."""
    if delimiter not in ("auto", ";", ","):
        raise _fail(E_DELIMITER_INVALID, "unsupported delimiter")
    if not isinstance(content, str):
        raise _fail(E_EMPTY_CONTENT, "empty content")
    if len(content) > MAX_CONTENT_CHARS:
        raise _fail(E_LIMIT_CONTENT, "content too large")
    # Excel export BOM: if it is not stripped, the first column name will not match the header.
    if content.startswith("\ufeff"):
        content = content[1:]
    if content.strip() == "":
        raise _fail(E_EMPTY_CONTENT, "empty content")
    dialect: Dialect = detect_csv_delimiter(content) if delimiter == "auto" else delimiter
    from .row_reader import iter_csv_rows

    return list(iter_csv_rows(io.StringIO(content), dialect, row_factory=CsvRow, reader_factory=csv.reader)), dialect
