#!/usr/bin/env python3
"""MCP tool for converting DoclingDocument JSON into chunked JSONL."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from shared_code.presign_get_and_put import download_file, upload_document
from converter import convert

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)
mcp = FastMCP(name="Docling JSONL Chunker")
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8022"))


@mcp.tool
async def convert_docling_json_to_jsonl(
    download_url: str,
    upload_url: str,
    content_type: str,
    max_chars: int = 6000,
    min_chars: int = 300,
    split_heading_level: int = 1,
) -> dict[str, Any]:
    """
    Convert a DoclingDocument JSON into chunked JSONL and upload it.

    Args:
        download_url: Presigned GET URL of the source DoclingDocument JSON.
        upload_url: Presigned PUT URL for the resulting JSONL.
        content_type: Exact Content-Type returned by attachment_presign_put.
        max_chars: Maximum chunk size in characters. Default: 6000.
        min_chars: Minimum chunk size in characters. Default: 300.
        split_heading_level: Heading level for section splitting. Default: 1.

    Returns:
        Upload status, chunk count and output size in bytes.
    """

    if max_chars < 1:
        raise ValueError("max_chars must be positive")

    if min_chars < 0:
        raise ValueError("min_chars cannot be negative")

    if split_heading_level < 1:
        raise ValueError(
            "split_heading_level must be at least 1"
        )

    logger.info(
        "[chunker] START max_chars=%d min_chars=%d "
        "split_heading_level=%d",
        max_chars,
        min_chars,
        split_heading_level,
    )

    document_bytes = await download_file(download_url)

    with tempfile.TemporaryDirectory(
        prefix="docling-chunks-"
    ) as tmp:

        source = Path(tmp) / "document.json"
        target = Path(tmp) / "chunks.jsonl"

        await asyncio.to_thread(
            source.write_bytes,
            document_bytes,
        )

        count = await asyncio.to_thread(
            convert,
            source,
            target,
            max_chars,
            min_chars,
            split_heading_level,
        )

        result_bytes = await asyncio.to_thread(
            target.read_bytes,
        )

    if not result_bytes:
        raise RuntimeError(
            "Conversion produced an empty JSONL file. "
            "Upload skipped."
        )

    logger.info(
        "[chunker] Converted chunks=%d size=%d bytes",
        count,
        len(result_bytes),
    )

    await upload_document(
        upload_url=upload_url,
        content=result_bytes,
        content_type=content_type,
    )

    logger.info(
        "[chunker] SUCCESS chunks=%d uploaded_bytes=%d",
        count,
        len(result_bytes),
    )

    return {
        "status": "success",
        "uploaded": True,
        "chunks_count": count,
        "size_bytes": len(result_bytes),
    }


if __name__ == "__main__":
    mcp.run(
        transport="http",
        host=HOST,
        port=PORT,
    )
