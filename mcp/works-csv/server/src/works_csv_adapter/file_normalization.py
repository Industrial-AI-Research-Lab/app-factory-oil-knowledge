"""Normalize a downloaded file without materializing all rows or output text."""

import csv
import io
import time
from tempfile import TemporaryFile

from .config import CANONICAL_COLUMNS, E_DOWNLOAD_FAILED, E_EMPTY_CONTENT, E_LIMIT_DOWNLOAD, MAX_DOWNLOAD_BYTES
from .errors import ServiceError
from .csv_text import detect_csv_delimiter
from .row_reader import iter_csv_rows


class BoundedUtf8Writer:
    def __init__(self, stream):
        self.stream = stream
        self.size = 0

    def write(self, text):
        payload = text.encode("utf-8")
        if self.size + len(payload) > MAX_DOWNLOAD_BYTES:
            raise ServiceError(f"{E_LIMIT_DOWNLOAD}: normalized file too large")
        self.stream.write(payload)
        self.size += len(payload)
        return len(text)


def normalize_upload(content, *, deadline, upload):
    """Download is already byte-bounded; only one parsed row is held at a time.

    The existing downloader still owns a bounded decoded input buffer. This
    avoids additional whole-table and whole-output copies, not all input memory.
    No S3 object is published until the entire CSV has validated.
    """
    from .service import _row_cells

    if content.startswith("\ufeff"):
        content = content[1:]
    if not content or content.isspace():
        raise ServiceError(f"{E_EMPTY_CONTENT}: empty content")
    dialect = detect_csv_delimiter(content[:100_000])
    count = 0
    with io.StringIO(content) as source, TemporaryFile(mode="w+b") as target:
        writer = csv.writer(BoundedUtf8Writer(target), delimiter=dialect, lineterminator="\n")
        writer.writerow(CANONICAL_COLUMNS)
        for count, row in enumerate(iter_csv_rows(source, dialect), 1):
            if time.monotonic() >= deadline:
                raise ServiceError(f"{E_DOWNLOAD_FAILED}: operation deadline exceeded")
            cells = _row_cells(row, count)
            writer.writerow([cells[column] for column in CANONICAL_COLUMNS])
        if time.monotonic() >= deadline:
            raise ServiceError(f"{E_DOWNLOAD_FAILED}: operation deadline exceeded")
        target.seek(0)
        return upload(target), count, dialect
