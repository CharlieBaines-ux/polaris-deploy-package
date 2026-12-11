"""Who sees which part of the organisation.

ExCo (and managers) are scoped to whole business units; SLT members are scoped to the divisions they manage, each
inside its business unit. A ``Scope`` holds both. Code that has a division at hand tests ``scope.allows`` or builds a
query with ``scope.clause``; code that only knows a business unit can still test ``bu_id in scope`` and then matches
whole-business-unit scope only, so an SLT member is never widened to a whole business unit by an unconverted check.
"""
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import sqlalchemy as sa

NOBODY = uuid.UUID(int=0)  # matches no row: an empty scope sees nothing


@dataclass(frozen=True)
class Scope:
    bu_ids: frozenset = frozenset()  # whole business units
    division_ids: frozenset = frozenset()  # single divisions (SLT)
    entity_ids: frozenset = frozenset()  # legal entities (local HR, local finance)

    def __bool__(self) -> bool:
        return bool(self.bu_ids or self.division_ids or self.entity_ids)

    def __iter__(self) -> Iterator:  # whole business units only
        return iter(self.bu_ids)

    def __contains__(self, item) -> bool:
        """``(business_unit_id, division_id[, legal_entity_id])`` is checked in full; a bare business unit id matches
        whole-BU scope. A pair with no entity never matches an entity scope (fail closed)."""
        if isinstance(item, tuple):
            return self.allows(*item)
        return item in self.bu_ids

    def allows(self, bu_id, division_id, entity_id=None) -> bool:
        return (bu_id in self.bu_ids or division_id in self.division_ids
                or (entity_id is not None and entity_id in self.entity_ids))

    def clause(self, bu_col, division_col, entity_col=None):
        """A query condition for rows inside the scope. Without ``entity_col`` an entity scope matches nothing."""
        parts = [bu_col.in_(list(self.bu_ids) or [NOBODY]), division_col.in_(list(self.division_ids) or [NOBODY])]
        if entity_col is not None:
            parts.append(entity_col.in_(list(self.entity_ids) or [NOBODY]))
        return sa.or_(*parts)

    def ids(self) -> set:
        """Every id (business unit or division) this scope names, for audit and display."""
        return set(self.bu_ids) | set(self.division_ids)


def as_scope(value) -> Scope:
    """Accept a Scope or a plain collection of business unit ids (callers that only ever deal in whole units)."""
    return value if isinstance(value, Scope) else Scope(bu_ids=frozenset(value or ()))


NO_SCOPE = Scope()
