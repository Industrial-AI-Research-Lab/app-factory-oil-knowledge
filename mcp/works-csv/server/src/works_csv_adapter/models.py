"""Frozen Pydantic models of the works-csv tools: canonical rows, results, and the URL request/response.

No parsing, settings or I/O here. Class docstrings below become the descriptions agents see in the tool schema.
"""

import math
from typing import Literal, TypeAlias
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

__all__ = (
    "StructureItem",
    "Edge",
    "Dialect",
    "NormalizeDelimiter",
    "GranularUnit",
    "CsvRow",
    "CsvWarning",
    "NormalizeResult",
    "WriteResult",
    "DownloadRequest",
    "UploadResult",
)

# StructureItem: (code, name, level, priority)
StructureItem: TypeAlias = tuple[str, str, int, int]
# Edge: (predecessor, connection_type, lag).
# SF is intentionally unsupported: the Planning scheduler rejects it, so it is a schema error here
# instead of a silent downstream failure.
Edge: TypeAlias = tuple[str, Literal["FS", "SS", "FF"], int]
Dialect: TypeAlias = Literal[";", ","]
NormalizeDelimiter: TypeAlias = Literal["auto", ";", ","]


class GranularUnit(BaseModel):
    """Single granular unit reference."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    name: str
    measurement: str
    category: str = Field(default="")

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, value: object) -> object:
        if value is None:
            return ""
        return value

    @field_validator("code", "name", "measurement")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be non-empty")
        return value


class CsvRow(BaseModel):
    """Single normalized CSV data row."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    activity_id: str
    activity_name: str
    volume: float
    measurement: str
    structure: list[StructureItem] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)
    granular_unit: GranularUnit | None = None

    @field_validator("activity_id", "activity_name", "measurement")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be non-empty")
        return value

    @field_validator("volume", mode="before")
    @classmethod
    def _reject_bool_volume(cls, value: object) -> object:
        """Reject bools before lax float coercion (`True` would become 1.0)."""
        if isinstance(value, bool):
            raise ValueError("must not be a bool")
        return value

    @field_validator("structure", "edges", mode="before")
    @classmethod
    def _reject_bool_nested(cls, value: object) -> object:
        """Reject bools in the int slots (level, priority, lag): lax coercion would turn them into 0/1."""
        if isinstance(value, (list, tuple)):
            for entry in value:
                if isinstance(entry, (list, tuple)):
                    for slot in entry[2:]:
                        if isinstance(slot, bool):
                            raise ValueError("must not be a bool")
        return value

    @field_validator("volume")
    @classmethod
    def _reject_non_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("must be finite")
        return value


class CsvWarning(BaseModel):
    """Non-fatal normalization or serialization warning."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    row: int | None = None
    column: str | None = None
    message: str


class NormalizeResult(BaseModel):
    """Structured result of CSV normalization."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rows: list[CsvRow]
    dialect: Dialect
    warnings: list[CsvWarning] = Field(default_factory=list)


class WriteResult(BaseModel):
    """Serialized result of CSV writing."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    content: str
    row_count: int
    dialect: Dialect
    warnings: list[CsvWarning] = Field(default_factory=list)


def _check_url(value: object) -> object:
    """Validate https/s3 URL syntax via urlsplit (no DNS/network)."""
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError("must be non-empty")
    stripped = value.strip()
    if not stripped:
        raise ValueError("must be non-empty")
    try:
        parts = urlsplit(stripped)
        port = parts.port if parts.scheme == "https" else None
    except ValueError:
        raise ValueError("unsupported URL scheme")
    if parts.scheme not in ("https", "s3"):
        raise ValueError("unsupported URL scheme")
    if not stripped.startswith(parts.scheme + "://"):
        raise ValueError("unsupported URL scheme")
    if parts.username or parts.password or parts.fragment:
        raise ValueError("URL must not include credentials or fragment")
    if parts.scheme == "https":
        if not parts.hostname or not parts.path or parts.path == "/" or port == 0:
            raise ValueError("URL must include host and path")
    else:
        if not parts.netloc or not parts.path.strip("/"):
            raise ValueError("URL must include bucket and key")
    return stripped


class DownloadRequest(BaseModel):
    """URL download request (lexical only; DNS/SSRF in download.py)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    csv_url: str

    @field_validator("csv_url", mode="before")
    @classmethod
    def _validate_csv_url(cls, value: object) -> object:
        return _check_url(value)


class UploadResult(BaseModel):
    """Upload result with safe metadata; the result URL is checked lexically only."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    csv_url: str
    rows_count: int = Field(ge=0)
    columns: list[str]
    encoding: Literal["utf-8-sig", "cp1251"]
    delimiter: Dialect
    warnings: list[CsvWarning] = Field(default_factory=list)

    @field_validator("csv_url", mode="before")
    @classmethod
    def _validate_csv_url(cls, value: object) -> object:
        return _check_url(value)

    @field_validator("rows_count", mode="before")
    @classmethod
    def _reject_bool_rows(cls, value: object) -> object:
        """Reject bool before int coercion."""
        if isinstance(value, bool):
            raise ValueError("must be integer")
        return value

    @field_validator("columns", mode="before")
    @classmethod
    def _validate_columns(cls, value: object) -> object:
        if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
            raise ValueError("invalid columns")
        seen: set[str] = set()
        for item in value:
            if isinstance(item, bool) or not isinstance(item, str):
                raise ValueError("must be non-empty")
            if not item.strip():
                raise ValueError("must be non-empty")
            if item in seen:
                raise ValueError("duplicate column")
            seen.add(item)
        return list(value)
