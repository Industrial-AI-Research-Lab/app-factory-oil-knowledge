from __future__ import annotations

import re
from typing import Any


def ref_index(ref: str) -> tuple[str, int] | None:
    """Turn '#/texts/3' into ('texts', 3)."""

    match = re.fullmatch(r"#/([^/]+)/(\d+)", ref or "")

    return (
        (match.group(1), int(match.group(2)))
        if match
        else None
    )


def resolve_ref(
    doc: dict[str, Any],
    ref: str,
) -> dict[str, Any] | None:

    parsed = ref_index(ref)

    if not parsed:
        return None

    collection, index = parsed
    values = doc.get(collection)

    if isinstance(values, list) and 0 <= index < len(values):
        return values[index]

    if collection == "body":
        body = doc.get("body")
        return body if isinstance(body, dict) else None

    return None


def cell_text(cell: dict[str, Any]) -> str:
    return (
        str(cell.get("text", ""))
        .replace("\n", " ")
        .replace("|", r"\|")
        .strip()
    )


def table_rows(
    table: dict[str, Any],
) -> list[list[str]]:

    data = table.get("data") or {}
    cells = data.get("table_cells") or []

    if not cells:
        return []

    max_row = max(
        int(
            c.get(
                "end_row_offset_idx",
                c.get("start_row_offset_idx", 0) + 1,
            )
        )
        for c in cells
    )

    max_col = max(
        int(
            c.get(
                "end_col_offset_idx",
                c.get("start_col_offset_idx", 0) + 1,
            )
        )
        for c in cells
    )

    grid = [
        ["" for _ in range(max_col)]
        for _ in range(max_row)
    ]

    for cell in cells:
        r0 = int(cell.get("start_row_offset_idx", 0))
        r1 = int(cell.get("end_row_offset_idx", r0 + 1))
        c0 = int(cell.get("start_col_offset_idx", 0))
        c1 = int(cell.get("end_col_offset_idx", c0 + 1))

        value = cell_text(cell)

        if 0 <= r0 < max_row and 0 <= c0 < max_col:
            grid[r0][c0] = value

            for rr in range(r0, min(r1, max_row)):
                for cc in range(c0, min(c1, max_col)):
                    if (
                        (rr, cc) != (r0, c0)
                        and not grid[rr][cc]
                    ):
                        grid[rr][cc] = ""

    return grid


def table_to_markdown(
    table: dict[str, Any],
) -> list[str]:

    rows = table_rows(table)

    if not rows:
        return (
            [str(table.get("text", "")).strip()]
            if table.get("text")
            else []
        )

    width = max(len(row) for row in rows)

    rows = [
        row + [""] * (width - len(row))
        for row in rows
    ]

    header_idx = 0

    for cell in (table.get("data") or {}).get(
        "table_cells", []
    ):
        if cell.get("column_header"):
            header_idx = min(
                int(cell.get("start_row_offset_idx", 0)),
                len(rows) - 1,
            )
            break

    header = rows[header_idx]

    body_rows = (
        rows[:header_idx]
        + rows[header_idx + 1:]
    )

    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]

    lines.extend(
        "| " + " | ".join(row) + " |"
        for row in body_rows
    )

    return lines


def flatten_body(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Walk every node with children; Docling adds group labels between versions."""

    result: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(node: dict[str, Any]) -> None:
        if element_units(node) or str(
            node.get("label", "")
        ).lower() in {"section_header", "title", "heading"}:
            result.append(node)

        for child_ref in node.get("children", []) or []:
            ref = (
                child_ref.get("$ref", "")
                if isinstance(child_ref, dict)
                else ""
            )

            if not ref or ref in seen:
                continue

            seen.add(ref)

            child = resolve_ref(doc, ref)

            if isinstance(child, dict):
                walk(child)

    walk(doc.get("body", {}))
    return result


def element_units(
    element: dict[str, Any],
) -> list[dict[str, str]]:

    label = str(element.get("label", "")).lower()

    if (
        label == "table"
        or "table_cells" in (element.get("data") or {})
    ):
        lines = table_to_markdown(element)

        if not lines:
            return []

        return [{
            "text": "\n".join(lines),
            "kind": "table",
        }]

    text = str(
        element.get(
            "text",
            element.get("orig", ""),
        )
    ).strip()

    if not text:
        return []

    if label in {"list_item", "footnote"}:
        text = "- " + text

    return [{
        "text": text,
        "kind": "text",
    }]
