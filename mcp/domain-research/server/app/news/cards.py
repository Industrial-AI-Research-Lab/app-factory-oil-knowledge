from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from ..errors import ToolFailure
from ..models import SourceIdentifier
from ..quote_receipts import MAX_QUOTE_CHARS, MIN_QUOTE_CHARS
from .receipted_quotes import QuoteOffset, QuoteReceipt
from .validation import (
    MAX_TEXT_CHARS,
    Category,
    NewsModel,
    Text,
    trimmed,
    unique_strings,
)

MAX_CARD_QUOTES = 4
MAX_CARD_TERMS = 10
MAX_CARD_DATES = 5
MAX_SUMMARY_CHARS = 700
UNIQUE_ITEMS = {"uniqueItems": True}


def _calendar_date(value: str) -> str:
    # A bare year is a real date in a text ("в 2025 году") and the card
    # only hints at dates; the month and day are checked when given.
    if len(value) > 4:
        date.fromisoformat(value if len(value) == 10 else f"{value}-01")
    return value


def _casefold_unique(values: list[str]) -> list[str]:
    if len({value.casefold() for value in values}) != len(values):
        raise ValueError("terms must be unique ignoring case")
    return values


Summary = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_SUMMARY_CHARS),
    AfterValidator(trimmed),
]
TextDate = Annotated[
    str,
    StringConstraints(pattern=r"^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$"),
    AfterValidator(_calendar_date),
]
Terms = Annotated[
    list[Category],
    Field(max_length=MAX_CARD_TERMS, json_schema_extra=UNIQUE_ITEMS),
    AfterValidator(_casefold_unique),
]


class CardEntities(NewsModel):
    companies: Terms
    products: Terms
    objects: Terms
    technologies: Terms


class EventHint(NewsModel):
    model_config = ConfigDict(
        json_schema_extra={
            "oneOf": [
                {
                    "properties": {
                        "present": {"const": True},
                        "description": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": MAX_TEXT_CHARS,
                        },
                    }
                },
                {
                    "properties": {
                        "present": {"const": False},
                        "description": {"type": "null"},
                    }
                },
            ]
        }
    )

    present: bool
    description: Text | None

    @model_validator(mode="after")
    def description_matches_presence(self) -> EventHint:
        if self.present != (self.description is not None):
            raise ValueError("description is required exactly when present is true")
        return self


class CardQuote(NewsModel):
    start: QuoteOffset
    end: QuoteOffset
    quote: Annotated[
        str, StringConstraints(min_length=MIN_QUOTE_CHARS, max_length=MAX_QUOTE_CHARS)
    ]
    quote_receipt: QuoteReceipt


# The schema cannot say "unique ignoring case" or "a real calendar date", so it
# is looser there than the model; finalize remains the last check.
class PublicationCard(NewsModel):
    source_id: SourceIdentifier
    relevance: Literal["relevant", "marginal", "off_topic"]
    summary: Summary
    keywords: Annotated[
        list[Category],
        Field(min_length=3, max_length=MAX_CARD_TERMS, json_schema_extra=UNIQUE_ITEMS),
        AfterValidator(_casefold_unique),
    ]
    entities: CardEntities
    dates_in_text: list[TextDate] = Field(max_length=MAX_CARD_DATES)
    category_hint: Category | None
    event_hint: EventHint
    quotes: list[CardQuote] = Field(default_factory=list, max_length=MAX_CARD_QUOTES)
    limitations: list[Text] = Field(max_length=20, json_schema_extra=UNIQUE_ITEMS)

    _unique_limitations = field_validator("limitations")(unique_strings)


def require_unique_cards(cards: list[PublicationCard]) -> None:
    seen = set()
    for index, card in enumerate(cards):
        if card.source_id in seen:
            raise ToolFailure(
                "NEWS_ID_DUPLICATE",
                "Each source may have one publication card",
                path=f"$.decisions.cards[{index}].source_id",
            )
        seen.add(card.source_id)


def canonical_cards(cards: list[dict], sources: dict[str, dict]) -> list[dict]:
    """Quotes are left out: signed quotes reach the document as evidence."""
    for index, card in enumerate(cards):
        if card["source_id"] not in sources:
            raise ToolFailure(
                "NEWS_SCHEMA_INVALID",
                "Card cites a source absent from the saved snapshot",
                path=f"$.decisions.cards[{index}].source_id",
            )
    return sorted(
        (
            {key: value for key, value in card.items() if key != "quotes"}
            for card in cards
        ),
        key=lambda card: card["source_id"],
    )
