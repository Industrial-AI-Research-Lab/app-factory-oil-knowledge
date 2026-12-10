
import logging
import os
from functools import lru_cache
from threading import BoundedSemaphore, Lock

logger = logging.getLogger(__name__)
_SLOTS_LOCK = Lock()


@lru_cache(maxsize=1)
def max_concurrent() -> int:
    raw = os.environ.get("WORKS_CSV_MAX_CONCURRENT", "2")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if not 1 <= value <= 8:
        logger.error("[WORKS_CSV][CONFIG] key=WORKS_CSV_MAX_CONCURRENT -- expected integer 1..8")
        raise RuntimeError("WORKS_CSV_MAX_CONCURRENT must be an integer in 1..8")
    return value


@lru_cache(maxsize=1)
def _cached_process_slots() -> BoundedSemaphore:
    return BoundedSemaphore(max_concurrent())


def process_slots() -> BoundedSemaphore:
    # This is distinct from request admission: the supervisor retains a slot
    # during deferred cleanup, even after the caller's request has ended.
    # lru_cache alone permits duplicate construction on concurrent first calls.
    with _SLOTS_LOCK:
        return _cached_process_slots()
