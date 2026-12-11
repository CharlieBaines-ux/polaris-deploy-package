from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, get_current_principal
from app.api.v1 import report_builders as rb
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.services import report_export as exp

router = APIRouter(prefix="/reports", tags=["reports"])
FORMATS = {"csv": ("text/csv; charset=utf-8", "csv"),
           "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
           "pdf": ("application/pdf", "pdf")}
MAX_VALUE = 100


def _allowed(p: Principal) -> list[rb.Report]:
    return [r for r in rb.CATALOGUE if all(p.can(x) for x in r.perms)]


def _date(q: dict[str, str], name: str, default: date) -> date:
    try:
        return date.fromisoformat(q[name]) if q.get(name) else default
    except ValueError:
        raise HTTPException(422, f"{name} must be a date (YYYY-MM-DD)") from None


def _run(key: str, query: dict[str, str], session: Session, p: Principal) -> tuple[rb.Report, dict, dict[str, str]]:
    r = rb.BY_KEY.get(key)
    if r is None or not all(p.can(x) for x in r.perms):
        raise HTTPException(404 if r is None else 403, "Not found" if r is None else "Permission denied")
    defs = {d["name"]: d for d in rb.param_defs(r)}
    q = {k: v for k, v in query.items() if k != "format" and v != ""}
    for k, v in q.items():
        if k not in defs:
            raise HTTPException(422, f"Unknown parameter for this report: {k}")
        if len(v) > MAX_VALUE:
            raise HTTPException(422, f"{k} is too long")
        if defs[k]["options"] and v not in defs[k]["options"]:
            raise HTTPException(422, f"{k} must be one of: {', '.join(defs[k]['options'])}")
    for name, d in defs.items():
        if d["required"] and not q.get(name):
            raise HTTPException(422, f"{name} is required")
    today = date.today()
    as_at = _date(q, "as_at", today)
    start = _date(q, "period_from", date(as_at.year, 1, 1))
    if start > as_at:
        raise HTTPException(422, "period_from must not be after as_at")
    if (as_at - start).days > rb.MAX_PERIOD_DAYS:
        raise HTTPException(422, f"The period must not exceed {rb.MAX_PERIOD_DAYS} days")
    t = r.build(rb.Ctx(session, p, q, as_at, start))
    return r, {"key": r.key, "title": r.title, "as_at": as_at.isoformat(), "params": q, **t}, q


@router.get("")
def catalogue(p: Principal = Depends(get_current_principal)):
    reports = _allowed(p)
    if not reports:
        raise HTTPException(403, "No reports are available to your role")
    return [{"key": r.key, "title": r.title, "description": r.description, "params": rb.param_defs(r),
             "exportable": p.can(Perm.EXPORT)} for r in reports]


@router.get("/{key}")
def run_report(key: str, request: Request, session: Session = Depends(get_session),
               p: Principal = Depends(get_current_principal)):
    return _run(key, dict(request.query_params), session, p)[1]


@router.get("/{key}/export")
def export_report(key: str, request: Request, format: str = "csv", session: Session = Depends(get_session),
                  p: Principal = Depends(get_current_principal)):
    if not p.can(Perm.EXPORT):
        raise HTTPException(403, "Permission denied")
    if format not in FORMATS:
        raise HTTPException(422, f"format must be one of: {', '.join(FORMATS)}")
    r, table, q = _run(key, dict(request.query_params), session, p)
    # The audit trail records who exported which report and how much, never the data itself.
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="export", object_type="report",
                 object_id=key, after={"format": format, "rows": table["total"], "params": q},
                 correlation_id=correlation_id(request), source="api")
    media, ext = FORMATS[format]
    body = {"csv": lambda: exp.to_csv(table).encode("utf-8-sig"), "xlsx": lambda: exp.to_xlsx(table),
            "pdf": lambda: exp.to_pdf(table)}[format]()
    return Response(body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{key}-{table["as_at"]}.{ext}"', "Cache-Control": "no-store"})
