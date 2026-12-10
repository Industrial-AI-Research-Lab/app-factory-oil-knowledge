"""Reference works of a `normative-catalog/v1` file: the file Planning takes its norms from, read here for names only."""

import json
import logging
import os
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

logger = logging.getLogger(__name__)

MAX_CATALOG_BYTES = 5_000_000
_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ReferenceWork(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    code: str = Field(alias="work_id", min_length=1)
    name: _Text
    measurement: _Text = Field(alias="unit")
    category: str = ""

    @field_validator("code")
    @classmethod
    def _code_without_padding(cls, value):
        # Planning looks the code up as it is written in the file.
        if value != value.strip():
            raise ValueError("padded work_id")
        return value

    @field_validator("category", mode="before")
    @classmethod
    def _absent_category(cls, value):
        return "" if value is None else value


class _Document(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_name: Literal["normative-catalog/v1"] = Field(alias="schema")
    catalog_id: _Text
    version: _Text
    works: list[ReferenceWork] = Field(min_length=1)

    @field_validator("works")
    @classmethod
    def _unique_codes(cls, works):
        if len({work.code for work in works}) != len(works):
            raise ValueError("duplicate work_id")
        return works


@dataclass(frozen=True)
class ReferenceCatalog:
    catalog_id: str
    version: str
    works: tuple[ReferenceWork, ...]

    def in_unit(self, measurement: str) -> tuple[ReferenceWork, ...]:
        """Works with exactly this unit: Planning does not convert units, so no other work can carry the norm."""
        unit = measurement.strip()
        return tuple(work for work in self.works if work.measurement == unit)


_CACHED: dict[tuple, ReferenceCatalog] = {}


def load_reference_catalog(path: str) -> ReferenceCatalog:
    """Read the file; any failure is one `ValueError` that holds neither the path nor the content."""
    try:
        status = os.stat(path)
        if status.st_size > MAX_CATALOG_BYTES:
            raise ValueError("too large")
        key = (path, status.st_size, status.st_mtime_ns, status.st_ino)
        cached = _CACHED.get(key)
        if cached is not None:
            return cached
        with open(path, "rb") as handle:
            document = _Document.model_validate(json.loads(handle.read()))
    except (OSError, ValueError) as exc:
        logger.warning("[SEMANTIC_MCP][CATALOG] error_type=%s -- normative catalog cannot be used", type(exc).__name__)
        raise ValueError("normative catalog cannot be used") from None
    catalog = ReferenceCatalog(document.catalog_id, document.version, tuple(document.works))
    _CACHED.clear()
    _CACHED[key] = catalog
    return catalog
