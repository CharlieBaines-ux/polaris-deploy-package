# Phase 10 plan: UAT, security hardening, production readiness

Spec (held by the product owner), §21 Phase 10 and §24 business inputs. Exit criteria (§21): **signed UAT, security and operational readiness approvals.** This plan works toward that. It cannot produce the signatures; those are the user's to give.

## Baseline (verified 25 Nov 2026, commit `b73bc65`)
- Backend: 340 tests pass on SQLite (`cd backend && env -u SWP_JWT_SECRET -u SWP_DATABASE_URL .venv/bin/python -m pytest -q`).
- Frontend: `npm run build` clean, `npm run lint` clean, `npx vitest run` 10 passing.
- Not verified: Postgres, Docker, Compose, nginx TLS. None is installed on the dev machine.

## Workstreams

| # | Workstream | Output | Status |
|---|---|---|---|
| 1 | Plan and UAT checklist | this file, `uat-checklist.md` | done |
| 2 | Security hardening (tests first), then python / security / react reviewers in parallel | fixes + `security-findings.md` | in progress |
| 3 | Deploy readiness: Dockerfile and Compose review, startup config validation, Postgres compatibility review, migration check, health check, CI workflow, backup and restore notes | `deploy-readiness.md`, `.github/workflows/ci.yml` | in progress |
| 4 | Organisation design (§16.3), scoped and pay-gated like the existing reports | code + tests (`tests/test_org_design.py`), page `/organisation-design` | done (25 Nov); checked in the browser on a dev.db copy |
| 5 | Business inputs (§24) | listed as decisions, not invented | open |

## Phase 10 exit gaps the code cannot close

These need people, not code.
- Signed UAT by each business owner (see `uat-checklist.md`).
- Confirmation of §24 inputs: financial year, budget owners, FX source and frequency, cost rules by country, approval thresholds and delegation, SSO or MFA choice, role-to-scope matrix.
- Hosting decision with IT: Linux host, TLS certificates, network placement, backups, RPO and RTO.
- A Postgres and Docker run: needs an environment where those are installed.
- Security review by a person (the automated reviewers are not a substitute).
- User guides and training (not started).

## Rules carried into Phase 10
- Pay data only with `COMPENSATION_VIEW`.
- No guessed thresholds, FX rates or ID schemes. Missing basis means warn or refuse.
- Approvals go only through the workflow adapters.
- Admin is the super user for configuration but has no direct pay or position writes.
- Do not touch `backend/dev.db`, `backend/dev-credentials.txt` or the git ignore rules.
- Commit only when the user asks.
