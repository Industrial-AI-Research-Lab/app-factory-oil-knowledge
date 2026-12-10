"""Canonical JSON bytes and strict JSON parsing shared by every artifact writer.

Artifacts are identified by the SHA-256 of their bytes, so one encoder keeps
the index metadata, ontology, fact batch, collection and query result forms
byte-compatible with each other and with what was uploaded before."""

from __future__ import annotations

import json
import math
from typing import Any


def canonical_json(value: Any, *, ensure_ascii: bool = False) -> str:
    return json.dumps(
        value,
        ensure_ascii=ensure_ascii,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_json_bytes(value: Any, *, ensure_ascii: bool = False) -> bytes:
    return canonical_json(value, ensure_ascii=ensure_ascii).encode("utf-8")


def finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(text)
    return number


def _reject_constant(text: str) -> None:
    raise ValueError(text)


def strict_json_loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant, parse_float=finite_float)
