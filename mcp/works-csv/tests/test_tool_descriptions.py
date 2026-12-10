"""What the agent reads: each tool's description names the one table this service accepts, taken from `config.py`.

An agent picks a tool by its name and description: a generic "normalize CSV text" wording would draw tables this parser
must refuse with `E_HEADER_UNKNOWN`. The description is built from the column constants, so it cannot drift from the
parser. Also here: an allow-list set under any other name (e.g. `CSV_ALLOWED_HOSTS`) must not open the source; the lists
stay empty and the URL is refused with `E_URL_FORBIDDEN`.
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

import works_csv_mcp.server as srv  # noqa: E402
from works_csv_adapter import DownloadRequest  # noqa: E402
from works_csv_adapter import download as dl  # noqa: E402
from works_csv_adapter.config import (  # noqa: E402
    CANONICAL_COLUMNS,
    E_URL_FORBIDDEN,
    OPTIONAL_COLUMNS,
    REQUIRED_COLUMNS,
    WORKS_TABLE_SCHEMA,
)

TOOLS = ("works_csv_normalize_inline", "works_csv_write_normalized", "works_csv_download_normalize_upload")


def descriptions() -> dict[str, str]:
    return {tool.name: tool.description for tool in asyncio.run(srv.mcp.list_tools())}


@pytest.mark.parametrize("tool", TOOLS)
def test_the_first_line_of_every_tool_description_names_the_works_table_and_all_its_columns(tool):
    first_line = descriptions()[tool].splitlines()[0]
    assert "works table" in first_line
    assert [column for column in CANONICAL_COLUMNS if column not in first_line] == []
    assert "any other column is rejected" in first_line


def test_the_sentence_puts_required_columns_before_optional_ones_as_the_constants_do():
    required_part, optional_part = WORKS_TABLE_SCHEMA.split("optional columns")
    assert all(column in required_part for column in REQUIRED_COLUMNS)
    assert all(column in optional_part for column in OPTIONAL_COLUMNS)
    assert not any(column in optional_part for column in REQUIRED_COLUMNS)


def test_the_three_column_constants_describe_the_same_set():
    """Required plus optional are exactly the canonical columns, so the sentence built from them cannot omit or invent one."""
    assert set(CANONICAL_COLUMNS) == set(REQUIRED_COLUMNS) | set(OPTIONAL_COLUMNS)
    assert not set(REQUIRED_COLUMNS) & set(OPTIONAL_COLUMNS)


@pytest.mark.parametrize(
    "url,old_name",
    [
        ("https://data.example.com/a.csv", "CSV_ALLOWED_HOSTS"),
        ("s3://bucket/a.csv", "CSV_ALLOWED_S3_BUCKETS"),
    ],
    ids=["https", "s3"],
)
def test_the_variables_of_the_old_name_do_not_open_the_source(url, old_name):
    refused_with = None
    try:
        dl.download_csv(DownloadRequest(csv_url=url), environ={old_name: "data.example.com,bucket"})
    except ValueError as exc:
        refused_with = str(exc)
    assert refused_with is not None and E_URL_FORBIDDEN in refused_with
