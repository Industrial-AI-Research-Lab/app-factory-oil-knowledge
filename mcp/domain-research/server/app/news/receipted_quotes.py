from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from ..errors import ToolFailure
from ..quote_receipts import verify_quote_receipt

QuoteOffset = Annotated[int, Field(ge=0)]
QuoteReceipt = Annotated[str, StringConstraints(pattern=r"^v1\.[A-Za-z0-9_-]{43}$")]
QuoteText = Annotated[str, StringConstraints(min_length=1, max_length=12_000)]


def verified_quotes(
    decisions: dict, sources: dict[str, dict], signing_key: str | bytes
) -> set[tuple[str, str]]:
    """`decisions` must be in input order: failure paths index the caller's lists."""
    proved: set[tuple[str, str]] = set()
    for index, publication in enumerate(decisions["publications"]):
        for position, item in enumerate(publication["evidence"]):
            path = f"$.decisions.publications[{index}].evidence[{position}]"
            if (
                item.get("source_id", publication["source_id"])
                != publication["source_id"]
            ):
                raise ToolFailure(
                    "NEWS_EVIDENCE_INVALID",
                    "Publication evidence cites another source",
                    path=path,
                )
            _prove(item, publication["source_id"], sources, signing_key, path, proved)
    for index, event in enumerate(decisions["events"]):
        base = f"$.decisions.events[{index}]"
        cited = [
            *(
                (item, f"{base}.evidence[{position}]")
                for position, item in enumerate(event["evidence"])
            ),
            *(
                (item, f"{base}.companies[{position}]")
                for position, item in enumerate(event["companies"])
            ),
        ]
        if event["adoption"] is not None:
            cited.append((event["adoption"], f"{base}.adoption"))
        for item, path in cited:
            _prove(item, item["source_id"], sources, signing_key, path, proved)
    return proved


def _prove(
    item: dict,
    source_id: str,
    sources: dict[str, dict],
    signing_key: str | bytes,
    path: str,
    proved: set[tuple[str, str]],
) -> None:
    if item.get("quote_receipt") is None:
        return
    text = sources.get(source_id, {}).get("text")
    start, end, quote = item["start"], item["end"], item["quote"]
    if (
        text is None
        or text[start:end] != quote
        or not verify_quote_receipt(
            source_id=source_id,
            text=text,
            start=start,
            end=end,
            quote=quote,
            receipt=item["quote_receipt"],
            signing_key=signing_key,
        )
    ):
        raise ToolFailure(
            "NEWS_EVIDENCE_INVALID",
            "Signed quote does not match its receipt or the saved source text; "
            "sign it again with sign_snapshot_quotes",
            path=path,
        )
    proved.add((source_id, quote))
