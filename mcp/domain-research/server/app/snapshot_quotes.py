from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import httpx
from pydantic import ConfigDict, with_config
from typing_extensions import TypedDict

from .errors import ToolFailure
from .http_io import validate_signed_url
from .quote_receipts import MAX_QUOTE_CHARS, MIN_QUOTE_CHARS, issue_quote_receipt
from .web_snapshot import MAX_SNAPSHOT_BUNDLE_BYTES, MAX_SNAPSHOT_SOURCES
from .web_source_normalization import is_utf8
from .web_source_receipts import valid_bundle_receipt, valid_bundle_sha256
from .web_sources import load_saved_sources

logger = logging.getLogger(__name__)
MAX_QUOTE_SPANS = 4
_SOURCE_ID = re.compile(r"[0-9a-f]{64}")
SIGN_QUOTES_DESCRIPTION = (
    "Signs up to 4 verbatim quotes from one source of a saved snapshot. Give "
    "each quote either as {quote: text}, copied exactly from read_web_snapshot "
    "(its first exact occurrence in the source is signed), or as {start, end}: "
    "a [start, end) span of the source's raw saved text counted in Python string "
    "indices (Unicode code points: an emoji or a combining accent is one index "
    "each), the same offsets read_web_snapshot uses for its start argument. A "
    "quote covers 20 to 1200 characters, at least 20 of them not whitespace. "
    "The returned quote is the raw slice, Markdown included; copy quote, start, "
    "end and quote_receipt unchanged into the evidence item."
)


@with_config(ConfigDict(extra="forbid"))
class QuoteSpan(TypedDict):
    start: int
    end: int


@with_config(ConfigDict(extra="forbid"))
class VerbatimQuote(TypedDict):
    quote: str


def _input_error(message: str, path: str, detail: str | None = None) -> ToolFailure:
    return ToolFailure("INPUT_INVALID", message, path=path, detail=detail)


def _offset(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _length_problem(length: int) -> str | None:
    if MIN_QUOTE_CHARS <= length <= MAX_QUOTE_CHARS:
        return None
    return f"a quote must cover {MIN_QUOTE_CHARS} to {MAX_QUOTE_CHARS} characters"


def _item_problem(item: object) -> str | None:
    if isinstance(item, dict) and set(item) == {"quote"}:
        if not is_utf8(item["quote"]):
            return "quote must be text"
        return _length_problem(len(item["quote"]))
    if not isinstance(item, dict) or set(item) != {"start", "end"}:
        return "each quote must be either {start, end} or {quote}"
    start, end = item["start"], item["end"]
    if not _offset(start) or not _offset(end) or start >= end:
        return "start and end must be integers with 0 <= start < end"
    return _length_problem(end - start)


@dataclass(frozen=True)
class SignQuotesRequest:
    bundle_url: str
    expected_bundle_sha256: str
    bundle_receipt: str
    source_id: str
    quotes: list[dict]

    def __post_init__(self) -> None:
        validate_signed_url(self.bundle_url)
        if not valid_bundle_sha256(self.expected_bundle_sha256):
            raise _input_error(
                "expected_bundle_sha256 must be 64 hex characters",
                "$.expected_bundle_sha256",
            )
        object.__setattr__(
            self, "expected_bundle_sha256", self.expected_bundle_sha256.lower()
        )
        if not valid_bundle_receipt(self.bundle_receipt):
            raise _input_error("bundle_receipt is invalid", "$.bundle_receipt")
        if not isinstance(self.source_id, str) or not _SOURCE_ID.fullmatch(
            self.source_id
        ):
            raise _input_error(
                "source_id must be 64 lowercase hex characters", "$.source_id"
            )
        if not isinstance(self.quotes, list) or not (
            1 <= len(self.quotes) <= MAX_QUOTE_SPANS
        ):
            raise _input_error(
                f"quotes must contain 1 to {MAX_QUOTE_SPANS} items", "$.quotes"
            )
        for index, item in enumerate(self.quotes):
            problem = _item_problem(item)
            if problem is not None:
                raise _input_error(problem, f"$.quotes[{index}]")


def _rejected(
    request_id: str, message: str, path: str, detail: str | None = None
) -> ToolFailure:
    logger.warning(
        "[WEB_SNAPSHOT] request_id=%s operation=sign_quotes code=INPUT_INVALID path=%s — %s",
        request_id,
        path,
        message,
    )
    return _input_error(message, path, detail)


# Extracted pages carry non-breaking spaces, soft hyphens and zero-width
# marks the model cannot see, so a retyped quote is matched with those
# characters folded away and signed over the original span.
INVISIBLE = {"\u00ad", "\u200b", "\u200c", "\u200d", "\u2060", "\ufeff"}


def _folded(text: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    origins: list[int] = []
    for index, char in enumerate(text):
        if char in INVISIBLE:
            continue
        if char.isspace():
            if chars and chars[-1] == " ":
                continue
            char = " "
        chars.append(char)
        origins.append(index)
    return "".join(chars), origins


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    start = text.find(quote)
    if start >= 0:
        return start, start + len(quote)
    folded_quote = _folded(quote)[0].strip()
    if not folded_quote:
        return None
    folded_text, origins = _folded(text)
    position = folded_text.find(folded_quote)
    if position < 0:
        return None
    return origins[position], origins[position + len(folded_quote) - 1] + 1


def _resolved_spans(
    quotes: list[dict], text: str, request_id: str
) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for index, item in enumerate(quotes):
        path = f"$.quotes[{index}]"
        if "quote" in item:
            span = find_quote(text, item["quote"])
            if span is None:
                raise _rejected(
                    request_id,
                    "quote was not found verbatim in the source text",
                    path,
                    "copy the quote exactly as read_web_snapshot returned it, "
                    "or give start and end instead",
                )
            start, end = span
        else:
            start, end = item["start"], item["end"]
            if end > len(text):
                raise _rejected(
                    request_id,
                    f"end is past the source text, which has {len(text)} characters",
                    path,
                )
        if len(text[start:end].strip()) < MIN_QUOTE_CHARS:
            raise _rejected(
                request_id,
                f"a quote must hold at least {MIN_QUOTE_CHARS} characters "
                "besides surrounding whitespace",
                path,
            )
        if (start, end) in spans:
            raise _rejected(request_id, "quotes must not repeat a span", path)
        spans.append((start, end))
    return spans


async def sign_snapshot_quotes_impl(
    request: SignQuotesRequest,
    object_client: httpx.AsyncClient,
    *,
    bundle_receipt_key: str | bytes,
    request_id: str,
    max_bundle_bytes: int = MAX_SNAPSHOT_BUNDLE_BYTES,
    timeout_seconds: float = 120,
) -> dict:
    sources = await load_saved_sources(
        object_client,
        request.bundle_url,
        request.expected_bundle_sha256,
        request.bundle_receipt,
        bundle_receipt_key=bundle_receipt_key,
        max_bundle_bytes=max_bundle_bytes,
        request_id=request_id,
        timeout_seconds=timeout_seconds,
        max_sources=MAX_SNAPSHOT_SOURCES,
        tag="WEB_SNAPSHOT",
        operation="sign_quotes",
    )
    source = sources.get(request.source_id)
    if source is None:
        raise _rejected(
            request_id, "source_id does not exist in saved bundle", "$.source_id"
        )
    text = source["text"]
    signed = [
        {
            "start": start,
            "end": end,
            "quote": text[start:end],
            "quote_receipt": issue_quote_receipt(
                source_id=request.source_id,
                text=text,
                start=start,
                end=end,
                quote=text[start:end],
                signing_key=bundle_receipt_key,
            ),
        }
        for start, end in _resolved_spans(request.quotes, text, request_id)
    ]
    logger.info(
        "[WEB_SNAPSHOT] request_id=%s operation=sign_quotes source=%s quote_count=%d — signed",
        request_id,
        request.source_id[:12],
        len(signed),
    )
    return {
        "status": "ok",
        "request_id": request_id,
        "source_id": request.source_id,
        "bundle_sha256": request.expected_bundle_sha256,
        "quotes": signed,
    }
