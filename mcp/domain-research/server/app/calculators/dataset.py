from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

from ..collection.query import query_rows
from ..config import Settings
from ..errors import ToolFailure
from .dataset_sql import (
    COUNT_BY_TYPE_SQL,
    QUOTE_CHARS,
    SKIP_SCAN_SQL,
    THRESHOLD_SQL,
    row_params,
    row_sql,
)
from .formula import Formula, FormulaError, evaluate
from .spec import ASSUMPTION, CalculatorInput, CalculatorSpec

logger = logging.getLogger(__name__)

ROW_LIMIT = 200
SAMPLE_ROWS = 20
SENSITIVITY_POINTS = 25
SKIP_SCAN_ROWS = 20_000


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _usable(row: dict[str, Any]) -> dict[str, Any] | None:
    value = _numeric(json.loads(row["value_json"]))
    if value is None:
        return None
    return {
        "observation_id": row["observation_id"],
        "value": value,
        "unit": row["unit"] or None,
        "conditions": json.loads(row["conditions_json"]),
        "subject_node_id": row["subject_node_id"],
        "subject_type_id": row["subject_type_id"],
        "subject_label": row["subject_label"] or row["subject_node_id"],
        "source_id": row["source_id"],
        "fragment_id": row["fragment_id"],
        "locator": row["locator"],
        "quote": row["quote"],
    }


def _required_condition_keys(item: CalculatorInput) -> list[str]:
    return sorted(
        key for key, rule in item.binding.condition_filters.items() if rule.required
    )


def _unit_matches(row_unit: str | None, item_unit: str | None) -> bool:
    if item_unit is None:
        return not row_unit
    return row_unit == item_unit


def _classify_skip(
    row: dict[str, Any], item: CalculatorInput, condition_keys: list[str]
) -> str | None:
    if _numeric(json.loads(row["value_json"])) is None:
        return "non_numeric"
    if not _unit_matches(row["unit"], item.unit):
        return "unit"
    conditions = json.loads(row["conditions_json"])
    if any(conditions.get(key) is None for key in condition_keys):
        return "conditions"
    return None


def _skip_counts(
    path: Path, item: CalculatorInput, condition_keys: list[str], settings: Settings
) -> dict[str, Any]:
    """complete is False when the counts do not cover the whole type: a scan
    hit its budget or the row cap. A failed type count leaves total None."""
    skipped: dict[str, Any] = {
        "non_numeric": 0,
        "unit": 0,
        "conditions": 0,
        "scanned": 0,
        "total": 0,
        "complete": True,
    }
    try:
        counted = query_rows(
            path,
            COUNT_BY_TYPE_SQL,
            [item.binding.observation_type],
            1,
            settings.sqlite_operation_budget,
            settings.sqlite_max_value_bytes,
        )
        skipped["total"] = counted.rows[0]["total"]
    except ToolFailure as exc:
        logger.warning(
            "[CALCULATOR] input=%s type=%s code=%s — count scan aborted, counts partial",
            item.id,
            item.binding.observation_type,
            exc.code,
        )
        return {**skipped, "total": None, "complete": False}
    try:
        scan = query_rows(
            path,
            SKIP_SCAN_SQL,
            [item.binding.observation_type],
            SKIP_SCAN_ROWS,
            settings.calculator_scan_budget,
            settings.sqlite_max_value_bytes,
        )
    except ToolFailure as exc:
        logger.warning(
            "[CALCULATOR] input=%s type=%s code=%s — skip scan aborted, counts partial",
            item.id,
            item.binding.observation_type,
            exc.code,
        )
        return {**skipped, "complete": False}
    for row in scan.rows:
        skipped["scanned"] += 1
        category = _classify_skip(row, item, condition_keys)
        if category is not None:
            skipped[category] += 1
    if scan.truncated:
        logger.warning(
            "[CALCULATOR] input=%s type=%s scanned=%d total=%d — "
            "skip scan truncated, counts partial",
            item.id,
            item.binding.observation_type,
            skipped["scanned"],
            skipped["total"],
        )
        skipped["complete"] = False
    return skipped


def _rows(path: Path, item: CalculatorInput, settings: Settings) -> dict[str, Any]:
    limit = min(settings.max_query_rows, ROW_LIMIT)
    condition_keys = _required_condition_keys(item)
    result = query_rows(
        path,
        row_sql(condition_keys),
        row_params(
            QUOTE_CHARS, item.binding.observation_type, item.unit, condition_keys
        ),
        limit,
        settings.sqlite_operation_budget,
        settings.sqlite_max_value_bytes,
    )
    skipped = _skip_counts(path, item, condition_keys, settings)
    rows = [usable for row in result.rows if (usable := _usable(row)) is not None]
    if not rows:
        summary = ", ".join(f"{key}={count}" for key, count in skipped.items())
        raise ToolFailure(
            "CALCULATOR_BINDING_EMPTY",
            f"No usable observations for input {item.id} (skipped {summary})",
        )
    return {
        "rows": rows,
        "row_count": len(rows),
        "truncated": result.truncated,
        "skipped": skipped,
    }


def _check_thresholds(path: Path, spec: CalculatorSpec, settings: Settings) -> None:
    for threshold in spec.thresholds:
        if threshold.source == ASSUMPTION:
            continue
        found = query_rows(
            path,
            THRESHOLD_SQL,
            [threshold.source],
            1,
            settings.sqlite_operation_budget,
            settings.sqlite_max_value_bytes,
        )
        if not found.rows:
            raise ToolFailure(
                "CALCULATOR_THRESHOLD_UNKNOWN",
                f"Threshold source {threshold.source} is not an observation",
            )


def materialize(path: Path, spec: CalculatorSpec, settings: Settings) -> dict[str, Any]:
    _check_thresholds(path, spec, settings)
    return {item.id: _rows(path, item, settings) for item in spec.collection_inputs()}


def _evaluate(
    formula: Formula,
    spec: CalculatorSpec,
    values: dict[str, float],
    picks: dict[str, str],
    varied: dict[str, float] | None = None,
) -> dict[str, float]:
    try:
        return {spec.outputs[0].id: evaluate(formula, values)}
    except FormulaError as exc:
        named = ", ".join(f"{key}={value}" for key, value in sorted(picks.items()))
        if varied:
            lead = ", ".join(f"{key}={value}" for key, value in sorted(varied.items()))
            raise ToolFailure(exc.code, f"{exc} for {lead} ({named})") from None
        raise ToolFailure(exc.code, f"{exc} for {named}") from None


def samples(
    formula: Formula, spec: CalculatorSpec, inputs: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    defaults = {item.id: float(item.default) for item in spec.user_inputs()}
    first = {item.id: inputs[item.id]["rows"][0] for item in spec.collection_inputs()}
    seen: set[tuple[tuple[str, str], ...]] = set()
    result: list[dict[str, Any]] = []
    for varied in spec.collection_inputs():
        for row in inputs[varied.id]["rows"][:SAMPLE_ROWS]:
            picked = {key: (row if key == varied.id else first[key]) for key in first}
            picks = {key: chosen["observation_id"] for key, chosen in picked.items()}
            signature = tuple(sorted(picks.items()))
            if signature in seen:
                continue
            seen.add(signature)
            values = {
                **defaults,
                **{key: chosen["value"] for key, chosen in picked.items()},
            }
            result.append(
                {
                    "picks": picks,
                    "inputs": values,
                    "outputs": _evaluate(formula, spec, values, picks),
                }
            )
    return result


def _check_user_input_domains(
    formula: Formula, spec: CalculatorSpec, sample: dict[str, Any]
) -> None:
    for user_input in spec.user_inputs():
        for endpoint in (float(user_input.range[0]), float(user_input.range[1])):
            values = {**sample["inputs"], user_input.id: endpoint}
            _evaluate(
                formula, spec, values, sample["picks"], varied={user_input.id: endpoint}
            )


def sensitivity(
    formula: Formula, spec: CalculatorSpec, sample: dict[str, Any]
) -> dict[str, Any] | None:
    user_inputs = spec.user_inputs()
    if not user_inputs:
        return None
    _check_user_input_domains(formula, spec, sample)
    target = user_inputs[0]
    low, high = float(target.range[0]), float(target.range[1])
    points = []
    for index in range(SENSITIVITY_POINTS):
        t = index / (SENSITIVITY_POINTS - 1)
        x = high if index == SENSITIVITY_POINTS - 1 else low * (1 - t) + high * t
        outputs = _evaluate(
            formula,
            spec,
            {**sample["inputs"], target.id: x},
            sample["picks"],
            varied={target.id: x},
        )
        points.append({"x": x, "y": outputs[spec.outputs[0].id]})
    return {"input_id": target.id, "points": points}
