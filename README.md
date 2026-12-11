# Polaris — Workforce Intelligence (formerly SWP App)

Build of `SWP App.md` (the authoritative spec, one level up). Modular monolith: FastAPI + PostgreSQL + React/TypeScript/Tailwind.

## Status — Phases 1–6 (… plus approval workflow & offers)

| Done | Notes |
|---|---|
| Auth (JWT, argon2), RBAC + BU scope | roles: admin, hr, finance, exco, slt, manager, viewer; compensation gated by permission; out-of-scope employees return 404 |
| Hash-chained, append-only audit | ORM blocks update/delete; `GET /api/v1/admin/audit/verify` recomputes the chain |
| Reference data | BU → Division → Department, countries, legal entities, locations, cost centres; deactivate, never delete |
| Effective-dating framework | `[effective_from, effective_to)`; backdating/overlap rejected |
| Employee Register API | create, as-at view, history, assignment/FTE/salary changes, notice → leaver (record retained) |
| UI shell | 15-item nav, brand `#791D85` tokens, login, Employee Register (as-at, search, paging) |
| Positions (Phase 3) | versioned approved baseline (changes need a reason), effective-dated occupancy, FTE over-occupancy blocked unless an authorised exception with reason, leaver auto-vacates the seat, reconciliation endpoint (approved/occupied/vacant FTE, over-occupancy, employee↔position mismatches). Approval is an interim `position:approve` action until the Phase-6 workflow engine |
| Import centre | CSV/XLSX, header check, full-file validation with row-level errors, preview → explicit confirm → atomic commit, create-only (never overwrites), error report, audited. Employees and positions so far |
| Cost engine (Phase 4) | `base_salary` = annual full-time-equivalent salary. Per component: FTE-basis vs actual (× FTE, unless a component is flagged not pro-rated). Rules per country/entity (entity overrides country), effective-dated + versioned, `percent_of_base` (with cap/threshold on actual earnings) or `fixed_annual`; Finance validates rules (unvalidated use is warned); missing statutory rules warned, never silent. Employee-level amounts, plus overrides that need `cost:override` and a reason. Target bonus in planned cost; actual bonus stored/reported separately. Every line has source, rule version and explanation; totals are sums of rounded lines |
| FX | rates immutable per pair/date/type; Finance-only; CSV preview/commit; per-report-type policy (rate type + max age) — **no default policy is assumed**, calculations fail until Finance sets one; direct → inverse → via-USD, always returning rate, date and path. Reporting currency limited to USD + configured country currencies; payroll amounts never altered |
| External workforce (Phase 5) | provider & contractor registers; engagements with five distinct cost classifications; effective-dated commercial terms (rate changes/extensions keep history); split allocations that must total exactly 100% (versioned sets); IR35/local classification fields; invoices as actual spend with units for utilisation. Commencement is blocked until approved by someone other than the requester, PO + contract refs exist, allocations = 100% and classification is resolved; a commitment increase flags re-approval. Alerts: 30/60/90-day expiries & renewals, spend vs commitment, missing owners/approval, supplier risk. Commitment/spend summary by classification, provider or any org dimension, FX-converted per the `external_cost` policy. Scoped managers see in-scope engagements without any money fields |
| Approval workflow (Phase 6) | one engine, three request types — **headcount** (also baseline *change requests*), **external engagement** (also commitment re-approval) and **offer** — kept distinct. Versioned policies (default sequences from the spec are installed by an admin; conditions are data, never code; senior-role/ExCo/value steps ship wired to empty lists so nothing is invented). Sequential + conditional steps, role+scope eligibility, segregation of duties (requester can't decide; one person can't approve two steps unless the policy allows), time-boxed delegation recorded as "on behalf of", reject / return-for-edit / cancel / resubmit (new round, re-routed, history kept), SLA due dates + reminder run, every decision in the audit chain. Direct `approve` routes for positions and engagements are **gone**; governed state changes only in `approval_adapters.py`. Approved baselines can only change via an approved change request |
| Offers | position approval ≠ offer approval. Offers need an approved position; terms are immutable versions with computed fully-loaded cost (country rules), USD value if FX is configured, variance vs approved position cost; routing flags for above-range salary, over approved cost, sign-on/commission/equity; any change to terms makes a new version, voids the approval and blocks issue until re-approved |
| Alembic migrations `0001`–`0005` | Docker Compose + Nginx TLS skeleton |

Not built yet (later phases): recruitment/candidates/starters (Phase 7), other import types (compensation, org, FX, budgets…), cost engine/FX, external workforce, approvals, recruitment, budgets/forecasts, dashboards, scenarios.

## Run locally
```bash
cd backend && uv venv --python 3.12 .venv && uv pip install -p .venv/bin/python -r requirements.txt
export SWP_JWT_SECRET=$(openssl rand -hex 32) SWP_DATABASE_URL=sqlite:///./dev.db
.venv/bin/alembic upgrade head
SWP_ADMIN_PASSWORD='choose-a-long-password' .venv/bin/python -m app.cli create-admin you@company.com
.venv/bin/uvicorn app.main:app --reload            # API docs: /api/docs
cd ../frontend && npm i && npm run dev              # proxies /api to :8000
```
Tests: `cd backend && .venv/bin/python -m pytest` · `cd frontend && npm test`.
Production: copy `.env.example` → `.env`, place certs in `deploy/certs/`, `docker compose up -d --build`.

## Decisions to confirm (spec §24 — not invented)
FX policy; country cost rules; approval thresholds; SSO vs local auth + MFA (MFA **not yet implemented**); role ↔ scope matrix (current mapping in `app/core/permissions.py` is a starting proposal).

## Known gaps (tracked from security reviews)
- Approver ↔ named owner: steps match role + scope only; hiring-manager / SLT-owner names are not enforced (no user↔employee link yet).
- Row locks (`FOR UPDATE`) now guard approval decisions and offer revise/issue; position occupancy and effective-dating inserts still need locks / Postgres exclusion constraints. Untested on Postgres.
- Audit tamper-proofing at DB level (trigger / revoked UPDATE-DELETE), login rate limiting (do at Nginx), MFA/SSO, audit-sequence collision retry.
- Import jobs: ownership + retention of salary-bearing preview rows undecided.
