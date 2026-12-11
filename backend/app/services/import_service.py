"""Controlled import centre: parse -> validate (all rows, no writes) -> confirm -> atomic commit."""
import csv
import io
from datetime import date, datetime
from typing import Any, Callable

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.models import Employee, EmployeeAssignment, Position
from app.schemas.employee import EmployeeCreate
from app.schemas.finance import LineInput
from app.schemas.position import PositionCreate
from app.services import approval_workflow_service as wf
from app.services import employee_service as emp_svc
from app.services import cost_component_import, payroll_service
from app.services import position_service as pos_svc
from app.services.effective_dating_service import get_as_at
from app.services.employee_service import NotFound

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20000

ASSIGN_COLS = ["business_unit", "division", "department", "legal_entity", "country", "work_location",
               "cost_centre", "job_title", "grade", "manager_employee_id", "slt_member_employee_id",
               "exco_employee_id"]
TEMPLATES: dict[str, list[str]] = {
    "employees": ["employee_id", "start_date", "continuous_service_date", "contract_type", "working_pattern",
                  "fte", *ASSIGN_COLS, "position_id", "base_salary", "currency_code"],
    "positions": ["position_id", "status", "effective_from", "planned_start_date", "predecessor_position_id",
                  *ASSIGN_COLS, "approved_fte", "salary_min", "salary_max", "currency_code", "approved_cost"],
}
TEMPLATES["finance_payroll"] = payroll_service.COLUMNS
TEMPLATES["hr_cost_components"] = cost_component_import.COLUMNS
LENIENT_HEADERS = frozenset({"hr_cost_components"})  # the HR file has many other columns; only these are read
TEMPLATES["fx_rates"] = ["base_currency", "quote_currency", "rate_date", "rate_type", "rate", "source"]
LINE_COLS = ["period", "category", "business_unit", "division", "department", "legal_entity", "country", "cost_centre",
             "slt_member_employee_id", "exco_employee_id", "currency_code", "amount"]
TEMPLATES["budget_lines"] = ["budget_ref", *LINE_COLS]  # appended to an open (draft) budget version
TEMPLATES["actuals"] = [*LINE_COLS, "source"]
FINANCE_TYPES = ("budget_lines", "actuals")
REF_COLS = ["manager_employee_id", "slt_member_employee_id", "exco_employee_id"]


class ImportFileError(ValueError):
    pass


def template_csv(import_type: str) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerow(TEMPLATES[import_type])
    return buf.getvalue()


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return (v.date() if isinstance(v, datetime) else v).isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))  # 123.0 -> "123" (ids typed as numbers in Excel)
    return str(v).strip()


MAX_COLS = 60
MAX_UNCOMPRESSED = 100 * 1024 * 1024


def _take(rows) -> list[list[str]]:
    """Materialise at most MAX_ROWS+1 data rows (plus header) so oversized sheets fail fast."""
    out: list[list[str]] = []
    for r in rows:
        out.append(list(r)[:MAX_COLS])
        if len(out) > MAX_ROWS + 1:
            raise ImportFileError(f"File exceeds {MAX_ROWS} rows")
    return out


EXCEL_MAX_COLUMNS = 16_384  # Excel's own column limit: no real sheet row has more cells
_CHUNK = 64 * 1024


def _scan_sheet(stream) -> None:
    """Stream a worksheet part and refuse a row with more cells than Excel allows. openpyxl builds a whole row in
    memory before we can trim it, so a single row of millions of empty cells is a memory bomb."""
    from xml.etree.ElementTree import iterparse

    cells = 0
    sheet_data = None
    for event, el in iterparse(stream, events=("start", "end")):
        tag = el.tag.rsplit("}", 1)[-1]
        if event == "start" and tag == "sheetData":
            sheet_data = el
        if event == "start" and tag == "c":
            cells += 1
            if cells > EXCEL_MAX_COLUMNS:
                raise ImportFileError("Workbook row has too many cells")
        elif event == "end":
            if tag == "row":
                cells = 0
                if sheet_data is not None:
                    sheet_data.clear()  # drop finished rows, or millions of empty <row/> pile up in memory
            el.clear()


def _check_zip(content: bytes) -> None:
    """Count the real decompressed bytes (zip headers can lie) and scan worksheet rows before openpyxl opens them."""
    import zipfile
    from xml.etree.ElementTree import ParseError

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            total = 0
            for info in z.infolist():
                if info.flag_bits & 0x1:
                    raise ImportFileError("Encrypted workbooks are not supported; remove the password and re-save")
                with z.open(info) as f:
                    while chunk := f.read(_CHUNK):
                        total += len(chunk)
                        if total > MAX_UNCOMPRESSED:
                            raise ImportFileError("Workbook expands beyond the allowed size")
            for info in z.infolist():
                if info.filename.startswith("xl/worksheets/") and info.filename.endswith(".xml"):
                    with z.open(info) as f:
                        _scan_sheet(f)
    except (zipfile.BadZipFile, ParseError, EOFError):
        raise ImportFileError("Not a valid .xlsx file") from None


def parse_file(filename: str, content: bytes) -> list[dict[str, str]]:
    if len(content) > MAX_BYTES:
        raise ImportFileError("File exceeds the 10 MB limit")
    name = filename.lower()
    if name.endswith(".csv"):
        text = content.decode("utf-8-sig", errors="strict")
        try:
            grid = _take(csv.reader(io.StringIO(text)))
        except csv.Error as exc:
            raise ImportFileError(f"Malformed CSV: {exc}") from None
    elif name.endswith(".xlsx"):
        from openpyxl import load_workbook

        _check_zip(content)
        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            try:
                if wb.active is None:
                    raise ImportFileError("Workbook has no sheets")
                grid = _take([_cell(c) for c in row[:MAX_COLS]] for row in wb.active.iter_rows(values_only=True))
            finally:
                wb.close()
        except ImportFileError:
            raise
        except Exception:  # noqa: BLE001 - any parser failure is a bad upload, not a server error
            raise ImportFileError("Could not read the workbook; save it as a standard .xlsx or .csv") from None
    else:
        raise ImportFileError("Only .csv and .xlsx files are supported")
    if not grid:
        raise ImportFileError("File is empty")
    headers = [h.strip().lower() for h in grid[0]]
    body = [r for r in grid[1:] if any(c.strip() for c in r)]
    if len(body) > MAX_ROWS:
        raise ImportFileError(f"File exceeds {MAX_ROWS} rows")
    return [{h: (r[i].strip() if i < len(r) else "") for i, h in enumerate(headers) if h} for r in body]


def check_headers(import_type: str, rows: list[dict[str, str]]) -> None:
    expected = set(TEMPLATES[import_type])
    got = set(rows[0]) if rows else set()
    missing = expected - got if rows else set()
    unknown = set() if import_type in LENIENT_HEADERS else got - expected
    if missing or unknown:
        raise ImportFileError(
            f"Header mismatch. Missing: {sorted(missing) or 'none'}; unexpected: {sorted(unknown) or 'none'}. "
            "Download the approved template.")


def _pyd_errors(row_no: int, exc: ValidationError) -> list[dict]:
    return [{"row": row_no, "field": ".".join(str(x) for x in e["loc"]), "message": e["msg"]}
            for e in exc.errors()]


def _blank(d: dict[str, str]) -> dict[str, str | None]:
    return {k: (v if v != "" else None) for k, v in d.items()}


def _assignment_dict(r: dict[str, str | None]) -> dict[str, Any]:
    return {k: r.get(k) for k in ASSIGN_COLS} | {"position_id": r.get("position_id")}


def _employee_model(r: dict[str, str | None]) -> EmployeeCreate:
    return EmployeeCreate.model_validate({
        "employee_id": r["employee_id"], "start_date": r["start_date"],
        "continuous_service_date": r["continuous_service_date"], "contract_type": r["contract_type"],
        "working_pattern": r["working_pattern"], "fte": r["fte"], "assignment": _assignment_dict(r),
        "compensation": ({"base_salary": r["base_salary"], "currency_code": r["currency_code"]}
                         if r["base_salary"] or r["currency_code"] else None),
    })


def _position_model(r: dict[str, str | None]) -> PositionCreate:
    return PositionCreate.model_validate({
        "position_id": r["position_id"], "effective_from": r["effective_from"],
        "planned_start_date": r["planned_start_date"], "predecessor_position_id": r["predecessor_position_id"],
        "baseline": {"assignment": _assignment_dict(r), "approved_fte": r["approved_fte"],
                     "salary_min": r["salary_min"], "salary_max": r["salary_max"],
                     "currency_code": r["currency_code"], "approved_cost": r["approved_cost"]},
    })


def validate(session: Session, import_type: str, rows: list[dict[str, str]],
             can_approve: bool) -> tuple[list[dict], list[dict]]:
    """Returns (errors, cleaned_rows). Never writes."""
    errors: list[dict] = []
    cleaned = [_blank(r) for r in rows]
    if import_type == "hr_cost_components":
        return cost_component_import.validate(session, cleaned), cleaned
    if import_type == "finance_payroll":
        return payroll_service.validate(session, cleaned), cleaned
    if import_type == "fx_rates":
        return _validate_fx(session, cleaned), cleaned
    if import_type in FINANCE_TYPES:
        return _validate_finance(session, import_type, cleaned), cleaned
    key = "employee_id" if import_type == "employees" else "position_id"
    file_ids = {r[key] for r in cleaned if r.get(key)}
    seen: set[str] = set()
    for i, r in enumerate(cleaned, start=2):  # row 1 is the header
        try:
            model = _employee_model(r) if import_type == "employees" else _position_model(r)
        except ValidationError as exc:
            errors += _pyd_errors(i, exc)
            continue
        kid = r[key]
        if kid in seen:
            errors.append({"row": i, "field": key, "message": f"Duplicate {key} in file: {kid}"})
            continue
        seen.add(kid)
        if import_type == "employees":
            exists = session.scalar(select(Employee.id).where(Employee.employee_id == kid))
        else:
            exists = session.scalar(select(Position.id).where(Position.position_id == kid))
        if exists:
            errors.append({"row": i, "field": key, "message": f"{kid} already exists; imports create only, "
                           "use the change workflows to amend existing records"})
            continue
        # References to people created in the same file are resolved at commit, so blank them for the check.
        probe = model.assignment if import_type == "employees" else model.baseline.assignment
        deferred = {c: getattr(probe, c) for c in REF_COLS}
        for c, v in deferred.items():
            if import_type == "employees" and v in file_ids:
                setattr(probe, c, None)
        try:
            emp_svc.resolve_assignment(session, probe)
            if import_type == "positions" and model.predecessor_position_id:
                if model.predecessor_position_id not in file_ids:
                    pos_svc.get_position(session, model.predecessor_position_id)
        except (emp_svc.DomainError, emp_svc.NotFound) as exc:
            errors.append({"row": i, "field": None, "message": str(exc) or "Unknown reference"})
        if import_type == "positions" and r.get("status") not in (None, "proposed", "approved"):
            errors.append({"row": i, "field": "status", "message": "status must be 'proposed' or 'approved'"})
        if import_type == "positions" and r.get("status") == "approved" and not can_approve:
            errors.append({"row": i, "field": "status", "message": "You may not import approved positions"})
        if import_type == "positions" and r.get("status") == "approved" and wf.has_active_policy(session, "headcount"):
            errors.append({"row": i, "field": "status", "message": "Headcount approval is in force: import positions as "
                           "'proposed' and approve them through the approval workflow"})
    return errors, cleaned


def _line_of(r: dict) -> "LineInput":
    return LineInput.model_validate({k: r.get(k) for k in LINE_COLS})


def _validate_finance(session: Session, import_type: str, rows: list[dict]) -> list[dict]:
    from app.services import finance_service as fin

    errors: list[dict] = []
    lines: list[tuple[int, Any]] = []
    for i, r in enumerate(rows, start=2):
        try:
            lines.append((i, _line_of(r)))
        except ValidationError as exc:
            errors += _pyd_errors(i, exc)
    if errors:
        return errors
    # Each budget_ref is checked against its own open version; actuals are checked as one set.
    groups: dict[str | None, list[tuple[int, Any]]] = {}
    for (i, ln), r in zip(lines, rows, strict=True):
        groups.setdefault(r.get("budget_ref") if import_type == "budget_lines" else None, []).append((i, ln))
    for ref, items in groups.items():
        try:
            if import_type == "budget_lines":
                b = fin.get_budget(session, ref or "")
                fin.check_append(session, b, [ln for _, ln in items])
            else:
                fin.check_actuals(session, [ln for _, ln in items])
        except NotFound:
            errors.append({"row": items[0][0], "field": "budget_ref", "message": f"Unknown budget: {ref}"})
        except emp_svc.DomainError as exc:
            errors.append({"row": items[0][0], "field": None, "message": str(exc)})
    return errors


def _apply_budget_lines(session: Session, rows: list[dict], actor: dict) -> int:
    from app.services import finance_service as fin

    by_ref: dict[str, list] = {}
    for r in rows:
        by_ref.setdefault(r["budget_ref"], []).append(_line_of(r))
    for ref, lines in by_ref.items():
        fin.append_lines(session, fin.get_budget(session, ref), lines, actor["actor_id"])
    record_audit(session, **actor, action="budget_import", object_type="budget", object_id=",".join(by_ref),
                 after={"rows": len(rows)}, source="import")
    return len(rows)


def _apply_actuals(session: Session, rows: list[dict], actor: dict) -> int:
    from app.services import finance_service as fin

    n = 0
    for source in {r.get("source") or "import" for r in rows}:
        sel = [_line_of(r) for r in rows if (r.get("source") or "import") == source]
        n += fin.add_actuals(session, sel, source[:100], actor["actor_id"])
    record_audit(session, **actor, action="actuals_import", object_type="actuals", object_id="batch",
                 after={"rows": n}, source="import")
    return n


def _validate_fx(session: Session, rows: list[dict]) -> list[dict]:
    from app.models.cost import FxRate
    from app.schemas.cost import FxRateInput

    errors, seen = [], set()
    for i, r in enumerate(rows, start=2):
        try:
            m = FxRateInput.model_validate(r)
        except ValidationError as exc:
            errors += _pyd_errors(i, exc)
            continue
        k = (m.base_currency, m.quote_currency, m.rate_date, m.rate_type)
        if k in seen:
            errors.append({"row": i, "field": None, "message": "Duplicate rate in file"})
        elif session.scalar(select(FxRate.id).where(
                FxRate.base_currency == k[0], FxRate.quote_currency == k[1],
                FxRate.rate_date == k[2], FxRate.rate_type == k[3])):
            errors.append({"row": i, "field": None, "message": "Rate already exists; rates are immutable"})
        seen.add(k)
    return errors


def _apply_fx(session: Session, rows: list[dict], actor: dict) -> int:
    from app.models.cost import FxRate
    from app.schemas.cost import FxRateInput

    for r in rows:
        m = FxRateInput.model_validate(r)
        session.add(FxRate(**m.model_dump(), uploaded_by=actor["actor_id"]))
    record_audit(session, **actor, action="fx_import", object_type="fx_rate", object_id="batch",
                 after={"rows": len(rows)}, source="import")
    return len(rows)


def _apply_employees(session: Session, rows: list[dict], actor: dict) -> int:
    created: list[tuple[Employee, dict]] = []
    for r in rows:
        data = _employee_model(r)
        refs = {c: getattr(data.assignment, c) for c in REF_COLS}
        for c in REF_COLS:  # created first, linked in the second pass
            setattr(data.assignment, c, None)
        emp = emp_svc.create_employee(session, data)
        created.append((emp, refs))
        record_audit(session, **actor, action="create", object_type="employee", object_id=emp.employee_id,
                     after={"employee_id": emp.employee_id}, source="import")
    for emp, refs in created:
        a = get_as_at(session, EmployeeAssignment, "employee_pk", emp.id, _first_date(session, emp))
        for col, field in (("manager_employee_id", "manager_pk"), ("slt_member_employee_id", "slt_member_pk"),
                           ("exco_employee_id", "exco_pk")):
            if refs[col]:
                setattr(a, field, emp_svc._employee_pk(session, refs[col], col))
    return len(rows)


def _first_date(session: Session, emp: Employee) -> date:
    return emp_svc._employment(session, emp).start_date


def _apply_positions(session: Session, rows: list[dict], actor: dict) -> int:
    for r in rows:
        data = _position_model(r)
        pos = pos_svc.create_position(session, data)
        if r.get("status") == "approved":
            pos_svc.approve(session, pos, date.today())
        record_audit(session, **actor, action="create", object_type="position", object_id=pos.position_id,
                     after={"position_id": pos.position_id, "status": pos.status}, source="import")
    return len(rows)


APPLY: dict[str, Callable[[Session, list[dict], dict], int]] = {
    "employees": _apply_employees, "positions": _apply_positions, "fx_rates": _apply_fx,
    "budget_lines": _apply_budget_lines, "actuals": _apply_actuals,
    "finance_payroll": payroll_service.apply, "hr_cost_components": cost_component_import.apply,
}
