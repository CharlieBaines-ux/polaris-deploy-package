import csv
import logging
import io
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.api.deps import Principal, correlation_id, get_current_principal
from app.core.audit import record_audit
from app.core.database import get_session
from app.core.permissions import Perm
from app.models import ImportJob
from app.services import import_service as svc
from app.services import payroll_service

router = APIRouter(prefix="/imports", tags=["imports"])
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


IMPORT_PERM = {"employees": Perm.IMPORT, "positions": Perm.IMPORT, "fx_rates": Perm.FX_EDIT,
               "budget_lines": Perm.BUDGET_EDIT, "actuals": Perm.BUDGET_EDIT,
               "finance_payroll": Perm.BUDGET_EDIT, "hr_cost_components": Perm.COST_OVERRIDE}


def _type(import_type: str, p: Principal) -> str:
    if import_type not in svc.TEMPLATES:
        raise HTTPException(404, "Unknown import type")
    if not p.can(IMPORT_PERM[import_type]):
        raise HTTPException(403, "Permission denied")
    return import_type


def _job_out(j: ImportJob, warnings: list | None = None) -> dict:
    return {"warnings": warnings or [], "job_id": str(j.id), "import_type": j.import_type, "filename": j.filename, "status": j.status,
            "row_count": j.row_count, "error_count": j.error_count, "errors": j.errors[:200]}


@router.get("/{import_type}/template", response_class=PlainTextResponse)
def template(import_type: str, p: Principal = Depends(get_current_principal)):
    return PlainTextResponse(svc.template_csv(_type(import_type, p)), media_type="text/csv")


@router.post("/{import_type}/preview", status_code=201)
async def preview(import_type: str, request: Request, file: UploadFile = File(...),
                  session: Session = Depends(get_session), p: Principal = Depends(get_current_principal)):
    _type(import_type, p)
    content = await file.read(svc.MAX_BYTES + 1)
    try:
        rows = svc.parse_file(file.filename or "upload", content)
        if not rows:
            raise svc.ImportFileError("File has a header but no data rows")
        svc.check_headers(import_type, rows)
    except (svc.ImportFileError, UnicodeDecodeError) as exc:
        raise HTTPException(422, str(exc) if isinstance(exc, svc.ImportFileError) else "File is not valid UTF-8") from None
    errors, cleaned = svc.validate(session, import_type, rows, p.can(Perm.POSITION_APPROVE))
    job = ImportJob(import_type=import_type, filename=(file.filename or "upload")[:255], status="previewed",
                    row_count=len(rows), error_count=len(errors), errors=errors, payload=cleaned,
                    uploaded_by=p.user.id)
    session.add(job)
    session.flush()
    warnings = payroll_service.warnings(session, cleaned) if import_type == "finance_payroll" and not errors else []
    record_audit(session, actor_id=p.user.id, actor_email=p.user.email, action="import_preview",
                 object_type="import_job", object_id=str(job.id),
                 after={"type": import_type, "rows": len(rows), "errors": len(errors)},
                 correlation_id=correlation_id(request), source="import")
    return _job_out(job, warnings[:200])


def _load(session: Session, job_id: str, p: Principal) -> ImportJob:
    try:
        job = session.get(ImportJob, uuid.UUID(job_id))
    except ValueError:
        job = None
    if job is None:
        raise HTTPException(404, "Import job not found")
    if job.uploaded_by != p.user.id:  # a job holds the uploader's data; only they may read or commit it
        raise HTTPException(404, "Import job not found")
    _type(job.import_type, p)  # same permission as the import type itself
    return job


@router.get("/jobs/{job_id}")
def get_job(job_id: str, session: Session = Depends(get_session), p: Principal = Depends(get_current_principal)):
    return _job_out(_load(session, job_id, p))


@router.get("/jobs/{job_id}/errors.csv", response_class=PlainTextResponse)
def error_report(job_id: str, session: Session = Depends(get_session),
                 p: Principal = Depends(get_current_principal)):
    job = _load(session, job_id, p)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["row", "field", "message"])
    for e in job.errors:
        # Neutralise spreadsheet formula injection from echoed values.
        w.writerow([e["row"], e["field"] or "", ("'" + e["message"]) if e["message"].startswith(_FORMULA) else e["message"]])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")


@router.post("/jobs/{job_id}/commit")
def commit(job_id: str, request: Request, session: Session = Depends(get_session),
           p: Principal = Depends(get_current_principal)):
    job = _load(session, job_id, p)
    if job.status != "previewed":
        raise HTTPException(409, f"Job is already {job.status}")
    if job.error_count:
        raise HTTPException(422, "Job has validation errors; fix the file and upload again")
    # Data may have changed since the preview, so validate again before writing.
    errors, cleaned = svc.validate(session, job.import_type, job.payload, p.can(Perm.POSITION_APPROVE))
    if errors:
        job.errors, job.error_count = errors, len(errors)
        session.commit()
        raise HTTPException(422, "Data changed since preview and now fails validation")
    actor = {"actor_id": p.user.id, "actor_email": p.user.email, "correlation_id": correlation_id(request)}
    try:
        with session.begin_nested():  # all-or-nothing
            n = svc.APPLY[job.import_type](session, cleaned, actor)
    except Exception:  # noqa: BLE001 - record then re-raise as a clean failure
        logging.getLogger(__name__).exception("Import commit failed (job %s)", job.id)
        job.status = "failed"
        job.errors = [{"row": 0, "field": None, "message": "Commit failed and was rolled back; nothing was imported"}]
        session.commit()
        raise HTTPException(500, "Commit failed; nothing was imported") from None
    job.status = "committed"
    record_audit(session, **actor, action="import_commit", object_type="import_job", object_id=str(job.id),
                 after={"type": job.import_type, "rows": n}, source="import")
    return _job_out(job)
