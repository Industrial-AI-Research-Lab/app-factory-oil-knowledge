
from concurrent.futures import ThreadPoolExecutor
import logging
import time

from .candidate_choice import choose_candidate
from .config import RuntimeSettings
from .graph_models import (
    E_GRAPH_AMBIGUOUS,
    E_GRAPH_MAPPING_FAILED,
    E_GRAPH_UNMAPPED,
    GraphDiagnostic,
    GraphMappingRequest,
    HierarchyNodeInput,
    MappedWorkEntry,
)
from .graph_validation import ancestor_chain
from .reference_catalog import ReferenceCatalog, ReferenceWork
from .typed_choice import TypedChoice

logger = logging.getLogger(__name__)
# Failing this many works in a row is an outage, not a property of those works: fail the project (retryable)
# instead of leaving dozens of "unmapped" works that a retry would map.
CHOICE_FAILURE_LIMIT = 3
CHOICE_UNAVAILABLE = "typed choice was unavailable for this work"
CHOICE_OUT_OF_TIME = "typed choice time budget of the project ran out before this work"
NO_REFERENCE_IN_UNIT = "the normative catalog has no work in this unit"
CHOICE_MESSAGES = {
    E_GRAPH_UNMAPPED: "typed choice found no matching reference work",
    E_GRAPH_AMBIGUOUS: "typed choice confidence below threshold",
}


def map_works(
    request: GraphMappingRequest,
    settings: RuntimeSettings,
    catalog: ReferenceCatalog,
    node_by_id: dict[str, HierarchyNodeInput],
    chooser: TypedChoice,
    *,
    deadline: float | None = None,
) -> tuple[list[MappedWorkEntry], list[GraphDiagnostic], dict[str, ReferenceWork]]:
    """One typed choice per work among the reference works of its unit.

    A work the chooser rejects, or whose choice failed or came after the deadline, stays unmapped.
    `CHOICE_FAILURE_LIMIT` failures in a row, or running out of time with failures and zero mapped works,
    ends the mapping with E_GRAPH_MAPPING_FAILED.
    """
    mapped, diagnostics, standards = [], [], {}
    failed_in_a_row = failed = out_of_time = no_reference = 0
    if deadline is None:
        deadline = time.monotonic() + settings.jev_total_seconds
    concurrency = max(1, int(getattr(settings, "jev_concurrency", 1)))

    def leave_unmapped(work, code, message, confidence=None):
        mapped.append(MappedWorkEntry(work_id=work.id, confidence=confidence))
        diagnostics.append(GraphDiagnostic(code=code, work_id=work.id, message=message))

    def call_one(work, units, context, workers):
        try:
            pick = choose_candidate(
                work.name,
                work.measurement,
                context,
                units,
                chooser,
                settings.jev_min_confidence,
                settings.jev_options_per_call,
                deadline,
                max_workers=workers,
            )
            return pick, None
        except Exception as exc:  # noqa: BLE001
            return None, exc

    def record_outcome(work, pick, exc):
        nonlocal failed, failed_in_a_row, out_of_time, healthy
        if exc is not None:
            if time.monotonic() >= deadline:
                # The budget ended during this call: the project ran out of time, Jev did not fail.
                out_of_time += 1
                leave_unmapped(work, E_GRAPH_UNMAPPED, CHOICE_OUT_OF_TIME)
                return
            failed += 1
            failed_in_a_row += 1
            healthy = False
            logger.warning(
                "[SEMANTIC_MCP][MAPPING] scope=works error_type=%s in_a_row=%d -- typed choice failed",
                type(exc).__name__,
                failed_in_a_row,
            )
            if failed_in_a_row >= CHOICE_FAILURE_LIMIT:
                raise RuntimeError(E_GRAPH_MAPPING_FAILED) from None
            leave_unmapped(work, E_GRAPH_UNMAPPED, CHOICE_UNAVAILABLE)
            return
        failed_in_a_row = 0
        healthy = True
        if pick.reject is not None:
            leave_unmapped(work, pick.reject, CHOICE_MESSAGES[pick.reject], pick.confidence)
            return
        standards[work.id] = pick.unit
        mapped.append(
            MappedWorkEntry(
                work_id=work.id,
                standard_code=pick.unit.code,
                standard_name=pick.unit.name,
                standard_measurement=pick.unit.measurement,
                standard_category=pick.unit.category,
                confidence=pick.confidence,
            )
        )

    works = list(request.works)
    pos, total = 0, len(works)
    # First candidate work runs alone as a canary so a dead gateway trips at CHOICE_FAILURE_LIMIT without a burst.
    healthy = False
    pool = ThreadPoolExecutor(max_workers=concurrency) if concurrency > 1 else None
    try:
        while pos < total:
            work = works[pos]
            units = catalog.in_unit(work.measurement)
            if not units:
                no_reference += 1
                leave_unmapped(work, E_GRAPH_UNMAPPED, NO_REFERENCE_IN_UNIT)
                pos += 1
                continue
            if time.monotonic() >= deadline:
                out_of_time += 1
                leave_unmapped(work, E_GRAPH_UNMAPPED, CHOICE_OUT_OF_TIME)
                pos += 1
                continue
            if pool is None or not healthy or failed_in_a_row > 0:
                context = [node.name for node in ancestor_chain(work, node_by_id)]
                pick, exc = call_one(work, units, context, concurrency)
                record_outcome(work, pick, exc)
                pos += 1
                continue
            window, scheduled = [], 0
            while pos < total and scheduled < concurrency and time.monotonic() < deadline:
                item = works[pos]
                pos += 1
                item_units = catalog.in_unit(item.measurement)
                if not item_units:
                    window.append((item, None))
                else:
                    item_context = [node.name for node in ancestor_chain(item, node_by_id)]
                    window.append((item, (item_units, item_context)))
                    scheduled += 1
            workers_per_work = max(1, concurrency // max(scheduled, 1))
            submitted = [
                (item, None if spec is None else pool.submit(call_one, item, spec[0], spec[1], workers_per_work))
                for item, spec in window
            ]
            outcomes = [(item, None if future is None else future.result()) for item, future in submitted]
            for item, outcome in outcomes:
                if outcome is None:
                    no_reference += 1
                    leave_unmapped(item, E_GRAPH_UNMAPPED, NO_REFERENCE_IN_UNIT)
                else:
                    record_outcome(item, outcome[0], outcome[1])
    finally:
        if pool is not None:
            pool.shutdown(wait=True)
    if no_reference:
        logger.warning(
            "[SEMANTIC_MCP][MAPPING] scope=works no_reference=%d -- the catalog has no work in the unit", no_reference
        )
    if failed or out_of_time:
        logger.warning(
            "[SEMANTIC_MCP][MAPPING] scope=works choice_failed=%d out_of_time=%d -- works left unmapped",
            failed,
            out_of_time,
        )
    if out_of_time and failed and not standards:
        raise RuntimeError(E_GRAPH_MAPPING_FAILED)
    return mapped, diagnostics, standards
