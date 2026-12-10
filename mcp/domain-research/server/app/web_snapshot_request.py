from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, timedelta
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
    ValidationError,
    field_validator,
)

from .discovery_receipts import verify_discovery_receipt, verify_stats_receipt
from .errors import ToolFailure, json_path
from .http_io import validate_signed_url
from .search_evidence import verify_search_evidence
from .web_discovery_request import (
    MAX_DISCOVERY_ROUNDS,
    MAX_REQUESTED_AT_CHARS,
    parse_timestamp,
)
from .web_source_normalization import is_utf8
from .web_source_receipts import valid_bundle_sha256

MAX_SNAPSHOT_SOURCES = 160
MAX_QUERY_CHARS = 400
_SEARCH_FIELDS = ("request_id", "source_id", "url", "published_date", "search_receipt")
_EVIDENCE_FIELDS = {*_SEARCH_FIELDS, "matched_query_ids", "discovery_receipt"}


def _input_error(message: str, path: str | None = None) -> ToolFailure:
    return ToolFailure("INPUT_INVALID", message, path=path)


class DiscoveryRound(BaseModel):
    """A later round whose plan gained seed queries names the plan its stats
    receipt signs in plan_sha256; without it the snapshot's plan hash is used.
    The first round always runs the snapshot's plan."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    stats: dict
    stats_receipt: str
    plan_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = (
        None
    )


class BaseBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    bundle_url: str
    expected_bundle_sha256: Annotated[
        str, StringConstraints(pattern=r"^[0-9a-fA-F]{64}$")
    ]
    bundle_receipt: Annotated[
        str, StringConstraints(pattern=r"^v1\.[A-Za-z0-9_-]{43}$")
    ]

    @field_validator("expected_bundle_sha256")
    @classmethod
    def _lower_case(cls, value: str) -> str:
        return value.lower()


def _parse(model: type[BaseModel], value: object, path: str) -> BaseModel:
    if isinstance(value, model):
        return value
    if not isinstance(value, dict):
        raise _input_error(f"{path[2:]} must be an object", path)
    try:
        return model.model_validate(value)
    except ValidationError as error:
        first = error.errors(include_url=False)[0]
        raise _input_error(first["msg"], path + json_path(first["loc"])[1:]) from None


def _parse_base_bundle(value: object) -> BaseBundle | None:
    if value is None:
        return None
    base = _parse(BaseBundle, value, "$.base_bundle")
    try:
        validate_signed_url(base.bundle_url)
    except ToolFailure as failure:
        raise ToolFailure(
            "INPUT_INVALID",
            failure.public_message,
            path="$.base_bundle.bundle_url",
            detail=failure.code,
        ) from None
    return base


@dataclass(frozen=True)
class SnapshotRequest:
    search_evidence: list[dict]
    upload_url: str
    query: str
    query_plan_sha256: str
    extract_depth: Literal["basic", "advanced"] = "advanced"
    discovery_rounds: list | None = None
    requested_at: str | None = None
    base_bundle: BaseBundle | dict | None = None
    rounds: tuple[DiscoveryRound, ...] = field(init=False, default=())
    requested_at_utc: str | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.search_evidence, list)
            or len(self.search_evidence) > MAX_SNAPSHOT_SOURCES
        ):
            raise _input_error(
                f"search_evidence must contain between 0 and {MAX_SNAPSHOT_SOURCES} items"
            )
        if not is_utf8(self.query) or not 1 <= len(self.query) <= MAX_QUERY_CHARS:
            raise _input_error("query must be between 1 and 400 characters")
        if not valid_bundle_sha256(self.query_plan_sha256):
            raise _input_error("query_plan_sha256 must be 64 hex characters")
        rounds = self._rounds()
        object.__setattr__(
            self,
            "rounds",
            tuple(
                (
                    item.model_copy(update={"plan_sha256": self.query_plan_sha256})
                    if item.plan_sha256 is None
                    else item
                )
                for item in rounds
            ),
        )
        self._check_requested_at()
        if self.extract_depth not in {"basic", "advanced"}:
            raise _input_error("extract_depth is invalid")
        validate_signed_url(self.upload_url)
        object.__setattr__(self, "base_bundle", _parse_base_bundle(self.base_bundle))

    def _check_requested_at(self) -> None:
        if self.requested_at is None:
            raise _input_error(
                "requested_at is required with discovery_rounds", "$.requested_at"
            )
        normalised = _utc_timestamp(self.requested_at)
        if normalised is None:
            raise _input_error(
                "requested_at must be an ISO 8601 timestamp with a UTC offset "
                "(Z or +00:00)",
                "$.requested_at",
            )
        object.__setattr__(self, "requested_at_utc", normalised)

    def _rounds(self) -> list[DiscoveryRound]:
        if (
            not isinstance(self.discovery_rounds, list)
            or not 1 <= len(self.discovery_rounds) <= MAX_DISCOVERY_ROUNDS
        ):
            raise _input_error(
                f"discovery_rounds must be a list of 1 to {MAX_DISCOVERY_ROUNDS} rounds",
                "$.discovery_rounds",
            )
        rounds = [
            _parse(DiscoveryRound, value, f"$.discovery_rounds[{index}]")
            for index, value in enumerate(self.discovery_rounds)
        ]
        if rounds[0].plan_sha256 not in (None, self.query_plan_sha256):
            raise _input_error(
                "discovery_rounds[0].plan_sha256 must equal query_plan_sha256",
                "$.discovery_rounds[0].plan_sha256",
            )
        seen: set[str] = set()
        for index, item in enumerate(rounds):
            if item.request_id in seen:
                raise _input_error(
                    f"discovery_rounds[{index}].request_id repeats an earlier round",
                    f"$.discovery_rounds[{index}].request_id",
                )
            seen.add(item.request_id)
        return rounds


def _utc_timestamp(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > MAX_REQUESTED_AT_CHARS:
        return None
    try:
        moment = parse_timestamp(value)
    except ValueError:
        return None
    if moment.utcoffset() != timedelta(0):
        return None
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _verify_rounds(request: SnapshotRequest, signing_key: str | bytes) -> None:
    for index, item in enumerate(request.rounds):
        try:
            verify_stats_receipt(
                item.request_id,
                item.plan_sha256,
                item.stats,
                item.stats_receipt,
                signing_key,
            )
        except ToolFailure as failure:
            raise _input_error(
                f"discovery_rounds[{index}].stats_receipt does not sign its "
                "request_id, stats and plan hash",
                f"$.discovery_rounds[{index}].stats_receipt",
            ) from failure


def verify_snapshot_evidence(
    request: SnapshotRequest, signing_key: str | bytes
) -> dict[str, dict]:
    _verify_rounds(request, signing_key)
    round_ids = {item.request_id for item in request.rounds}
    indexed: dict[str, dict] = {}
    for index, value in enumerate(request.search_evidence):
        path = f"search_evidence[{index}]"
        if not isinstance(value, dict) or set(value) != _EVIDENCE_FIELDS:
            raise _input_error(
                f"{path} must be an object with exactly the fields "
                + ", ".join(sorted(_EVIDENCE_FIELDS)),
                f"$.{path}",
            )
        try:
            item = verify_search_evidence(
                {key: value[key] for key in _SEARCH_FIELDS}, signing_key
            )
        except ToolFailure:
            raise _input_error(
                f"{path}.search_receipt does not sign its request_id, source_id, "
                "url and published_date",
                f"$.{path}.search_receipt",
            ) from None
        if item["request_id"] not in round_ids:
            raise _input_error(
                f"{path}.request_id names no discovery round of this snapshot",
                f"$.{path}.request_id",
            )
        verify_discovery_receipt(value, signing_key, path)
        if item["source_id"] in indexed:
            raise _input_error(
                f"{path}.source_id repeats an earlier item", f"$.{path}.source_id"
            )
        indexed[item["source_id"]] = {
            **item,
            "matched_query_ids": sorted(value["matched_query_ids"]),
        }
    return indexed
