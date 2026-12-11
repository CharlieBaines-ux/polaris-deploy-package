# Polaris Workforce Intelligence: handoff for deployers

Start with `DEPLOYMENT.md` (setup and env vars). This file is the short status.

## What it is
Strategic workforce planning app: employee register, positions and headcount approvals, recruitment/offers/starters, movements, cost engine with FX, budgets and forecasts, scenarios, SLT scorecards, alerts, reports/exports, organisation design proposals, admin "Logins & Permissions".

## State
- Backend `backend/`: FastAPI, SQLAlchemy, Alembic migrations 0001–0015. 509 tests pass on SQLite.
- Frontend `frontend/`: React/TypeScript/Tailwind v4 (Vite). Build, lint and 35 tests clean.
- `SWP_DATABASE_URL` is required (no default). `SWP_JWT_SECRET` must be 32+ chars; placeholder values are refused at startup.

## First-time setup after deploy
1. `alembic upgrade head`
2. `python -m app.cli create-admin <email>`
3. Sign in as admin, then `POST /api/v1/approvals/policies/install-defaults` (without the `movement` and `position_status` policies those changes are refused).
4. Create user logins and scopes in Logins & Permissions.
5. Load your own data via the import screens. For a trial, fictional demo data is in `demo-data/` (see its README): never load it on production.

## Access model (summary)
Roles: admin, HR Director, Finance Director, CPO, CFO, CEO, ExCo (scoped to business units), SLT (scoped to divisions), Local HR / Local Finance (scoped to legal entities), viewer. Managers have no access. Admin manages logins and policies but has no direct write path to pay or positions. Changes to existing people go through movements and approvals.

## Not yet tested
PostgreSQL, Docker/Compose, nginx (`deploy/nginx.conf`) and CI (`.github/workflows/ci.yml`) have never been run.

## Open owner decisions
FX policy, country cost rules, approval thresholds, SSO/MFA, business-unit visibility by role, hosting.

## Open security items
See `docs/phase10/security-findings.md`. Main ones: login rate limit is nginx-only; JWT in sessionStorage with no revocation/logout; split DB roles; keyed audit hash; Compose hardening; npm advisories (react-router 7, vitest majors); nginx hostname/ciphers/timeouts. Operational readiness notes: `docs/phase10/deploy-readiness.md`.
