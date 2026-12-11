import csv
import io
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.api.deps import Principal, company_wide_only, require
from app.core.database import get_session
from app.core.permissions import Perm
from app.services import reconciliation_service as svc

router = APIRouter(prefix="/reconciliation", tags=["reconciliation"], dependencies=[Depends(company_wide_only)])
_PERIOD = Query(..., pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$", description="YYYY-MM")
_TOL = Query(Decimal(0), ge=0, le=1000, description="Allowed difference as % of the HR amount")


_TEXT = ("severity", "code", "employee_id", "field", "currency", "message")


def _safe(v) -> str:
    v = "" if v is None else str(v)
    return "'" + v if v.startswith(("=", "+", "-", "@", "\t", "\r")) else v


def _run(session: Session, period: str, tol: Decimal) -> dict:
    d = date(int(period[:4]), int(period[5:]), 1)
    return svc.reconcile(session, d, tol)


@router.get("")
def report(period: str = _PERIOD, tolerance_pct: Decimal = _TOL, session: Session = Depends(get_session),
           _p: Principal = Depends(require(Perm.RECONCILE_VIEW))):
    return _run(session, period, tolerance_pct)


@router.get("/issues.csv", response_class=PlainTextResponse)
def issues_csv(period: str = _PERIOD, tolerance_pct: Decimal = _TOL, session: Session = Depends(get_session),
               _p: Principal = Depends(require(Perm.RECONCILE_VIEW))):
    if not period:
        raise HTTPException(422, "period required")
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["severity", "code", "employee_id", "field", "currency", "hr_value", "finance_value", "variance", "message"]
    w.writerow(cols)
    for i in _run(session, period, tolerance_pct)["issues"]:
        # Neutralise spreadsheet formula injection from echoed values (employee ids come from uploaded files).
        w.writerow([_safe(i[c]) if c in _TEXT else (i[c] or "") for c in cols])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")
