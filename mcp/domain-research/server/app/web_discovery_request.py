from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from .errors import ToolFailure, input_failure
from .models import (
    DomainFilters,
    SearchDate,
    SearchQuery,
    SourceIdentifier,
    WebSearchRequest,
)
from .query_plan import PlannedQuery, QueryPlan, SeedQuery, seed_queries
from .time_slices import time_windows

MAX_DISCOVERY_CANDIDATES = 400
MAX_SEED_TERMS = 30
MAX_DISCOVERY_ROUNDS = 3
PLAN_MAX_RESULTS = 20
MAX_REQUESTED_AT_CHARS = 64


def _none_as_empty(value: object) -> object:
    return [] if value is None else value


def parse_timestamp(value: str) -> datetime:
    try:
        return datetime.fromisoformat(
            value[:-1] + "+00:00" if value.endswith("Z") else value
        )
    except ValueError:
        raise ValueError("requested_at must be an ISO 8601 timestamp") from None


def _iso_timestamp(value: str) -> str:
    parse_timestamp(value)
    return value


CandidateCount = Annotated[int, Field(ge=1, le=MAX_DISCOVERY_CANDIDATES, strict=True)]
RoundNumber = Annotated[int, Field(ge=1, le=MAX_DISCOVERY_ROUNDS, strict=True)]
OptionalDomains = Annotated[DomainFilters, BeforeValidator(_none_as_empty)]
ExcludedSourceIds = Annotated[
    list[SourceIdentifier],
    Field(max_length=MAX_DISCOVERY_CANDIDATES),
    BeforeValidator(_none_as_empty),
]
SeedTerms = Annotated[
    list[SearchQuery],
    Field(max_length=MAX_SEED_TERMS),
    BeforeValidator(_none_as_empty),
]
RequestedAt = Annotated[
    str,
    StringConstraints(max_length=MAX_REQUESTED_AT_CHARS),
    AfterValidator(_iso_timestamp),
]


def _input_error(message: str, path: str) -> ToolFailure:
    return ToolFailure("INPUT_INVALID", message, path=path)


def _folded(domains: Iterable[str]) -> list[str]:
    return [domain.casefold() for domain in domains]


class DiscoveryRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, validate_by_name=True, validate_by_alias=True
    )

    plan: QueryPlan = Field(alias="query_plan")
    start_date: SearchDate | None = None
    end_date: SearchDate | None = None
    include_domains: OptionalDomains = Field(default_factory=list)
    exclude_domains: OptionalDomains = Field(default_factory=list)
    max_candidates: CandidateCount = MAX_DISCOVERY_CANDIDATES
    exclude_source_ids: ExcludedSourceIds = Field(default_factory=list)
    seed_terms: SeedTerms = Field(default_factory=list)
    requested_at: RequestedAt | None = None
    round: RoundNumber = 1

    @model_validator(mode="after")
    def period_is_ordered(self) -> DiscoveryRequest:
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise _input_error("start_date must not be after end_date", "$.start_date")
        return self

    @model_validator(mode="after")
    def seed_terms_fit_the_round(self) -> DiscoveryRequest:
        if self.round == 1 and self.seed_terms:
            raise _input_error(
                "seed_terms are searched only in a round after the first",
                "$.seed_terms",
            )
        if self.round > 1 and not self.seed_terms:
            raise _input_error(
                "a round after the first searches only its seed_terms; send at least one",
                "$.seed_terms",
            )
        return self

    @model_validator(mode="after")
    def domain_filters_agree(self) -> DiscoveryRequest:
        excluded = _folded(self.exclude_domains)
        if len(set(excluded)) != len(excluded):
            raise _input_error(
                "exclude_domains must not contain duplicates", "$.exclude_domains"
            )
        lists = [("$.include_domains", self.include_domains)] + [
            (f"$.query_plan.queries[{index}].include_domains", query.include_domains)
            for index, query in enumerate(self.plan.queries)
        ]
        for path, domains in lists:
            folded = _folded(domains)
            if len(set(folded)) != len(folded):
                raise _input_error("include_domains must not contain duplicates", path)
            overlap = sorted(set(folded) & set(excluded))
            if overlap:
                raise _input_error(
                    f"include_domains and exclude_domains share {', '.join(overlap)}",
                    path,
                )
        return self

    def query_domains(self, index: int) -> list[str]:
        return list(self.plan.queries[index].include_domains or self.include_domains)


def discovery_request(arguments: dict) -> DiscoveryRequest:
    try:
        return DiscoveryRequest.model_validate(arguments)
    except ValidationError as error:
        raise input_failure(error) from None


@dataclass(frozen=True)
class PlannedSearch:
    query_id: str
    slice_index: int
    request: WebSearchRequest

    def request_id(self, discovery_id: str) -> str:
        return f"{discovery_id}.{self.query_id}.{self.slice_index}"


def _search(
    request: DiscoveryRequest,
    query: PlannedQuery | SeedQuery,
    window: tuple[SearchDate | None, SearchDate | None],
    include_domains: list[str],
    path: str,
) -> WebSearchRequest:
    try:
        return WebSearchRequest(
            query=query.text,
            topic=query.topic,
            start_date=window[0],
            end_date=window[1],
            include_domains=include_domains,
            exclude_domains=list(request.exclude_domains),
            search_depth=query.search_depth,
            max_results=PLAN_MAX_RESULTS,
        )
    except ValidationError:
        raise _input_error(
            f"Planned query {query.id} cannot be sent to the provider", path
        ) from None


def planned_searches(request: DiscoveryRequest) -> list[PlannedSearch]:
    """Round 1 searches the plan's queries; a later round searches only its
    seed queries, since the plan's rows were already screened in round 1."""
    if request.round > 1:
        return _seed_searches(request)
    windows = time_windows(
        request.start_date, request.end_date, request.plan.time_slices
    )
    searches = []
    for index, query in enumerate(request.plan.queries):
        for slice_index, window in enumerate(windows):
            search = _search(
                request,
                query,
                window,
                request.query_domains(index),
                f"$.query_plan.queries[{index}]",
            )
            searches.append(PlannedSearch(query.id, slice_index, search))
    return searches


def _seed_searches(request: DiscoveryRequest) -> list[PlannedSearch]:
    whole_period = (request.start_date, request.end_date)
    return [
        PlannedSearch(
            seed.id,
            0,
            _search(
                request,
                seed,
                whole_period,
                list(request.include_domains),
                f"$.seed_terms[{index}]",
            ),
        )
        for index, seed in enumerate(seed_queries(request.plan, request.seed_terms))
    ]
