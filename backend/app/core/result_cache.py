"""Small in-process cache for expensive read-only reports (executive dashboard, scorecard).

Any change flushed to the database bumps a generation counter, so a cached report is never served after the data changed;
entries also expire after TTL_SECONDS as a safety net. Valid for the single-process deployment (one uvicorn worker).
"""
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

TTL_SECONDS = 300
MAX_ENTRIES = 200
_generation = 0
_store: dict[Any, tuple[int, float, Any]] = {}


@event.listens_for(Session, "after_flush")
def _data_changed(*_args: Any) -> None:
    global _generation
    _generation += 1


def cached(key: Any, compute: Callable[[], Any]) -> Any:
    now = time.monotonic()
    hit = _store.get(key)
    if hit and hit[0] == _generation and now - hit[1] < TTL_SECONDS:
        return hit[2]
    gen = _generation
    value = compute()
    if len(_store) >= MAX_ENTRIES:
        _store.clear()
    _store[key] = (gen, now, value)
    return value


def clear() -> None:
    _store.clear()
