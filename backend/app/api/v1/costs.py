import uuid
from app.core.chiefs import not_chief
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.scope import as_scope
from app.api.deps import Principal, not_entity_scoped, correlation_id, require
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import Country, Employee, EmployeeAssignment, EmploymentRecord, LegalEntity
from app.models.cost import STATUTORY, CostRule, EmployeeBonusActual, EmployeeCostComponent
from app.schemas.cost import BonusActualInput, CostComponentInput, CostRuleInput
from app.services import cost_calculation_service as calc
from app.services import employee_service as emp_svc
from app.services.effective_dating_service import EffectiveDatingError, add_version, as_at_clause, history
from app.services.fx_conversion_service import FxError

router = APIRouter(prefix="/costs", tags=["costs"])


def _guard(fn):
    try:
        return fn()
    except emp_svc.NotFound:
        raise HTTPException(404, "Not found") from None
    except (emp_svc.DomainError, FxError, EffectiveDatingError) as exc:
        raise HTTPException(422, str(exc)) from None


def _audit(session, p, request, action, oid, after=None, reason=None, otype="cost"):
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action=action, object_type=otype,
                 object_id=oid, after=after, reason=reason, correlation_id=correlation_id(request))


def allowed_currencies(session: Session) -> list[str]:
    ccys = set(session.scalars(select(Country.currency_code)))
    return sorted(ccys | {"USD"})


def _check_currency(session: Session, ccy: str) -> str:
    if ccy not in allowed_currencies(session):
        raise HTTPException(422, f"Reporting currency must be USD or a configured country currency: {allowed_currencies(session)}")
    return ccy


@router.get("/reporting-currencies")
def reporting_currencies(session: Session = Depends(get_session), _p: Principal = Depends(require(Perm.ORG_VIEW))):
    return {"default": "USD", "allowed": allowed_currencies(session)}


@router.post("/rules", status_code=201)
def create_rule(body: CostRuleInput, request: Request, session: Session = Depends(get_session),
                p: Principal = Depends(require(Perm.COST_RULE_EDIT))):
    country = session.scalars(select(Country).where(Country.code == body.country)).first()
    if country is None:
        raise HTTPException(422, f"Unknown country: {body.country}")
    if body.entity and not session.scalars(select(LegalEntity).where(
            LegalEntity.code == body.entity, LegalEntity.country_id == country.id)).first():
        raise HTTPException(422, f"Unknown legal entity in {body.country}: {body.entity}")
    scope = f"{body.country}/{body.entity}" if body.entity else body.country
    key = f"{scope}|{body.component}"
    version = len(history(session, CostRule, "rule_key", key)) + 1
    values = {"country_code": body.country, "entity_code": body.entity, "component": body.component,
              "method": body.method, "rate": body.rate, "cap": body.cap, "threshold": body.threshold,
              "fixed_amount": body.fixed_amount, "currency_code": body.currency_code,
              "fte_prorated": body.fte_prorated, "rule_version": version, "created_by": p.user.id}
    rule = _guard(lambda: add_version(session, CostRule, "rule_key", key, values, body.effective_from, body.reason))
    _audit(session, p, request, "create", f"{key} v{version}", body.model_dump(mode="json"), body.reason, "cost_rule")
    return {"id": str(rule.id), "rule_key": key, "rule_version": version, "validated": False}


@router.get("/rules", dependencies=[Depends(not_entity_scoped)])  # company-wide rates: not for entity-scoped logins
def list_rules(country: str | None = None, session: Session = Depends(get_session),
               _p: Principal = Depends(require(Perm.COMPENSATION_VIEW))):
    stmt = select(CostRule).order_by(CostRule.rule_key, CostRule.effective_from)
    if country:
        stmt = stmt.where(CostRule.country_code == country)
    return [{"id": str(r.id), "rule_key": r.rule_key, "rule_version": r.rule_version, "method": r.method,
             "rate": str(r.rate) if r.rate is not None else None, "effective_from": r.effective_from,
             "effective_to": r.effective_to, "validated": r.validated_by is not None} for r in session.scalars(stmt)]


@router.post("/rules/{rule_id}/validate")
def validate_rule(rule_id: str, request: Request, session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.COST_RULE_VALIDATE))):
    import uuid
    from datetime import UTC, datetime

    try:
        rule = session.get(CostRule, uuid.UUID(rule_id))
    except ValueError:
        rule = None
    if rule is None:
        raise HTTPException(404, "Rule not found")
    if rule.created_by == p.user.id:
        raise HTTPException(422, "Segregation of duties: the author of a rule cannot validate it")
    rule.validated_by, rule.validated_at = p.user.id, datetime.now(UTC)
    _audit(session, p, request, "validate", f"{rule.rule_key} v{rule.rule_version}", otype="cost_rule")
    return {"rule_key": rule.rule_key, "rule_version": rule.rule_version, "validated": True}


@router.post("/employees/{employee_id}/components", status_code=201)
def set_component(employee_id: str, body: CostComponentInput, request: Request,
                  session: Session = Depends(get_session), p: Principal = Depends(require(Perm.COST_COMPONENT_EDIT))):
    emp = _guard(lambda: emp_svc.get_employee(session, employee_id))
    if (body.is_override or body.component in STATUTORY) and not p.can(Perm.COST_OVERRIDE):
        raise HTTPException(403, "Overriding a rule or setting a statutory component needs cost:override")
    if body.component in STATUTORY and not body.is_override:
        raise HTTPException(422, "Statutory components are rule-driven; set is_override with a reason to override")
    values = {"employee_pk": emp.id, "component": body.component, "amount": body.amount,
              "currency_code": body.currency_code, "fte_prorated": body.fte_prorated,
              "is_override": body.is_override, "set_by": p.user.id}
    _guard(lambda: add_version(session, EmployeeCostComponent, "component_key", f"{emp.id}|{body.component}",
                               values, body.effective_from, body.reason))
    _audit(session, p, request, "override" if body.is_override else "set_component", employee_id,
           {**body.model_dump(mode="json")}, body.reason, "employee_cost")
    return {"employee_id": employee_id, "component": body.component, "effective_from": body.effective_from}


@router.post("/employees/{employee_id}/bonus-actuals", status_code=201)
def record_bonus(employee_id: str, body: BonusActualInput, request: Request,
                 session: Session = Depends(get_session), p: Principal = Depends(require(Perm.COST_COMPONENT_EDIT))):
    emp = _guard(lambda: emp_svc.get_employee(session, employee_id))
    period = body.period.replace(day=1)
    if session.scalar(select(EmployeeBonusActual.id).where(EmployeeBonusActual.employee_pk == emp.id,
                                                            EmployeeBonusActual.period == period)):
        raise HTTPException(409, "Actual bonus already recorded for that period")
    session.add(EmployeeBonusActual(employee_pk=emp.id, period=period, amount=body.amount,
                                    currency_code=body.currency_code))
    _audit(session, p, request, "bonus_actual", employee_id, body.model_dump(mode="json"), otype="employee_cost")
    return {"employee_id": employee_id, "period": period, "amount": str(body.amount)}


@router.get("/employees/{employee_id}")
def employee_cost(employee_id: str, as_at: date | None = None, currency: str | None = Query(None, max_length=3),
                  report_type: str = "staff_cost", session: Session = Depends(get_session),
                  p: Principal = Depends(require(Perm.COMPENSATION_VIEW))):
    emp = _guard(lambda: emp_svc.get_employee(session, employee_id))
    if p.is_scoped and emp_svc.get_assignment_unit(session, emp, as_at or date.today()) not in p.scope_bu_ids:
        raise HTTPException(404, "Not found")  # do not reveal out-of-scope existence
    ccy = _check_currency(session, currency) if currency else None
    out = calc.jsonable(_guard(lambda: calc.calculate(session, emp, as_at or date.today(), ccy, report_type)))
    actuals = session.scalars(select(EmployeeBonusActual).where(EmployeeBonusActual.employee_pk == emp.id)
                              .order_by(EmployeeBonusActual.period))
    out["bonus_actuals"] = [{"period": a.period, "amount": str(a.amount), "currency_code": a.currency_code}
                            for a in actuals]  # reported separately from target bonus
    return out


@router.get("/summary")
def summary(as_at: date | None = None, group_by: str = Query("business_unit", pattern="^(business_unit|division|department|country|legal_entity|cost_centre)$"),
            currency: str = "USD", report_type: str = "staff_cost", session: Session = Depends(get_session),
            p: Principal = Depends(require(Perm.COMPENSATION_VIEW))):
    when = as_at or date.today()
    ccy = _check_currency(session, currency)
    emps = session.scalars(select(Employee).join(EmployeeAssignment, EmployeeAssignment.employee_pk == Employee.id)
                           .where(as_at_clause(EmployeeAssignment, when), not_chief(),
                                  as_scope(p.scope_bu_ids).clause(EmployeeAssignment.business_unit_id,
                                                                  EmployeeAssignment.division_id,
            EmployeeAssignment.legal_entity_id)
                                  if p.is_scoped else sa.true()).order_by(Employee.employee_id))
    groups: dict[str, dict] = {}
    skipped, warnings = [], []
    ctx = calc.CalcContext(session)  # one shared context: rules and lookups are loaded once, not per employee
    for e in emps:
        try:
            c = calc.calculate(session, e, when, ccy, report_type, ctx)
        except FxError as exc:
            raise HTTPException(422, str(exc)) from None  # a missing FX rate must not silently drop cost
        except emp_svc.DomainError as exc:
            skipped.append({"employee_id": e.employee_id, "reason": str(exc)})
            continue
        view = emp_svc.view(session, e, when, include_comp=False)
        g = groups.setdefault(view[group_by], {"group": view[group_by], "headcount": 0, "fte": Decimal(0),
                                               "total_actual_cost": Decimal(0), "total_fte_cost": Decimal(0),
                                               "original_by_currency": {}})
        g["headcount"] += 1
        g["fte"] += Decimal(c["fte"])
        g["total_actual_cost"] += c.get("total_actual_cost_reporting", c["total_actual_cost"])
        g["total_fte_cost"] += c.get("total_fte_cost_reporting", c["total_fte_cost"])
        orig = g["original_by_currency"]
        orig[c["payroll_currency"]] = orig.get(c["payroll_currency"], Decimal(0)) + c["total_actual_cost"]
        warnings += [f"{e.employee_id}: {w}" for w in c["warnings"]]
    rows = calc.jsonable({"groups": sorted(groups.values(), key=lambda x: str(x["group"]))})["groups"]
    return {"as_at": when.isoformat(), "reporting_currency": ccy, "group_by": group_by, "groups": rows,
            "grand_total_actual_cost": str(sum((Decimal(r["total_actual_cost"]) for r in rows), Decimal(0))),
            "skipped": skipped, "warnings": warnings}
