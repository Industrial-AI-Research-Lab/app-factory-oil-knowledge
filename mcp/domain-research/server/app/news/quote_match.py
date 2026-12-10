from __future__ import annotations

import re
from copy import deepcopy

# Wiki targets carry parentheses ("Twin_(DTO)") and titles repeat them, so the
# target allows one balanced pair and a quoted title before the closing bracket.
MARKDOWN_LINK = re.compile(
    r"!?\[([^\]]*)\]"
    r"\((?:(?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"]*\"|\s+'[^']*')?\s*|[^)]*)\)"
)
MARKUP = re.compile(r"\*\*|__|\*|`")
TYPOGRAPHY = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', " ": " "})


def match_text(value: str) -> str:
    # Extraction drops spaces next to links ("[Orion](url)spacecraft"), so
    # whitespace is ignored entirely rather than collapsed.
    value = MARKUP.sub("", MARKDOWN_LINK.sub(r"\1", value)).translate(TYPOGRAPHY)
    return "".join(value.split())


def _quotes(value):
    if isinstance(value, dict):
        matched = {key: _quotes(item) for key, item in value.items()}
        if isinstance(value.get("quote"), str):
            matched["quote"] = match_text(value["quote"])
            matched["shown_quote"] = value["quote"]
        return matched
    if isinstance(value, list):
        return [_quotes(item) for item in value]
    return value


def matchable_quotes(
    decisions: dict, sources: dict[str, dict]
) -> tuple[dict, dict[str, dict]]:
    # Saved sources keep extracted Markdown while agents quote the rendered
    # sentence, so excerpts are compared without link targets, emphasis,
    # typographic quotes or whitespace. The stored result keeps the original quotes.
    # The title stays apart from text because reposts are detected by equal text.
    return _quotes(deepcopy(decisions)), {
        source_id: {
            **source,
            "text": match_text(source["text"]),
            "match_title": match_text(source.get("title") or ""),
        }
        for source_id, source in sources.items()
    }
