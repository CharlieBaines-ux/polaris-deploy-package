"""Organisation design read model (spec 16.3). Read-only.

The structure is the reference hierarchy Group > Business Unit > Division > Department. People, approved positions
and open vacancies sit in a department and roll up through it. A proposal (``org_design_changes``) is applied to an
in-memory copy of this snapshot; live records are never written. Pay (cost) is only computed when the caller may
see compensation, and a missing FX basis makes cost unavailable rather than estimated.
"""
from app.core.chiefs import not_chief
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.scope import as_scope
from app.models import (
    BusinessUnit, Department, Division, Employee, EmployeeAssignment, EmployeeCapacity, Position, PositionOccupant,
    Vacancy,
)
from app.services import cost_calculation_service as calc
from app.services import employee_service as emp_svc
from app.services import position_service as pos_svc
from app.services.effective_dating_service import as_at_clause
from app.services.fx_conversion_service import FxError, money

ZERO = Decimal(0)
LEVELS = ("business_unit", "division", "department")
PARENT_LEVEL = {"division": "business_unit", "department": "division"}
CHILD_LEVEL = {"business_unit": "division", "division": "department"}
LEVEL_MODELS = {"business_unit": BusinessUnit, "division": Division, "department": Department}
GROUP = ("group", "GROUP")
OWNER_CAP = 20  # owners listed per unit, largest first
PEOPLE_CAP = 1000  # people listed in a reporting-lines view; the total is always reported


@dataclass(frozen=True)
class Unit:
    level: str
    code: str
    name: str
    parent_code: str | None
    is_active: bool = True


@dataclass(frozen=True)
class Person:
    employee_id: str
    job_title: str
    grade: str
    department: str
    fte: Decimal
    manager_id: str | None
    slt_member_id: str | None
    exco_id: str | None
    position_ids: tuple[str, ...]  # positions occupied on the date (else the assignment's position)
    cost: Decimal | None = None


@dataclass(frozen=True)
class Seat:
    position_id: str
    department: str
    approved_fte: Decimal
    vacant_fte: Decimal


@dataclass(frozen=True)
class Opening:
    position_id: str
    department: str
    fte: Decimal


@dataclass(frozen=True)
class Snapshot:
    units: dict[tuple[str, str], Unit]
    people: tuple[Person, ...]
    seats: tuple[Seat, ...] | None  # None: caller has no position access
    openings: tuple[Opening, ...] | None  # None: caller has no recruitment access
    titles: dict[str, str] = field(default_factory=dict)  # employee id -> job title, for people the caller may see
    cost: dict[str, Any] = field(default_factory=lambda: {"available": False, "reason": None})
    notes: tuple[str, ...] = ()

    def with_(self, **kw) -> "Snapshot":
        return replace(self, **kw)


# ---------------- loading ----------------
def _units(session: Session, scoped: bool, scope_bu_ids) -> dict[tuple[str, str], Unit]:
    """The units the caller may see: whole business units for ExCo/managers; for an SLT member only their division(s),
    shown inside their business unit (which then holds nothing else)."""
    scope = as_scope(scope_bu_ids)
    bus = {b.id: b for b in session.scalars(select(BusinessUnit))}
    divs = {d.id: d for d in session.scalars(select(Division))
            if not scoped or d.business_unit_id in scope.bu_ids or d.id in scope.division_ids}
    visible_bus = {pk for pk in bus if not scoped or pk in scope.bu_ids} | {d.business_unit_id for d in divs.values()}
    out: dict[tuple[str, str], Unit] = {}
    for pk in visible_bus:
        b = bus[pk]
        out[("business_unit", b.code)] = Unit("business_unit", b.code, b.name, None, b.is_active)
    for d in divs.values():
        out[("division", d.code)] = Unit("division", d.code, d.name, bus[d.business_unit_id].code, d.is_active)
    for dep in session.scalars(select(Department)):
        div = divs.get(dep.division_id)
        if div is not None:
            out[("department", dep.code)] = Unit("department", dep.code, dep.name, div.code, dep.is_active)
    return out


def _cost_of(session: Session, emps, as_at: date, currency: str) -> tuple[dict[str, Decimal], dict[str, Any]]:
    try:
        calc.resolve_policy(session, "staff_cost")  # a rate type is never assumed
    except FxError as exc:
        return {}, {"available": False, "reason": str(exc)}
    ctx, out, skipped = calc.CalcContext(session), {}, 0
    for e in emps:
        try:
            c = calc.calculate(session, e, as_at, currency, "staff_cost", ctx)
        except FxError as exc:
            return {}, {"available": False, "reason": str(exc)}
        except emp_svc.DomainError:
            skipped += 1
            continue
        out[e.employee_id] = c.get("total_actual_cost_reporting", c["total_actual_cost"])
    return out, {"available": True, "reason": None, "currency": currency, "skipped_employees": skipped}


def _occupied(session: Session, as_at: date) -> dict[str, tuple[str, ...]]:
    out: dict[str, list[str]] = {}
    for eid, pid in session.execute(
            select(Employee.employee_id, Position.position_id)
            .join(PositionOccupant, PositionOccupant.employee_pk == Employee.id)
            .join(Position, Position.id == PositionOccupant.position_pk)
            .where(as_at_clause(PositionOccupant, as_at)).order_by(Position.position_id)):
        out.setdefault(eid, []).append(pid)
    return {k: tuple(v) for k, v in out.items()}


def _assignments(session: Session, as_at: date, scoped: bool, scope_bu_ids) -> list[tuple[Employee, Any]]:
    """Each in-scope employee with their as-at assignment, in one query (no per-person lookups)."""
    stmt = (select(Employee, EmployeeAssignment).join(EmployeeAssignment, EmployeeAssignment.employee_pk == Employee.id)
            .where(as_at_clause(EmployeeAssignment, as_at), not_chief()).order_by(Employee.employee_id))
    if scoped:
        stmt = stmt.where(as_scope(scope_bu_ids).clause(EmployeeAssignment.business_unit_id,
                                                        EmployeeAssignment.division_id,
            EmployeeAssignment.legal_entity_id))
    return [(e, a) for e, a in session.execute(stmt)]


def _fte(session: Session, as_at: date, pks: list) -> dict[Any, Decimal]:
    out: dict[Any, Decimal] = {}
    for i in range(0, len(pks), 500):  # bounded IN lists
        out.update(session.execute(select(EmployeeCapacity.employee_pk, EmployeeCapacity.fte).where(
            EmployeeCapacity.employee_pk.in_(pks[i:i + 500]), as_at_clause(EmployeeCapacity, as_at))).all())
    return out


def load(session: Session, as_at: date, *, scoped: bool, scope_bu_ids, see_positions: bool, see_recruitment: bool,
         cost_currency: str | None) -> Snapshot:
    """Everything the caller may see on ``as_at``, attached to departments. ``cost_currency`` None = no pay."""
    units = _units(session, scoped, scope_bu_ids)
    rows = _assignments(session, as_at, scoped, scope_bu_ids)
    costs, cost_status = ({}, {"available": False, "reason": None})
    if cost_currency:
        costs, cost_status = _cost_of(session, [e for e, _ in rows], as_at, cost_currency)
    seated = _occupied(session, as_at)
    fte = _fte(session, as_at, [e.id for e, _ in rows])
    eid = dict(session.execute(select(Employee.id, Employee.employee_id)).all())
    dep_code = dict(session.execute(select(Department.id, Department.code)).all())
    div_code = dict(session.execute(select(Division.id, Division.code)).all())
    people, notes, titles, mismatched = [], [], {}, 0
    for e, a in rows:
        titles[e.employee_id] = a.job_title
        dep = dep_code.get(a.department_id)
        if ("department", dep) not in units:
            continue
        mismatched += units[("department", dep)].parent_code != div_code.get(a.division_id)
        people.append(Person(e.employee_id, a.job_title, a.grade, dep, fte.get(e.id, ZERO),
                             eid.get(a.manager_pk), eid.get(a.slt_member_pk), eid.get(a.exco_pk),
                             seated.get(e.employee_id) or ((a.position_id,) if a.position_id else ()),
                             costs.get(e.employee_id) if cost_status["available"] else None))
    if mismatched:
        notes.append(f"{mismatched} employee(s) have a division on their assignment that differs from their "
                     "department's division in the reference data; they are shown under their department.")
    seats = openings = None
    if see_positions:
        rows = [r for r in pos_svc.list_positions(session, as_at, scoped=scoped, scope_bu_ids=scope_bu_ids,
                                                  status=None, q=None, include_comp=False)
                if r["status"] == "approved" and ("department", r["department"]) in units]
        seats = tuple(Seat(r["position_id"], r["department"], Decimal(r["approved_fte"]), Decimal(r["vacant_fte"]))
                      for r in rows)
        if see_recruitment:
            dept_of = {s.position_id: s.department for s in seats}
            openings = tuple(
                Opening(pid, dept_of[pid], fte) for pid, fte in session.execute(
                    select(Position.position_id, Vacancy.fte).join(Position, Position.id == Vacancy.position_pk)
                    .where(Vacancy.status == "open").order_by(Position.position_id))
                if pid in dept_of)
    return Snapshot(units, tuple(people), seats, openings, titles, cost_status, tuple(notes))


# ---------------- tree ----------------
def _blank() -> dict[str, Any]:
    return {"headcount": 0, "fte": ZERO, "cost": ZERO, "approved_positions": 0, "approved_fte": ZERO,
            "vacant_fte": ZERO, "open_vacancies": 0, "vacancy_fte": ZERO, "slt": Counter(), "exco": Counter()}


def _add(into: dict[str, Any], other: dict[str, Any]) -> None:
    for k, v in other.items():
        into[k] = into[k] + v


def _owners(counter: Counter, titles: dict[str, str]) -> list[dict[str, Any]]:
    top = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:OWNER_CAP]
    return [{"employee_id": eid, "job_title": titles.get(eid), "headcount": n} for eid, n in top]


def _leaf_figures(snap: Snapshot) -> dict[str, dict[str, Any]]:
    by_dep: dict[str, dict[str, Any]] = {}
    for p in snap.people:
        f = by_dep.setdefault(p.department, _blank())
        f["headcount"] += 1
        f["fte"] += p.fte
        f["cost"] += p.cost or ZERO
        if p.slt_member_id:
            f["slt"][p.slt_member_id] += 1
        if p.exco_id:
            f["exco"][p.exco_id] += 1
    for s in snap.seats or ():
        f = by_dep.setdefault(s.department, _blank())
        f["approved_positions"] += 1
        f["approved_fte"] += s.approved_fte
        f["vacant_fte"] += s.vacant_fte
    for o in snap.openings or ():
        f = by_dep.setdefault(o.department, _blank())
        f["open_vacancies"] += 1
        f["vacancy_fte"] += o.fte
    return by_dep


def _node(snap: Snapshot, unit: Unit, figures: dict[str, Any], children: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "level": unit.level, "code": unit.code, "name": unit.name, "parent_code": unit.parent_code,
        "is_active": unit.is_active, "headcount": figures["headcount"], "fte": str(figures["fte"]),
        "slt_owners": _owners(figures["slt"], snap.titles), "exco_owners": _owners(figures["exco"], snap.titles),
        "approved_positions": None, "approved_fte": None, "vacant_fte": None,
        "open_vacancies": None, "vacancy_fte": None, "children": children,
    }
    if snap.seats is not None:
        out.update(approved_positions=figures["approved_positions"], approved_fte=str(figures["approved_fte"]),
                   vacant_fte=str(figures["vacant_fte"]))
    if snap.openings is not None:
        out.update(open_vacancies=figures["open_vacancies"], vacancy_fte=str(figures["vacancy_fte"]))
    if snap.cost["available"]:
        out["cost"] = str(money(figures["cost"]))
    return out


def tree(snap: Snapshot) -> dict[str, Any]:
    leaves = _leaf_figures(snap)
    kids: dict[tuple[str, str | None], list[Unit]] = {}
    for u in snap.units.values():
        kids.setdefault((u.level, u.parent_code), []).append(u)

    def build(unit: Unit) -> tuple[dict[str, Any], dict[str, Any]]:
        figures = _blank()
        if unit.level == "department":
            _add(figures, leaves.get(unit.code, _blank()))
        children = []
        child_level = CHILD_LEVEL.get(unit.level)
        for child in sorted(kids.get((child_level, unit.code), []), key=lambda u: u.code) if child_level else []:
            node, f = build(child)
            _add(figures, f)
            children.append(node)
        return _node(snap, unit, figures, children), figures

    def visible(node: dict[str, Any]) -> bool:  # deactivated units are shown only while something sits in them
        return node["is_active"] or node["headcount"] > 0 or bool(node["approved_positions"]) or bool(node["children"])

    def prune(node: dict[str, Any]) -> dict[str, Any]:
        kept = [p for p in (prune(c) for c in node["children"]) if visible(p)]
        return {**node, "children": kept}

    figures, children = _blank(), []
    for bu in sorted(kids.get(("business_unit", None), []), key=lambda u: u.code):
        node, f = build(bu)
        _add(figures, f)
        children.append(node)
    root = _node(snap, Unit("group", GROUP[1], "Group", None), figures, children)
    return prune(root)


def flatten(node: dict[str, Any]) -> list[dict[str, Any]]:
    out = [{k: v for k, v in node.items() if k != "children"}]
    for c in node["children"]:
        out.extend(flatten(c))
    return out


def structure(snap: Snapshot, as_at: date) -> dict[str, Any]:
    cost = snap.cost
    return {"as_at": as_at.isoformat(), "tree": tree(snap), "cost_available": bool(cost["available"]),
            "cost_unavailable_reason": cost.get("reason"), "currency": cost.get("currency"),
            "cost_skipped_employees": cost.get("skipped_employees", 0), "notes": list(snap.notes)}


# ---------------- reporting lines ----------------
def departments_under(snap: Snapshot, level: str, code: str) -> set[str]:
    if level == "department":
        return {code}
    out: set[str] = set()
    for u in snap.units.values():
        if u.parent_code == code and u.level == CHILD_LEVEL[level]:
            out |= departments_under(snap, u.level, u.code)
    return out


def reporting_lines(snap: Snapshot, level: str, code: str) -> dict[str, Any]:
    deps = departments_under(snap, level, code)
    people = sorted((p for p in snap.people if p.department in deps), key=lambda p: p.employee_id)
    ids = {p.employee_id for p in people}
    reports = Counter(p.manager_id for p in people if p.manager_id in ids)
    rows = [{"employee_id": p.employee_id, "job_title": p.job_title, "grade": p.grade, "fte": str(p.fte),
             "department": p.department, "manager_id": p.manager_id,
             "manager_in_unit": p.manager_id in ids, "direct_reports": reports.get(p.employee_id, 0)}
            for p in people]
    unit = snap.units[(level, code)]
    return {"level": level, "code": code, "name": unit.name, "total": len(rows), "people": rows[:PEOPLE_CAP],
            "truncated": len(rows) > PEOPLE_CAP,
            "roots": [r["employee_id"] for r in rows if not r["manager_in_unit"]][:PEOPLE_CAP]}
