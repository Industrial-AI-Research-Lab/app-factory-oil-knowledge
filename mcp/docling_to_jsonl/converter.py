from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from chunk_splitting import split_table, split_text
from docling_utils import element_units, flatten_body


def convert(
    input_path: Path,
    output_path: Path,
    max_chars: int = 6000,
    min_chars: int = 300,
    split_heading_level: int = 1,
) -> int:

    doc = json.loads(
        input_path.read_text(encoding="utf-8")
    )

    if max_chars < 1:
        raise ValueError("--max-chars must be positive")

    if min_chars < 0:
        raise ValueError("--min-chars cannot be negative")

    if split_heading_level < 1:
        raise ValueError(
            "--split-heading-level must be at least 1"
        )

    document_name = str(
        doc.get("name") or input_path.name
    )

    document_id = str(uuid.uuid4())

    headings: list[str] = []
    chapter = ""

    current_units: list[str] = []
    current_len = 0
    current_part: int | None = None

    chunks: list[dict[str, Any]] = []

    def emit() -> None:
        nonlocal current_units, current_len, current_part

        text = "\n\n".join(
            x for x in current_units if x.strip()
        ).strip()

        if text:
            record = {
                "es_id": str(uuid.uuid4()),
                "document_id": document_id,
                "document_name": document_name,
                "chunk_index": len(chunks) + 1,
                "chapter": chapter,
                "headings": headings.copy(),
                "text": text,
            }

            if current_part is not None:
                record["part"] = current_part

            chunks.append(record)

        current_units = []
        current_len = 0
        current_part = None

    def add_unit(
        unit: str,
        kind: str = "text",
    ) -> None:

        nonlocal current_len, current_part

        unit = unit.strip()

        if not unit:
            return

        pieces = [unit]

        is_split_paragraph = (
            kind == "text"
            and len(unit) > max_chars
        )

        if is_split_paragraph:
            pieces = split_text(unit, max_chars)

        elif kind == "table" and len(unit) > max_chars:
            pieces = split_table(unit, max_chars)

        if is_split_paragraph and current_units:
            emit()

        for piece_index, piece in enumerate(pieces, 1):

            if is_split_paragraph:
                if current_units:
                    emit()

                current_part = piece_index

            separator_len = 2 if current_units else 0

            if (
                current_units
                and current_len + separator_len + len(piece)
                > max_chars
            ):
                emit()

            current_units.append(piece)

            current_len += (
                (2 if len(current_units) > 1 else 0)
                + len(piece)
            )

            if is_split_paragraph:
                emit()

    for element in flatten_body(doc):

        label = str(
            element.get("label", "")
        ).lower()

        if label in {
            "section_header",
            "title",
            "heading",
        }:
            heading_text = str(
                element.get(
                    "text",
                    element.get("orig", ""),
                )
            ).strip()

            if not heading_text:
                continue

            level = int(
                element.get("level", 1) or 1
            )

            emit()

            if level <= split_heading_level:
                headings = headings[:level - 1]
                chapter = heading_text
            else:
                headings = headings[:level - 1]

            while len(headings) < level - 1:
                headings.append("")

            headings.append(heading_text)

            continue

        for unit in element_units(element):
            add_unit(
                unit["text"],
                unit["kind"],
            )

    emit()

    if min_chars > 0 and len(chunks) > 1:

        merged: list[dict[str, Any]] = []

        for chunk in chunks:

            if (
                merged
                and len(chunk["text"]) < min_chars
                and chunk["chapter"] == merged[-1]["chapter"]
                and chunk["headings"] == merged[-1]["headings"]
                and (
                    len(merged[-1]["text"])
                    + 2
                    + len(chunk["text"])
                    <= max_chars
                )
            ):
                merged[-1]["text"] += (
                    "\n\n" + chunk["text"]
                )

            else:
                merged.append(chunk)

        chunks = merged

        for i, chunk in enumerate(chunks, 1):
            chunk["chunk_index"] = i

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with output_path.open(
        "w",
        encoding="utf-8",
    ) as f:

        for chunk in chunks:
            f.write(
                json.dumps(
                    chunk,
                    ensure_ascii=False,
                ) + "\n"
            )

    return len(chunks)
