from __future__ import annotations

from typing import Any

QUOTE_CHARS = 400
THRESHOLD_SQL = "SELECT observation_id FROM observations WHERE observation_id = ?"
COUNT_BY_TYPE_SQL = "SELECT COUNT(*) AS total FROM observations WHERE type_id = ?"
SKIP_SCAN_SQL = (
    "SELECT o.value_json, o.unit, o.conditions_json "
    "FROM observations AS o WHERE o.type_id = ?"
)

_NUMERIC_TYPE = "json_type(o.value_json) IN ('integer','real')"
_UNIT_MATCH = "CASE WHEN ? IS NULL THEN COALESCE(o.unit, '') = '' ELSE o.unit IS ? END"
_CONDITION_PRESENT = (
    "EXISTS (SELECT 1 FROM json_each(o.conditions_json) AS c "
    "WHERE c.key = ? AND c.type <> 'null')"
)
_ROW_SELECT = (
    "o.observation_id, o.subject_node_id, o.subject_type_id, "
    "(SELECT j.value FROM json_each(n.properties_json) AS j WHERE j.type = 'text' "
    "ORDER BY j.key LIMIT 1) AS subject_label, "
    "o.value_json, o.unit, o.conditions_json, o.source_id, o.fragment_id, "
    "f.locator, substr(f.text, 1, ?) AS quote"
)
_ROW_FROM = (
    "FROM observations AS o JOIN nodes AS n ON n.node_id = o.subject_node_id "
    "JOIN fragments AS f ON f.fragment_id = o.fragment_id "
    "WHERE o.type_id = ?"
)


def row_sql(condition_keys: list[str]) -> str:
    clauses = "".join(f" AND {_CONDITION_PRESENT}" for _ in condition_keys)
    return (
        f"SELECT {_ROW_SELECT} {_ROW_FROM} AND {_NUMERIC_TYPE} AND {_UNIT_MATCH}"
        f"{clauses} ORDER BY o.observation_id"
    )


def row_params(
    quote_chars: int,
    observation_type: str,
    unit: str | None,
    condition_keys: list[str],
) -> list[Any]:
    return [quote_chars, observation_type, unit, unit, *condition_keys]
