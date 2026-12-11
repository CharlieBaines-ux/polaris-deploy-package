"""Generic effective-dated versioning. Convention: [effective_from, effective_to) with NULL = open."""
from datetime import date
from typing import Any, TypeVar

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

T = TypeVar("T")


class EffectiveDatingError(ValueError):
    pass


def as_at_clause(model: Any, as_at: date):
    return and_(
        model.effective_from <= as_at,
        or_(model.effective_to.is_(None), model.effective_to > as_at),
    )


def get_as_at(session: Session, model: type[T], key_col: str, key: Any, as_at: date) -> T | None:
    stmt = select(model).where(getattr(model, key_col) == key, as_at_clause(model, as_at))
    return session.scalars(stmt).first()


def history(session: Session, model: type[T], key_col: str, key: Any) -> list[T]:
    stmt = select(model).where(getattr(model, key_col) == key).order_by(model.effective_from)
    return list(session.scalars(stmt))


def add_version(
    session: Session,
    model: type[T],
    key_col: str,
    key: Any,
    values: dict[str, Any],
    effective_from: date,
    reason: str | None = None,
) -> T:
    """Close the open version at ``effective_from`` and insert the new one.

    Rejects changes that would overlap or rewrite existing history; correcting
    closed periods needs an explicit, audited correction process, not this path.
    """
    rows = history(session, model, key_col, key)
    if rows and effective_from <= rows[-1].effective_from:
        raise EffectiveDatingError(
            f"effective_from {effective_from} must be after the latest existing version "
            f"({rows[-1].effective_from}); historical corrections require the correction process"
        )
    if rows:
        last = rows[-1]
        if last.effective_to is not None and last.effective_to > effective_from:
            raise EffectiveDatingError("new version would overlap an existing closed period")
        last.effective_to = effective_from
    new = model(**{key_col: key}, **values, effective_from=effective_from, effective_to=None,
                change_reason=reason)
    session.add(new)
    session.flush()
    return new


def close_open_version(session: Session, model: type[T], key_col: str, key: Any, end: date) -> None:
    rows = history(session, model, key_col, key)
    if rows and rows[-1].effective_to is None and end > rows[-1].effective_from:
        rows[-1].effective_to = end
