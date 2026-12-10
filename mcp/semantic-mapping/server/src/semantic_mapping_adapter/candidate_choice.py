"""Choice of the reference work for one project work. The only side effect is the chooser call."""

import math
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from .typed_choice import NONE_KEY, TypedChoice

__all__ = ("CHOICE_INSTRUCTIONS", "E_CHOICE_AMBIGUOUS", "E_CHOICE_NONE", "Pick", "choose_candidate")

E_CHOICE_NONE = "E_GRAPH_UNMAPPED"
E_CHOICE_AMBIGUOUS = "E_GRAPH_AMBIGUOUS"

CHOICE_INSTRUCTIONS = (
    "Pick the reference work that is the same construction activity as the project work: the same meaning "
    "and the same unit of measurement. The hierarchy context in the query is only a tie-breaker: use it to choose "
    "between candidates with the same name and unit, but never reject a candidate whose name and unit match because "
    "its category label is not obviously related to that context. If the work name is too vague to tell "
    "or no candidate fits, answer 'none'."
)


class Pick(NamedTuple):
    unit: object | None
    confidence: float
    reject: str | None = None  # diagnostic code when the work stays unmapped


def _option(unit) -> str:
    text = f"{unit.name} | unit: {unit.measurement}"
    return f"{text} | category: {unit.category}" if unit.category else text


def _slices(items: list, per_call: int) -> list[list]:
    total = len(items)
    chunks = math.ceil(total / per_call)
    base, extra = divmod(total, chunks)
    out, start = [], 0
    for index in range(chunks):
        size = base + (1 if index < extra else 0)
        out.append(items[start : start + size])
        start += size
    return out


def choose_candidate(
    name: str,
    measurement: str,
    context: Sequence[str],
    units: Sequence,
    chooser: TypedChoice,
    min_confidence: float,
    per_call: int,
    deadline: float | None = None,
    *,
    max_workers: int = 1,
) -> Pick:
    """Ask the chooser to pick one of `units` or none, at most `per_call` (two or more) at a time.

    With more units than fit one call, balanced chunks of one round compete in the next. The confidence is that of the
    call that decided. "none" gives E_GRAPH_UNMAPPED, a confidence below min_confidence gives E_GRAPH_AMBIGUOUS, a key
    outside the options raises E_GRAPH_CHOICE_FAILED.
    """
    if isinstance(per_call, bool) or not isinstance(per_call, int) or per_call < 2:
        raise ValueError("per_call must be at least 2")
    if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
        raise ValueError("max_workers must be at least 1")
    remaining = list(units)
    if not remaining:
        return Pick(None, 1.0, E_CHOICE_NONE)
    query = f"Project work: {name} (unit: {measurement}). Context: {' > '.join(context)}."
    # Check description uniqueness across the whole unit, not one round: identical labels leave the model guessing.
    label_counts = Counter(_option(unit) for unit in remaining)

    def ask(offered: list) -> tuple[object | None, float]:
        options = {f"c{index}": _option(unit) for index, unit in enumerate(offered, 1)}
        options[NONE_KEY] = "None of the candidates is the same activity"
        result = chooser.choose(query, options, CHOICE_INSTRUCTIONS, deadline=deadline)
        if result.choice not in options:
            raise ValueError("E_GRAPH_CHOICE_FAILED")
        if result.choice == NONE_KEY:
            return None, result.confidence
        return offered[int(result.choice[1:]) - 1], result.confidence

    while True:
        slices = _slices(remaining, per_call)
        if len(slices) > 1 and max_workers > 1:
            with ThreadPoolExecutor(max_workers=min(max_workers, len(slices))) as pool:
                futures = [pool.submit(ask, offered) for offered in slices]
                answers = [future.result() for future in futures]
        else:
            answers = [ask(offered) for offered in slices]
        picked, confidence, none_confidence = [], 0.0, 0.0
        for chosen, score in answers:
            if chosen is None:
                none_confidence = score
            else:
                picked.append(chosen)
                confidence = score
        if not picked:
            return Pick(None, none_confidence, E_CHOICE_NONE)
        if len(picked) == 1:
            winner = picked[0]
            if label_counts[_option(winner)] > 1 or confidence < min_confidence:
                return Pick(None, confidence, E_CHOICE_AMBIGUOUS)
            return Pick(winner, confidence)
        remaining = picked
