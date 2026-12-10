"""Reject oversized CSV before appending a serialized row to the output."""

import io

from .config import E_LIMIT_CONTENT
from .errors import ServiceError


class CsvBuffer(io.StringIO):
    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit
        self.byte_count = 0

    def write(self, text: str) -> int:
        size = len(text.encode("utf-8"))
        if self.tell() + len(text) > self.limit or self.byte_count + size > self.limit:
            raise ServiceError(f"{E_LIMIT_CONTENT}: serialized CSV exceeds character or UTF-8 byte limit")
        written = super().write(text)
        self.byte_count += size
        return written
