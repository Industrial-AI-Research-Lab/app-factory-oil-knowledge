
import csv
import math

from pydantic import ValidationError

from .config import (
    CANONICAL_COLUMNS, REQUIRED_COLUMNS, MAX_CELL_CHARS, MAX_COLS, MAX_ROWS,
    E_EMPTY_CONTENT, E_LIMIT_CELL, E_LIMIT_COLS, E_HEADER_DUPLICATE,
    E_HEADER_UNKNOWN, E_REQUIRED_MISSING, E_LIMIT_ROWS, E_ROW_WIDTH,
    E_DUPLICATE_ID, E_VOLUME_INVALID, E_VOLUME_NON_FINITE, E_INTERNAL,
    E_GRANULAR_UNIT_INVALID, E_EDGE_INVALID, E_STRUCTURE_INVALID,
)
from .models import CsvRow


def iter_csv_rows(stream, dialect, *, row_factory=CsvRow, reader_factory=csv.reader):
    # Imported lazily: parser owns nested-cell rules and calls this reader.
    from .parser import _fail, _NUMERIC_RE, _parse_structure, _parse_edges, _parse_granular_unit

    try:
        reader = reader_factory(stream, delimiter=dialect, strict=True)
        raw_header = next(reader, None)
        if raw_header is None:
            raise _fail(E_EMPTY_CONTENT, "empty content")
        if any(len(cell) > MAX_CELL_CHARS for cell in raw_header):
            raise _fail(E_LIMIT_CELL, "cell too large")
        header = [cell.strip() for cell in raw_header]
        if len(header) > MAX_COLS:
            raise _fail(E_LIMIT_COLS, "too many columns")
        if len(set(header)) != len(header):
            raise _fail(E_HEADER_DUPLICATE, "duplicate header")
        if any(name not in CANONICAL_COLUMNS for name in header):
            raise _fail(E_HEADER_UNKNOWN, "unknown header")
        if not REQUIRED_COLUMNS.issubset(header):
            raise _fail(E_REQUIRED_MISSING, "missing required header")
        index = {name: pos for pos, name in enumerate(header)}
        seen = set()
        for pos, record in enumerate(reader, 1):
            if pos > MAX_ROWS:
                raise _fail(E_LIMIT_ROWS, "too many rows")
            if len(record) != len(header):
                raise _fail(E_ROW_WIDTH, "row width mismatch", pos)
            if any(len(cell) > MAX_CELL_CHARS for cell in record):
                raise _fail(E_LIMIT_CELL, "cell too large", pos)
            activity_id = record[index["activity_id"]]
            activity_name = record[index["activity_name"]]
            measurement = record[index["measurement"]]
            if not activity_id.strip() or not activity_name.strip() or not measurement.strip():
                raise _fail(E_REQUIRED_MISSING, "missing required value", pos)
            key = activity_id.strip()
            if key in seen:
                raise _fail(E_DUPLICATE_ID, "duplicate activity id", pos)
            seen.add(key)
            volume_text = record[index["volume"]].strip()
            if not volume_text or _NUMERIC_RE.fullmatch(volume_text) is None:
                raise _fail(E_VOLUME_INVALID, "invalid volume", pos)
            try:
                volume = float(volume_text)
            except (ValueError, OverflowError):
                raise _fail(E_VOLUME_INVALID, "invalid volume", pos) from None
            if not math.isfinite(volume):
                raise _fail(E_VOLUME_NON_FINITE, "non-finite volume", pos)
            structure = _parse_structure(record[index["structure"]], pos) if "structure" in index else []
            edges = _parse_edges(record[index["edges"]], pos) if "edges" in index else []
            granular = _parse_granular_unit(record[index["granular_unit"]], pos) if "granular_unit" in index else None
            try:
                yield row_factory(
                    activity_id=activity_id, activity_name=activity_name,
                    volume=volume, measurement=measurement,
                    structure=structure, edges=edges, granular_unit=granular,
                )
            except ValidationError as exc:
                errors = exc.errors()
                loc = errors[0].get("loc", ()) if errors else ()
                field = loc[0] if loc else None
                codes = {"granular_unit": E_GRANULAR_UNIT_INVALID, "edges": E_EDGE_INVALID,
                         "structure": E_STRUCTURE_INVALID, "volume": E_VOLUME_INVALID,
                         "activity_id": E_REQUIRED_MISSING, "activity_name": E_REQUIRED_MISSING,
                         "measurement": E_REQUIRED_MISSING}
                if field not in codes:
                    raise RuntimeError(E_INTERNAL) from None
                raise _fail(codes[field], "invalid row value", pos) from None
            except Exception:
                raise RuntimeError(E_INTERNAL) from None
    except csv.Error:
        raise _fail(E_ROW_WIDTH, "malformed csv record") from None
    except ValueError:
        raise
    except Exception:
        raise RuntimeError(E_INTERNAL) from None
