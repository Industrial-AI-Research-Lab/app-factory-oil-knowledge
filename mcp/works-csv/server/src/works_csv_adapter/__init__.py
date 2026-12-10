"""CSV domain adapter over the canonical CSV pipeline.

This package is the public integration boundary for the works-csv MCP. It owns
immutable data models, parsing, bounded download, normalization, and S3
storage. It never imports FastMCP or the transport package.
"""

from .config import ADMISSION_TIMEOUT_SECONDS, E_DOWNLOAD_FAILED, E_INTERNAL, E_URL_INVALID, WORKS_TABLE_SCHEMA
from .models import (
    CsvRow,
    CsvWarning,
    Dialect,
    DownloadRequest,
    Edge,
    GranularUnit,
    NormalizeDelimiter,
    NormalizeResult,
    StructureItem,
    UploadResult,
    WriteResult,
)
from .service import (
    works_csv_download_normalize_upload,
    works_csv_normalize_inline,
    works_csv_write_normalized,
)

__all__ = (
    "CsvRow",
    "CsvWarning",
    "Dialect",
    "DownloadRequest",
    "E_INTERNAL",
    "WORKS_TABLE_SCHEMA",
    "ADMISSION_TIMEOUT_SECONDS",
    "E_DOWNLOAD_FAILED",
    "E_URL_INVALID",
    "Edge",
    "GranularUnit",
    "NormalizeDelimiter",
    "NormalizeResult",
    "StructureItem",
    "UploadResult",
    "WriteResult",
    "works_csv_download_normalize_upload",
    "works_csv_normalize_inline",
    "works_csv_write_normalized",
)
