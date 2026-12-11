from app.core.chiefs import not_chief
from app.core.scope import as_scope
from app.core.search import LIKE_ESCAPE, contains_pattern
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    BusinessUnit, CostCentre, Country, Department, Division, Employee, EmployeeAssignment,
    EmployeeCapacity, EmployeeCompensation, EmploymentRecord, LegalEntity, PositionOccupant, WorkLocation,
)
from app.schemas.employee import AssignmentInput, EmployeeCreate
from app.services.effective_dating_service import (
    add_version, as_at_clause, close_open_version, get_as_at, history,
)


class DomainError(ValueError):
    """Business-rule violation -> HTTP 422."""


class NotFound(LookupError):
    pass


def _by_code(session: Session, model, code: str, label: str):
    row = session.scalars(select(model).where(model.code == code, model.is_active.is_(True))).first()
    if row is None:
        raise DomainError(f"Unknown or inactive {label}: {code}")
    return row


def _employee_pk(session: Session, employee_id: str | None, label: str) -> uuid.UUID | None:
    if employee_id is None:
        return None
    pk = session.scalar(select(Employee.id).where(Employee.employee_id == employee_id))
    if pk is None:
        raise DomainError(f"Unknown {label}: {employee_id}")
    return pk


def _usual(session: Session, column, where) -> uuid.UUID | None:
    """The person most employees in this part of the organisation currently report to through `column`."""
    return session.execute(
        select(column).where(EmployeeAssignment.effective_to.is_(None), column.is_not(None), where)
        .group_by(column).order_by(func.count().desc(), column).limit(1)).scalar()


def _reporting_line(session: Session, bu, div, dep, manager, slt, exco):
    """Everyone reports upwards: employee -> manager -> SLT member (division) -> ExCo member (business unit) -> CEO.
    Whatever the caller leaves out is filled from how the rest of that department, division and unit report."""
    A = EmployeeAssignment
    exco = exco or _usual(session, A.exco_pk, A.business_unit_id == bu.id)
    slt = slt or _usual(session, A.slt_member_pk, A.department_id == dep.id) or _usual(session, A.slt_member_pk, A.division_id == div.id)
    return manager or slt or exco, slt, exco


def resolve_assignment(session: Session, a: AssignmentInput) -> dict[str, Any]:
    bu = _by_code(session, BusinessUnit, a.business_unit, "business unit")
    div = _by_code(session, Division, a.division, "division")
    dep = _by_code(session, Department, a.department, "department")
    if div.business_unit_id != bu.id:
        raise DomainError("Division does not belong to the business unit")
    if dep.division_id != div.id:
        raise DomainError("Department does not belong to the division")
    entity = _by_code(session, LegalEntity, a.legal_entity, "legal entity")
    country = _by_code(session, Country, a.country, "country")
    loc = _by_code(session, WorkLocation, a.work_location, "work location")
    if entity.country_id != country.id:
        raise DomainError("Legal entity is not in the employing country")
    manager, slt, exco = _reporting_line(
        session, bu, div, dep, _employee_pk(session, a.manager_employee_id, "manager"),
        _employee_pk(session, a.slt_member_employee_id, "SLT member"), _employee_pk(session, a.exco_employee_id, "ExCo member"))
    return {
        "business_unit_id": bu.id, "division_id": div.id, "department_id": dep.id,
        "legal_entity_id": entity.id, "country_id": country.id, "work_location_id": loc.id,
        "cost_centre_id": _by_code(session, CostCentre, a.cost_centre, "cost centre").id,
        "job_title": a.job_title, "grade": a.grade, "position_id": a.position_id,
        "manager_pk": manager, "slt_member_pk": slt, "exco_pk": exco,
    }


def get_employee(session: Session, employee_id: str) -> Employee:
    emp = session.scalars(select(Employee).where(Employee.employee_id == employee_id)).first()
    if emp is None:
        raise NotFound(employee_id)
    return emp


def create_employee(session: Session, data: EmployeeCreate) -> Employee:
    if session.scalar(select(Employee.id).where(Employee.employee_id == data.employee_id)):
        raise DomainError(f"Employee ID already exists: {data.employee_id}")
    values = resolve_assignment(session, data.assignment)
    emp = Employee(employee_id=data.employee_id)
    session.add(emp)
    session.flush()
    session.add(EmploymentRecord(
        employee_pk=emp.id, start_date=data.start_date,
        continuous_service_date=data.continuous_service_date or data.start_date,
        contract_type=data.contract_type, working_pattern=data.working_pattern,
        lifecycle_status="starter" if data.start_date > date.today() else "active",
    ))
    session.add(EmployeeAssignment(employee_pk=emp.id, effective_from=data.start_date, **values))
    session.add(EmployeeCapacity(employee_pk=emp.id, effective_from=data.start_date, fte=data.fte))
    if data.compensation:
        session.add(EmployeeCompensation(
            employee_pk=emp.id, effective_from=data.start_date,
            base_salary=data.compensation.base_salary, currency_code=data.compensation.currency_code,
        ))
    session.flush()
    return emp


def change_assignment(session, emp: Employee, effective_from: date, a: AssignmentInput, reason):
    return add_version(session, EmployeeAssignment, "employee_pk", emp.id,
                       resolve_assignment(session, a), effective_from, reason)


def change_capacity(session, emp: Employee, effective_from: date, fte: Decimal, reason):
    return add_version(session, EmployeeCapacity, "employee_pk", emp.id, {"fte": fte},
                       effective_from, reason)


def change_compensation(session, emp: Employee, effective_from: date, base_salary, currency, reason):
    return add_version(session, EmployeeCompensation, "employee_pk", emp.id,
                       {"base_salary": base_salary, "currency_code": currency}, effective_from, reason)


def set_notice(session: Session, emp: Employee, expected_leave_date: date) -> EmploymentRecord:
    rec = _employment(session, emp)
    if rec.lifecycle_status == "leaver":
        raise DomainError("Employee has already left")
    rec.lifecycle_status = "notice"
    rec.expected_leave_date = expected_leave_date
    return rec


def set_leaver(session: Session, emp: Employee, last_day: date) -> EmploymentRecord:
    rec = _employment(session, emp)
    if rec.lifecycle_status == "leaver":
        raise DomainError("Employee has already left")
    if last_day < rec.start_date:
        raise DomainError("Last working date precedes start date")
    rec.lifecycle_status = "leaver"
    rec.actual_last_working_date = last_day
    end = last_day + timedelta(days=1)  # exclusive end: last day is still covered
    for model in (EmployeeAssignment, EmployeeCapacity, EmployeeCompensation, PositionOccupant):
        close_open_version(session, model, "employee_pk", emp.id, end)  # leaving vacates the seat
    return rec


def _employment(session: Session, emp: Employee) -> EmploymentRecord:
    return session.scalars(select(EmploymentRecord).where(EmploymentRecord.employee_pk == emp.id)).one()


class _Lookup:
    """Per-request code resolver to avoid repeated queries."""

    def __init__(self, session: Session):
        self.session, self.cache = session, {}

    def code(self, model, pk):
        if pk is None:
            return None
        key = (model, pk)
        if key not in self.cache:
            self.cache[key] = self.session.get(model, pk).code
        return self.cache[key]


def view(session: Session, emp: Employee, as_at: date, *, include_comp: bool,
         lookup: _Lookup | None = None) -> dict[str, Any] | None:
    lk = lookup or _Lookup(session)
    a = get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, as_at)
    if a is None:
        return None  # not employed at that date
    rec = _employment(session, emp)
    cap = get_as_at(session, EmployeeCapacity, "employee_pk", emp.id, as_at)
    out: dict[str, Any] = {
        "employee_id": emp.employee_id, "as_at": as_at.isoformat(),
        "start_date": rec.start_date, "continuous_service_date": rec.continuous_service_date,
        "lifecycle_status": rec.lifecycle_status, "contract_type": rec.contract_type,
        "working_pattern": rec.working_pattern, "expected_leave_date": rec.expected_leave_date,
        "actual_last_working_date": rec.actual_last_working_date,
        "fte": str(cap.fte) if cap else None,
        "business_unit": lk.code(BusinessUnit, a.business_unit_id),
        "division": lk.code(Division, a.division_id),
        "department": lk.code(Department, a.department_id),
        "legal_entity": lk.code(LegalEntity, a.legal_entity_id),
        "country": lk.code(Country, a.country_id),
        "work_location": lk.code(WorkLocation, a.work_location_id),
        "cost_centre": lk.code(CostCentre, a.cost_centre_id),
        "job_title": a.job_title, "grade": a.grade, "position_id": a.position_id,
        "manager_id": _eid(session, a.manager_pk),
        "slt_member_id": _eid(session, a.slt_member_pk),
        "exco_id": _eid(session, a.exco_pk),
    }
    if include_comp:
        c = get_as_at(session, EmployeeCompensation, "employee_pk", emp.id, as_at)
        out["salary"] = (
            {"base_salary": str(c.base_salary), "currency_code": c.currency_code,
             "salary_effective_date": c.effective_from} if c else None
        )
    return out


def _eid(session: Session, pk) -> str | None:
    return session.scalar(select(Employee.employee_id).where(Employee.id == pk)) if pk else None


def team_under(session: Session, leader_id: str, as_at: date) -> set[uuid.UUID]:
    """Everyone who reports to the leader as at the date: directly or through the manager chain, or by being
    assigned to them as SLT member / ExCo lead."""
    leader = get_employee(session, leader_id)
    rows = session.execute(select(EmployeeAssignment.employee_pk, EmployeeAssignment.manager_pk,
                                  EmployeeAssignment.slt_member_pk, EmployeeAssignment.exco_pk)
                           .where(as_at_clause(EmployeeAssignment, as_at))).all()
    children: dict[uuid.UUID, list[uuid.UUID]] = {}
    seeds = []
    for emp_pk, mgr, slt, exco in rows:
        if leader.id in (mgr, slt, exco):
            seeds.append(emp_pk)
        if mgr:
            children.setdefault(mgr, []).append(emp_pk)
    team: set[uuid.UUID] = set()
    stack = seeds
    while stack:
        pk = stack.pop()
        if pk in team or pk == leader.id:
            continue
        team.add(pk)
        stack.extend(children.get(pk, []))
    return team


def list_views(session: Session, as_at: date, *, include_comp: bool, scope_bu_ids, scoped: bool,
               q: str | None, limit: int | None, offset: int, team_of: str | None = None,
               conds: list[Any] | None = None) -> tuple[int, list[dict[str, Any]]]:
    """``conds``: extra conditions on the as-at assignment (e.g. organisation filters), applied in the query.
    ``limit`` None returns everyone (for aggregates that need every row)."""
    stmt = (select(Employee).join(EmployeeAssignment, EmployeeAssignment.employee_pk == Employee.id)
            .where(as_at_clause(EmployeeAssignment, as_at), not_chief(), *(conds or [])))
    if scoped:
        stmt = stmt.where(as_scope(scope_bu_ids).clause(EmployeeAssignment.business_unit_id, EmployeeAssignment.division_id,
            EmployeeAssignment.legal_entity_id))
    if team_of:
        stmt = stmt.where(Employee.id.in_(team_under(session, team_of, as_at) or [uuid.uuid4()]))
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(or_(Employee.employee_id.ilike(like, escape=LIKE_ESCAPE),
                              EmployeeAssignment.job_title.ilike(like, escape=LIKE_ESCAPE)))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    emps = session.scalars(stmt.order_by(Employee.employee_id).limit(limit).offset(offset))
    lk = _Lookup(session)
    return total, [v for e in emps if (v := view(session, e, as_at, include_comp=include_comp, lookup=lk))]


def history_rows(session: Session, emp: Employee, *, include_comp: bool) -> dict[str, list[dict]]:
    def ser(rows, fields):
        return [{"effective_from": r.effective_from, "effective_to": r.effective_to,
                 "change_reason": r.change_reason, **{f: (str(v) if isinstance(v := getattr(r, f), Decimal) else v) for f in fields}} for r in rows]

    out = {
        "assignments": ser(history(session, EmployeeAssignment, "employee_pk", emp.id),
                           ["job_title", "grade", "position_id"]),
        "capacity": ser(history(session, EmployeeCapacity, "employee_pk", emp.id), ["fte"]),
    }
    if include_comp:
        out["compensation"] = ser(history(session, EmployeeCompensation, "employee_pk", emp.id),
                                  ["base_salary", "currency_code"])
    return out


def get_assignment_bu(session: Session, emp: Employee, as_at: date):
    a = get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, as_at)
    return a.business_unit_id if a else None


def get_assignment_unit(session: Session, emp: Employee, as_at: date):
    """(business unit, division, legal entity) ids on the date, the triple a ``Scope`` is checked against."""
    a = get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, as_at)
    return (a.business_unit_id, a.division_id, a.legal_entity_id) if a else None
