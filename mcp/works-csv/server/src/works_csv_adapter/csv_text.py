
import codecs
import csv
import io

from .config import CANONICAL_COLUMNS, CSV_ENCODINGS

__all__ = ("decode_csv_bytes", "detect_csv_delimiter")

_UTF_BOMS = (codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)


def decode_csv_bytes(content: bytes) -> tuple[str, str]:
    """(text, encoding) for the first of `CSV_ENCODINGS` that fits; `UnicodeError` if none does."""
    # cp1251 accepts NUL and UTF-16/32 BOM bytes without error, so refuse them before trying encodings.
    if content.startswith(_UTF_BOMS) or b"\x00" in content:
        raise UnicodeError("unsupported CSV encoding")
    for encoding in CSV_ENCODINGS:
        try:
            return content.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise UnicodeError("unsupported CSV encoding")


def detect_csv_delimiter(text: str) -> str:
    """The delimiter that splits the header into the most known columns; `;` when neither wins."""
    sample = text[1:100_001] if text.startswith("\ufeff") else text[:100_000]

    def known_columns(delimiter: str) -> int:
        try:
            reader = csv.reader(io.StringIO(sample), delimiter=delimiter)
            cells = next((row for row in reader if any(cell.strip() for cell in row)), [])
        except csv.Error:
            return 0
        return sum(cell.strip() in CANONICAL_COLUMNS for cell in cells)

    return "," if known_columns(",") > known_columns(";") else ";"
