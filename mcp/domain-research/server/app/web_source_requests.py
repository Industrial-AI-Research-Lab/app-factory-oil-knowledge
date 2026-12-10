from __future__ import annotations

from dataclasses import dataclass

from .errors import ToolFailure
from .http_io import validate_signed_url
from .web_source_normalization import is_utf8
from .web_source_receipts import valid_bundle_receipt, valid_bundle_sha256

MAX_SOURCES = 20


def _input_error(message: str, path: str | None = None) -> ToolFailure:
    return ToolFailure("INPUT_INVALID", message, path=path)


@dataclass(frozen=True)
class ReadWebFragmentsRequest:
    bundle_url: str
    expected_bundle_sha256: str
    bundle_receipt: str
    source_ids: list[str]
    start: int = 0
    max_chars_per_source: int = 6000

    def __post_init__(self) -> None:
        validate_signed_url(self.bundle_url)
        if not valid_bundle_sha256(self.expected_bundle_sha256):
            raise _input_error(
                "expected_bundle_sha256 must be 64 hex characters",
                "$.expected_bundle_sha256",
            )
        object.__setattr__(
            self,
            "expected_bundle_sha256",
            self.expected_bundle_sha256.lower(),
        )
        if not valid_bundle_receipt(self.bundle_receipt):
            raise _input_error("bundle_receipt is invalid", "$.bundle_receipt")
        if not isinstance(self.source_ids, list) or not self.source_ids:
            raise _input_error("source_ids must not be empty", "$.source_ids")
        if len(self.source_ids) > MAX_SOURCES:
            raise _input_error(
                f"source_ids must contain at most {MAX_SOURCES} ids per call",
                "$.source_ids",
            )
        for index, source_id in enumerate(self.source_ids):
            if not is_utf8(source_id) or not 1 <= len(source_id) <= 64:
                raise _input_error("source_ids are invalid", f"$.source_ids[{index}]")
        if len(self.source_ids) != len(set(self.source_ids)):
            raise _input_error("source_ids must not contain duplicates", "$.source_ids")
        if (
            isinstance(self.start, bool)
            or not isinstance(self.start, int)
            or self.start < 0
        ):
            raise _input_error("start must be a non-negative integer", "$.start")
        if (
            isinstance(self.max_chars_per_source, bool)
            or not isinstance(self.max_chars_per_source, int)
            or not 1 <= self.max_chars_per_source <= 12_000
        ):
            raise _input_error(
                "max_chars_per_source must be between 1 and 12000",
                "$.max_chars_per_source",
            )
