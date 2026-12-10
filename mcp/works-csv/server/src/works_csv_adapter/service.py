"""The three works-csv operations: normalize text, write canonical CSV, download -> normalize -> upload.

Orchestration only: fetching, parsing, URL checks and upload live in :mod:`.download`, :mod:`.parser` and
:mod:`.storage`. Here: canonical serialization with formula protection, and mapping of unexpected
failures to `E_INTERNAL`.
"""

import csv
import json
import logging
import math
import re
import time
from collections.abc import Mapping

from .config import (
    ALLOWED_DELIMITERS,
    CANONICAL_COLUMNS,
    E_DELIMITER_INVALID,
    E_INTERNAL,
    E_UPLOAD_FAILED,
    E_LIMIT_CELL,
    E_LIMIT_NESTED,
    E_LIMIT_ROWS,
    E_VOLUME_NON_FINITE,
    FORMULA_TRIGGERS,
    NUMERIC_PATTERN_SOURCE,
    W_FORMULA_QUOTED,
    MAX_CELL_CHARS,
    MAX_CONTENT_CHARS,
    MAX_EDGES_PER_ROW,
    MAX_ROWS,
    MAX_STRUCTURE_ITEMS,
    FETCH_TIMEOUT_SECONDS,
    E_DOWNLOAD_FAILED,
)
from .download import HttpClient, S3ReadClient, download_csv
from .errors import CsvDomainError, ServiceError
from .models import (
    CsvRow,
    CsvWarning,
    Dialect,
    DownloadRequest,
    NormalizeDelimiter,
    NormalizeResult,
    UploadResult,
    WriteResult,
)
from .parser import parse_csv_content
from .csv_buffer import CsvBuffer
from .storage import S3WriteClient, upload_normalized_csv
from .pipeline_execution import run_pipeline
from .file_normalization import normalize_upload

logger = logging.getLogger(__name__)

__all__ = (
    "works_csv_normalize_inline",
    "works_csv_write_normalized",
    "works_csv_download_normalize_upload",
)

_NUMERIC_RE = re.compile(NUMERIC_PATTERN_SOURCE)


def _fail(code: str, hint: str, row: int | None = None) -> ServiceError:
    """Build `"<code>: [row N: ]<hint>"`; the hint must never contain cell values."""
    if row is None:
        return ServiceError(f"{code}: {hint}")
    return ServiceError(f"{code}: row {row}: {hint}")


def _guard_cell(cell: str, row: int, column: str, warnings: list[CsvWarning]) -> str:
    """Prefix a cell that a spreadsheet would run as a formula with `'` and record `W_FORMULA_QUOTED`."""
    # Strip all leading whitespace (spaces, tabs, newlines, BOM): spreadsheet
    # apps skip them before evaluating a cell, so "\n=cmd" must be guarded.
    stripped = cell.lstrip(" \t\r\n\v\f\u00a0\ufeff")
    if not stripped or stripped[0] not in FORMULA_TRIGGERS:
        return cell
    # Whole-cell numeric exemption: match against the original cell, so
    # leading whitespace means it is not a whole-cell numeric match.
    if _NUMERIC_RE.fullmatch(cell) is not None:
        return cell
    warnings.append(
        CsvWarning(
            code=W_FORMULA_QUOTED,
            row=row,
            column=column,
            message="formula guard applied",
        )
    )
    return "'" + cell


def _compact_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _row_cells(row: CsvRow, pos: int) -> dict[str, str]:
    if len(row.structure) > MAX_STRUCTURE_ITEMS or len(row.edges) > MAX_EDGES_PER_ROW:
        raise _fail(E_LIMIT_NESTED, "too many nested items", pos)
    volume = row.volume
    if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not math.isfinite(volume):
        raise _fail(E_VOLUME_NON_FINITE, "non-finite volume", pos)
    unit = row.granular_unit
    cells = {
        "activity_id": row.activity_id,
        "activity_name": row.activity_name,
        "volume": repr(volume),
        "measurement": row.measurement,
        "structure": _compact_json([list(item) for item in row.structure]),
        "edges": _compact_json([list(edge) for edge in row.edges]),
        "granular_unit": (
            ""
            if unit is None
            else _compact_json(
                {"code": unit.code, "name": unit.name, "measurement": unit.measurement, "category": unit.category}
            )
        ),
    }
    if any(len(cell) > MAX_CELL_CHARS for cell in cells.values()):
        raise _fail(E_LIMIT_CELL, "cell too large", pos)
    return cells


def works_csv_normalize_inline(content: str, delimiter: NormalizeDelimiter = "auto") -> NormalizeResult:
    """Parse CSV text into validated rows and the detected delimiter.

    Raises `ValueError` (`E_*`) from the strict parser, `RuntimeError(E_INTERNAL)` for anything unexpected.
    """
    logger.info("[WORKS_CSV][ADAPTER] op=works_csv_normalize_inline -- start")
    try:
        rows, dialect = parse_csv_content(content, delimiter)
        logger.info("[WORKS_CSV][ADAPTER] op=works_csv_normalize_inline -- finished rows=%d", len(rows))
        return NormalizeResult(rows=rows, dialect=dialect, warnings=[])
    except ServiceError:
        raise
    except ValueError as exc:
        # Trusted parser domain errors are the exact built-in ValueError;
        # subclasses (e.g. Pydantic ValidationError) map to E_INTERNAL.
        if type(exc) is ValueError:
            raise
        logger.error("[WORKS_CSV][ADAPTER] op=works_csv_normalize_inline -- failed error_type=%s", type(exc).__name__)
        raise RuntimeError(E_INTERNAL) from None
    except Exception as exc:
        logger.error("[WORKS_CSV][ADAPTER] op=works_csv_normalize_inline -- failed error_type=%s", type(exc).__name__)
        raise RuntimeError(E_INTERNAL) from None


def works_csv_write_normalized(
    rows: list[CsvRow], delimiter: Dialect = ";", *, spreadsheet_safe: bool = False
) -> WriteResult:
    """Write machine CSV with unchanged IDs and values; spreadsheet_safe is a separate display-only export.

    Raises `ValueError` with an `E_*` code for a bad delimiter or a row/cell/content over the limits,
    `RuntimeError(E_INTERNAL)` for anything unexpected.
    """
    logger.info("[WORKS_CSV][ADAPTER] op=works_csv_write_normalized -- start")
    if delimiter not in ALLOWED_DELIMITERS:
        raise _fail(E_DELIMITER_INVALID, "unsupported delimiter")
    if not isinstance(rows, list):
        raise RuntimeError(E_INTERNAL)
    if type(spreadsheet_safe) is not bool:
        raise RuntimeError(E_INTERNAL)
    if len(rows) > MAX_ROWS:
        raise _fail(E_LIMIT_ROWS, "too many rows")
    try:
        warnings: list[CsvWarning] = []
        buffer = CsvBuffer(MAX_CONTENT_CHARS)
        writer = csv.writer(
            buffer,
            delimiter=delimiter,
            lineterminator="\n",
            quoting=csv.QUOTE_MINIMAL,
            doublequote=True,
        )
        writer.writerow(list(CANONICAL_COLUMNS))
        for pos, row in enumerate(rows, start=1):
            if not isinstance(row, CsvRow):
                raise RuntimeError(E_INTERNAL)
            cells = _row_cells(row, pos)
            serialized = [
                _guard_cell(cells[column], pos, column, warnings) if spreadsheet_safe else cells[column]
                for column in CANONICAL_COLUMNS
            ]
            writer.writerow(serialized)
        content = buffer.getvalue()
        logger.info("[WORKS_CSV][ADAPTER] op=works_csv_write_normalized -- finished rows=%d", len(rows))
        return WriteResult(
            content=content,
            row_count=len(rows),
            dialect=delimiter,
            warnings=warnings,
        )
    except ServiceError:
        raise
    except (ValueError, TypeError) as exc:
        logger.error("[WORKS_CSV][ADAPTER] op=works_csv_write_normalized -- failed error_type=%s", type(exc).__name__)
        raise RuntimeError(E_INTERNAL) from None
    except Exception as exc:
        logger.error("[WORKS_CSV][ADAPTER] op=works_csv_write_normalized -- failed error_type=%s", type(exc).__name__)
        raise RuntimeError(E_INTERNAL) from None


def works_csv_download_normalize_upload(
    request: DownloadRequest,
    *,
    environ: Mapping[str, str] | None = None,
    http_client: HttpClient | None = None,
    s3_client: S3ReadClient | S3WriteClient | None = None,
    deadline: float | None = None,
    progress=None,
) -> UploadResult:
    """Download -> normalize (delimiter auto-detected) -> write canonical CSV -> upload, in that order.

    All limits and URL/bucket checks stay in the delegated modules. `environ`, `http_client` and
    `s3_client` come from the pipeline worker and tests. Raises `ValueError` (`E_*`) from any step and `RuntimeError`
    (`E_UPLOAD_FAILED` or `E_INTERNAL`).
    """
    logger.info("[WORKS_CSV][ADAPTER] op=works_csv_download_normalize_upload -- start")
    deadline = time.monotonic() + FETCH_TIMEOUT_SECONDS if deadline is None else deadline
    if http_client is None and s3_client is None and environ is None:
        return run_pipeline(request, deadline)
    try:
        if time.monotonic() >= deadline:
            raise _fail(E_DOWNLOAD_FAILED, "operation deadline exceeded")
        if progress is not None:
            progress("download")
        downloaded = download_csv(
            request,
            environ=environ,
            http_client=http_client,
            s3_client=s3_client,
            deadline=deadline,
        )
        if progress is not None:
            progress("normalize")
        def upload(stream):
            if progress is not None:
                progress("upload")
            return upload_normalized_csv(stream, environ=environ, s3_client=s3_client)

        result_url, row_count, dialect = normalize_upload(
            downloaded.content, deadline=deadline, upload=upload,
        )
        logger.info(
            "[WORKS_CSV][ADAPTER] op=works_csv_download_normalize_upload -- finished rows=%d",
            row_count,
        )
        return UploadResult(
            csv_url=result_url,
            rows_count=row_count,
            columns=list(CANONICAL_COLUMNS),
            encoding=downloaded.encoding,
            delimiter=dialect,
            warnings=[],
        )
    except ServiceError:
        raise
    except CsvDomainError:
        # Download-layer domain errors are a ValueError subclass by design;
        # the exact-type check below would misroute them to E_INTERNAL.
        raise
    except ValueError as exc:
        if type(exc) is ValueError:
            raise
        logger.error(
            "[WORKS_CSV][ADAPTER] op=works_csv_download_normalize_upload -- failed error_type=%s", type(exc).__name__
        )
        raise RuntimeError(E_INTERNAL) from None
    except RuntimeError as exc:
        if str(exc) in (E_INTERNAL, E_UPLOAD_FAILED):
            raise
        logger.error(
            "[WORKS_CSV][ADAPTER] op=works_csv_download_normalize_upload -- failed error_type=%s", type(exc).__name__
        )
        raise RuntimeError(E_INTERNAL) from None
    except Exception as exc:
        logger.error(
            "[WORKS_CSV][ADAPTER] op=works_csv_download_normalize_upload -- failed error_type=%s", type(exc).__name__
        )
        raise RuntimeError(E_INTERNAL) from None
