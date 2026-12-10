from __future__ import annotations

from typing import Annotated, TypeVar

from pydantic import BaseModel, Field, ValidationError, model_validator

from ..errors import ToolFailure, json_path
from ..models import SourceIdentifier
from ..query_plan import QueryPlan
from .cards import PublicationCard, require_unique_cards
from .receipted_quotes import QuoteOffset, QuoteReceipt, QuoteText
from .validation import (
    AdoptionStage,
    CompanyName,
    CompanyRole,
    DateAssessment,
    NewsBrief,
    NewsCritique,
    NewsDecisions,
    NewsEvent,
    NewsModel,
    PublicationDecision,
    excerpt,
    require_unique_ids,
)

MAX_RESEARCH_PUBLICATIONS = 160
MAX_RESEARCH_EVENTS = 100
Model = TypeVar("Model", bound=BaseModel)


def _absent(value: object) -> bool:
    return value is None


class ReceiptedQuote(NewsModel):
    """A signed quote is the raw saved slice, so it may start or end with
    whitespace; only an unsigned quote must be a trimmed excerpt."""

    quote: QuoteText
    start: QuoteOffset | None = Field(default=None, exclude_if=_absent)
    end: QuoteOffset | None = Field(default=None, exclude_if=_absent)
    quote_receipt: QuoteReceipt | None = Field(default=None, exclude_if=_absent)

    @model_validator(mode="after")
    def receipt_is_whole(self) -> ReceiptedQuote:
        given = {
            self.start is not None,
            self.end is not None,
            self.quote_receipt is not None,
        }
        if given == {True, False}:
            raise ValueError("start, end and quote_receipt must be given together")
        if self.quote_receipt is None:
            excerpt(self.quote)
        return self


class ResearchPublicationEvidence(ReceiptedQuote):
    source_id: SourceIdentifier | None = Field(default=None, exclude_if=_absent)


class ResearchEventEvidence(ReceiptedQuote):
    source_id: SourceIdentifier


class ResearchCompanyMention(ResearchEventEvidence):
    name: CompanyName
    role: CompanyRole


class ResearchAdoptionEvidence(ResearchEventEvidence):
    stage: AdoptionStage


class ResearchPublicationDecision(PublicationDecision):
    evidence: list[ResearchPublicationEvidence] = Field(max_length=20)


class ResearchNewsEvent(NewsEvent):
    evidence: list[ResearchEventEvidence] = Field(min_length=1, max_length=20)
    companies: list[ResearchCompanyMention] = Field(default_factory=list, max_length=20)
    adoption: ResearchAdoptionEvidence | None = None


class NewsResearchBrief(NewsBrief):
    query_plan: QueryPlan


class NewsResearchDecisions(NewsDecisions):
    publications: list[ResearchPublicationDecision] = Field(
        max_length=MAX_RESEARCH_PUBLICATIONS
    )
    events: list[ResearchNewsEvent] = Field(max_length=MAX_RESEARCH_EVENTS)
    cards: list[PublicationCard] = Field(
        default_factory=list, max_length=MAX_RESEARCH_PUBLICATIONS
    )


class NewsResearchCritique(NewsCritique):
    reviewed_events: list[ResearchNewsEvent] = Field(
        default_factory=list, max_length=MAX_RESEARCH_EVENTS
    )
    date_assessments: list[DateAssessment] = Field(
        default_factory=list, max_length=MAX_RESEARCH_PUBLICATIONS
    )


class ScreeningCounts(NewsModel):
    selected: Annotated[int, Field(ge=0)]
    rejected: Annotated[int, Field(ge=0)]


def _parsed(argument: str, model: type[Model], value: object) -> Model:
    try:
        return model.model_validate(value)
    except ValidationError as error:
        first = error.errors(include_url=False)[0]
        raise ToolFailure(
            "NEWS_SCHEMA_INVALID",
            first["msg"],
            path=json_path((argument, *first["loc"])),
        ) from None


def validate_news_research_inputs(
    brief: object,
    decisions: object,
    critique: object,
    screening: object = None,
) -> tuple[
    NewsResearchBrief,
    NewsResearchDecisions,
    NewsResearchCritique,
    ScreeningCounts | None,
]:
    parsed_brief = _parsed("brief", NewsResearchBrief, brief)
    parsed_decisions = _parsed("decisions", NewsResearchDecisions, decisions)
    parsed_critique = _parsed("critique", NewsResearchCritique, critique)
    parsed_screening = (
        None if screening is None else _parsed("screening", ScreeningCounts, screening)
    )
    require_unique_ids(parsed_decisions, parsed_critique)
    require_unique_cards(parsed_decisions.cards)
    return parsed_brief, parsed_decisions, parsed_critique, parsed_screening
