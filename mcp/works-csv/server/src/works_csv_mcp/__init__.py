"""works-csv MCP transport package.

The public domain API lives in works_csv_adapter. Importing this package
registers the FastMCP server exports; it reads only PORT and the
non-secret MCP transport allow-lists at import and performs no
network or storage I/O.
"""

from .server import (
    works_csv_download_normalize_upload,
    works_csv_normalize_inline,
    works_csv_write_normalized,
    main,
    mcp,
)

__all__ = [
    "works_csv_download_normalize_upload",
    "works_csv_normalize_inline",
    "works_csv_write_normalized",
    "main",
    "mcp",
]
