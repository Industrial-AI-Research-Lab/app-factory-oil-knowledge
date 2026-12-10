from __future__ import annotations

import re


def split_text(
    text: str,
    limit: int,
) -> list[str]:

    if len(text) <= limit:
        return [text]

    sentences = re.split(
        r"(?<=[.!?])\s+",
        text,
    )

    pieces: list[str] = []
    current = ""

    for sentence in sentences:

        if len(sentence) > limit:
            words = sentence.split()

            for word in words:

                if (
                    current
                    and len(current) + 1 + len(word) > limit
                ):
                    pieces.append(current)
                    current = ""

                if not current and len(word) > limit:
                    pieces.append(word)
                else:
                    current = (
                        current + " " + word
                    ).strip()

        elif (
            current
            and len(current) + 1 + len(sentence) > limit
        ):
            pieces.append(current)
            current = sentence

        else:
            current = (
                current + " " + sentence
            ).strip()

    if current:
        pieces.append(current)

    return pieces


def split_table(
    markdown: str,
    limit: int,
) -> list[str]:
    """Split tables only between rows, repeating the header."""

    lines = markdown.splitlines()

    if len(lines) <= 2:
        return [markdown]

    header = lines[:2]

    pieces: list[str] = []
    current = header[:]

    for row in lines[2:]:

        candidate = current + [row]

        if (
            len(current) > 2
            and len("\n".join(candidate)) > limit
        ):
            pieces.append("\n".join(current))
            current = header + [row]
        else:
            current = candidate

    if current:
        pieces.append("\n".join(current))

    return pieces
