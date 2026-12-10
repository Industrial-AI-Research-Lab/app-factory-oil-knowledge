import math

from ..errors import ToolFailure

_SQLITE_INT64_MIN = -(2**63)
_SQLITE_INT64_MAX = 2**63 - 1


def sql_statement(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or "\x00" in value
        or len(value) > 100_000
    ):
        raise ToolFailure("INPUT_INVALID", "sql must contain one non-empty statement")
    return value


def sql_parameters(value: object) -> list[str | int | float | None]:
    if value is None:
        return []
    if not isinstance(value, list) or any(
        isinstance(item, bool)
        or not isinstance(item, (str, int, float, type(None)))
        or isinstance(item, int)
        and not _SQLITE_INT64_MIN <= item <= _SQLITE_INT64_MAX
        or isinstance(item, float)
        and not math.isfinite(item)
        for item in value
    ):
        raise ToolFailure("INPUT_INVALID", "parameters must contain JSON scalar values")
    return value
