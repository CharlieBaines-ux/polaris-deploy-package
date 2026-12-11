import logging
import re
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.v1 import admin, approvals, auth, costs, dashboard, employees, finance, movements, recruitment, external, fx, imports, offers, organisation, org_design, positions, reconciliation, scenarios, scorecards, alerts, reports
from app.core.body_limit import BodySizeLimit, RequestTooLarge
from app.core.config import get_settings, validate_settings
from app.core.database import get_session

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app() -> FastAPI:
    s = get_settings()
    validate_settings(s)
    app = FastAPI(title="SWP & Polaris Workforce Intelligence API", version="0.1.0",
                  docs_url="/api/docs" if s.enable_docs else None,
                  openapi_url="/api/openapi.json" if s.enable_docs else None)
    if s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                           allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        cid = request.headers.get("x-correlation-id", "")
        if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", cid):
            cid = uuid.uuid4().hex
        request.state.correlation_id = cid
        try:
            response = await call_next(request)
        except RequestTooLarge:
            raise  # BodySizeLimit (outermost) turns this into a 413
        except Exception:
            logging.getLogger("api").exception("unhandled error cid=%s", cid)
            response = JSONResponse({"detail": "Internal server error"}, status_code=500)
        response.headers["x-correlation-id"] = cid
        if request.url.path.startswith("/api/"):
            # Responses carry pay and personal data: browsers and proxies must not keep copies.
            response.headers["cache-control"] = "no-store"
        return response

    @app.get("/api/health")
    def health(session: Session = Depends(get_session)):
        try:
            session.execute(text("SELECT 1"))
        except Exception:
            logging.getLogger("health").exception("database health check failed")
            return JSONResponse({"status": "error", "database": "unavailable"}, status_code=503)
        return {"status": "ok", "database": "ok"}

    for r in (auth.router, organisation.router, employees.router, positions.router, imports.router,
              fx.router, costs.router, external.router, approvals.router, offers.router,
              admin.router, dashboard.router, recruitment.router, recruitment.starters,
              movements.router, finance.router, reconciliation.router, scenarios.router, scorecards.router, alerts.router, reports.router,
              org_design.router, org_design.proposals):
        app.include_router(r, prefix="/api/v1")
    app.add_middleware(BodySizeLimit, max_bytes=s.max_request_bytes)  # added last = outermost, runs before auth
    return app


app = create_app()
