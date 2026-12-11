# Phase 10 security register

Status key: **fixed** (code + test in this pass), **decision** (needs the user; not decided here), **open** (safe to fix, not yet done).

## Fixed in this pass
| Item | Where | Test |
|---|---|---|
| Default Postgres password `swp:swp` in source | `backend/app/core/config.py`: `database_url` is now required | `test_database_url_has_no_default_credentials` |
| JWT secret only checked on first token use | `validate_settings()` runs in `create_app()` | `test_startup_refuses_short_jwt_secret` |
| Audit append-only guard was ORM-only (raw SQL could change history) | migration `0012`: SQLite triggers on UPDATE/DELETE; Postgres trigger on UPDATE, DELETE and TRUNCATE | `test_audit_table_rejects_raw_sql_update_and_delete` (SQLite only; Postgres not run) |
| Pay and personal data cacheable by browsers and proxies | `no-store` on every `/api/` response | `test_api_responses_are_not_cached` |
| Health check did not touch the database | `/api/health` runs `SELECT 1`; 503 when it fails | `test_health_checks_the_database` |
| Docker image would include `dev.db`, `dev-credentials.txt`, `.venv` | `backend/.dockerignore`, `frontend/.dockerignore` | not run (no Docker here) |

## Decisions for the user (not decided, not guessed)
1. **Login rate limiting / lockout.** Options: Nginx `limit_req` per IP (no app change, needs a rate you choose), or an application lockout per account (needs a threshold and a lockout duration you choose). Handoff previously said "do at Nginx". Needs your numbers.
2. **Where the JWT lives.** It is in `sessionStorage` (`frontend/src/api/client.ts`), so any XSS can read it. The fix is an httpOnly cookie with CSRF protection, which changes the auth flow for every page. Needs your go-ahead; not done here.
3. **MFA or corporate SSO** (spec §19). Needs the identity provider and the choice (SSO vs TOTP). Not built.
4. **Import job payload retention.** Import jobs keep pay data in `payload` with no expiry. Needs a retention period from HR/Finance (§19 "data retention and deletion policy").
5. **Row locks on reference numbers and occupancy.** Refs use count+1 and occupancy has no lock. Locks only do real work on Postgres, which is not tested here. Fix needs a Postgres run and a lock order.
6. **Cost report throttle.** `/costs/summary`, `/reconciliation`, scenario `/run` and forecasts have no rate limit. A limit needs a number and a decision on whether to queue long runs.
7. **Admin "super user" scope.** Admin can create finance/exco/HR users and set approval policies alone; spec says admin has no direct pay or position writes (enforced), but user creation and policy changes are not second-person approved. Needs your ruling.
8. **Admin audit redaction.** Redaction works on known money keys; free text under other keys is not redacted. A stricter rule would hide more than the audit log is for. Needs a ruling on what admin may see.

## Open, safe to fix later in Phase 10 (not done in this pass)
- Position closing ignores future-dated occupants (checks today only); a close/freeze can wedge a pending headcount request. Business-rule fix, needs a test per case.
- `test_migrations.py` compares names only, not types or indexes.
- Cost-component edit route and imports still write directly; confirm whether they count as pay writes.
- Admin audit: `after` free text under non-money key names is not redacted (see decision 8).
- Reviewer findings from the `python-reviewer` and `security-reviewer` passes: see the section below.

## Reviewer findings
- python-reviewer, MEDIUM, **fixed:** `no-store` was missing on 500 responses under `/api/` because the header was set after `call_next`. Middleware now catches unhandled errors and returns a JSON 500 with the header and correlation id. Test: `test_error_responses_under_api_are_not_cached`.
- python-reviewer, LOW, **fixed:** `require_secret` hardcoded 32; it now uses `MIN_SECRET_LENGTH`.
- security-reviewer: 12 findings, triaged in the table below.

### security-reviewer findings (this pass)
| # | Sev | Finding | Status |
|---|---|---|---|
| 1 | HIGH | SQLite `INSERT OR REPLACE` rewrote audit rows (no DELETE trigger without `recursive_triggers`) | **fixed**: `enable_sqlite_pragmas` sets `recursive_triggers` and `foreign_keys` on every connection; test `test_audit_table_rejects_insert_or_replace_rewrite` |
| 2 | HIGH | Postgres guard can be dropped by the migration/API owner (same `swp` role) | open: split migration and runtime roles (deploy decision, needs Postgres to verify) |
| 3 | HIGH | No login brute-force protection; `--forwarded-allow-ips` not set behind nginx | decision 1 (thresholds). Forwarded-IP setting open with the proxy address |
| 4 | MED | Audit hash chain unkeyed SHA-256; DB writer can rewrite and recompute | decision: HMAC key from secret store, or external head-hash anchor |
| 5 | MED | No Content-Security-Policy; JWT in `sessionStorage` | open: CSP at proxy needs a test in the browser (inline styles); token move is decision 2 |
| 6 | MED | DB password in api container environment (`docker inspect`) | open: read password from file at runtime (code change + Compose change) |
| 7 | LOW | `no-store` skipped on unhandled errors | **fixed** earlier (middleware catches and sets header) |
| 8 | LOW | `.dockerignore` root-anchored patterns | **fixed**: `**/` patterns in both ignore files |
| 9 | LOW | Old `swp:swp` default in git history (commit 9e5407e) | decision: rotate the password if it was ever used; history rewrite is the user's call |
| 10 | LOW | `validate_settings` accepts placeholder secrets; `alembic/env.py` doesn't call it | **fixed** (25 Nov, later): secrets/DB passwords containing the `.env.example` markers (`change-me`, `changeme`, `placeholder`) are refused; `alembic/env.py` runs `validate_database_url` (migrations need no JWT secret). Tests `test_startup_refuses_placeholder_*`, `test_migrations_refuse_a_placeholder_database_password` |
| 11 | LOW | CI actions tag-pinned, no `pip-audit`/`npm audit` | **fixed**: actions pinned to release commit SHAs (checkout v4.4.0, setup-python v5.6.0, setup-node v4.4.0); `pip-audit==2.10.1` step and `npm audit --omit=dev --audit-level=high` step. **CI never run on GitHub** |
| 12 | LOW | Decoded tokens didn't require `exp`/`sub` | **fixed**: `options={"require": ["exp","sub"]}`; test `test_decode_rejects_token_without_subject_or_expiry` |
Business decisions also raised: access-token lifetime and no revocation/logout; password policy beyond length and no reset flow; lockout thresholds (DoS risk against a user); audit retention and who reads it; split DB roles in production; rotating the demo credentials in `backend/dev-credentials.txt` (never committed).

## Whole-codebase sweep (25 Nov 2026)
Own checks: no string-built SQL, no `eval`/`exec`/`subprocess`/pickle, no HTML injection sinks in the frontend, no hard-coded secrets; of 134 API routes only `/api/health` and `/api/v1/auth/login` are unauthenticated (by design).

### Input handling (security-reviewer)
| # | Sev | Finding | Status |
|---|---|---|---|
| 1 | HIGH | xlsx row of millions of empty cells: 13 KB file → ~1 GB RAM in openpyxl | **fixed**: worksheet rows streamed and capped at Excel's 16,384 columns; decompressed bytes counted, not read from zip headers. Tests in `test_input_hardening.py` |
| 2 | MED | SQL error parameters (e.g. base pay) written to logs | **fixed**: `hide_parameters=True` on the engine |
| 3 | MED | No app-level body cap; body buffered before auth | **fixed**: `BodySizeLimit` ASGI middleware (outermost, 413), `SWP_MAX_REQUEST_BYTES` default 25 MB = nginx limit |
| 4 | MED | Reports load up to 1,000,000 employees before truncating; no rate limit | **fixed for the employee listing**: organisation filters and the 10,000-row limit run in the SQL query, true total still reported (`test_employee_listing_fetches_one_page_not_everyone`). Aggregate reports (headcount, organisation) still read every in-scope employee because they total them. Rate limit is decision 6 |
| 5 | LOW | LIKE wildcards unescaped in employee/position search | **fixed**: `app/core/search.py` escape helper |
| – | – | Unbounded JSON dict fields (approval payload, scenario params) | now bounded by the body cap; per-field limits open |

### Frontend and deploy (security-reviewer)
| # | Sev | Finding | Status |
|---|---|---|---|
| 1 | HIGH | No CSP (token in `sessionStorage`) | **fixed** in `deploy/nginx.conf` (strict `'self'` policy, plus Referrer-Policy, Permissions-Policy, `server_tokens off`). **Not run through nginx here** |
| 2 | HIGH | react-router open-redirect advisories | **fixed** (6.30.6). 2 moderate remain that need v7 (breaking); app has no dynamic link targets or SSR |
| 3 | HIGH | No login rate limit | decision 1 |
| 4 | MED | Starlette 0.41.3 CVEs (multipart upload blocking; Range ReDoS only with FileResponse), cited from memory | **fixed**: pip-audit found 14 Starlette, 12 python-multipart, PyJWT and pytest advisories. Upgraded FastAPI 0.165.0, Starlette 1.10.0, python-multipart 0.0.34, PyJWT 2.15.1, pytest 9.2.0; full suite passes; `pip-audit -r requirements.txt` reports none |
| 5 | MED | Compose: DB password in env, network not `internal`, no `read_only`/`cap_drop`/`no-new-privileges`, floating image tags | open (needs Docker to verify) |
| 6 | MED | nginx: no cipher list, no timeouts, `$host` in redirect | open |
| 7 | LOW | uvicorn without `--forwarded-allow-ips` | open (needs proxy address) |
| 8 | LOW | Token not cleared on 401 | **fixed**: cleared and app returns to login (`client.test.ts`) |
| 9 | LOW | Brand images mode 0600 → 403 under non-root nginx | **fixed**: 644 |
| 10 | LOW | CI actions tag-pinned; no audit steps | **fixed** (see #11 above) |

### Authorisation and scope (security-reviewer, probes confirmed)
| # | Sev | Finding | Status |
|---|---|---|---|
| 1 | CRIT | Admin can create a user with any role (hr, finance, exco) and set its password, so admin can obtain pay access through a minted account | **decision 7**: restrict admin-creatable roles, or second-person approval for privileged roles. Not changed: the spec makes admin the super user for users |
| 2 | HIGH | Delegation checks the delegator's role and scope, not the delegate's: an SLT in BU1 can delegate to a BU2 manager, who then acts on BU1 items and sees their context | **decision**: the current code and an existing test (`test_delegation_lets_delegate_act_and_is_recorded`) treat this as intended ("delegation extends role/scope"). Options: delegate must also be in scope; or delegate must hold the step's role |
| 3 | HIGH | `GET /external/summary` ignored scope: a BU1-scoped ExCo saw BU2 external commitments | **fixed**: 403 for scoped users, like the other company-wide money views (`test_authz_hardening.py`) |
| 4 | HIGH | No drafter segregation of duties on external engagements | **fixed**: `ExternalAdapter.creator_ids` = engagement `created_by`. Headcount has no drafter field (same gap; needs a migration) |
| 5 | MED | Offer pay-band flags ("salary above range") shown in alerts to roles without COMPENSATION_VIEW | **fixed**: offer exception alerts need COMPENSATION_VIEW |
| 6 | MED | Free-text pay in approval decision comments visible to all participants (audit log already redacts free text) | **decision**: hiding comments from non-pay readers also hides normal approval reasoning from SLT approvers |
| 7 | LOW | Duplicate-pending check ran before the scope check (reveals other units' pending requests) | **fixed**: scope check first. Out-of-scope still returns 403, not 404 (open) |
| 8 | LOW | External engagement write routes loaded engagements without the scope check (latent) | **fixed**: all use `_eng` |
| 9 | LOW | APPROVAL_CONFIG can drop approval steps or turn off distinct approvers; admin can cancel any pending request | **decision 7** (second approver for policy changes) |
Clean: employees, positions, movements, recruitment, offers scope and pay gating; scenario confidentiality; import ownership; report builders and dashboard scope; admin audit redaction; no mass assignment found.

### Review of this round's fixes
- python-reviewer and react-reviewer were started but stopped on the account's monthly spend limit (resets 4:50pm London). **Not reviewed by an agent yet.** To do: rerun both on the uncommitted diff after the reset.
- Checked by hand instead: end-to-end 413 through the full app (`test_oversized_request_to_real_api_route_gets_413_before_auth`); frontend lint, build and 12 tests pass.

### Decisions made by the user (25 Nov 2026)
- **Admin creating users (#1 authz):** unchanged. Admin stays the super user and can create every role. Accepted risk: admin can obtain pay access through an account it creates; the audit log records every user creation.
- **Delegation scope (#2 authz):** **fixed** (user chose: delegate must be in the item's business-unit scope). Admin, HR, finance and unscoped ExCo pass; scoped SLT/managers only for their own units. Test `test_delegate_must_be_in_scope_for_the_item`; `test_approvals.py` stand-in moved into BU1.
- **Pay in approval comments (#6 authz):** hide. Decision comments are shown only to compensation viewers and to the comment's author; others get `comment: null, comment_hidden: true`, shown in the UI as "comment hidden". Test `test_decision_comments_are_hidden_from_readers_without_pay_access`.
- **Login rate limit (decision 1):** Nginx only, 10 requests/minute per client address, burst 5, 429 on excess (`deploy/nginx.conf`). No application lockout, so no lockout-DoS against a user. Not run through nginx here.

### Python and React review of the sweep fixes (done)
- python-reviewer HIGH **fixed**: chunked oversized JSON returned 400 (framework swallowed the cap error); `BodySizeLimit` now rewrites the response to 413. Test: `test_chunked_oversized_json_to_real_api_route_gets_413`.
- python-reviewer HIGH **fixed**: encrypted xlsx gave a 500; now a clear "Encrypted workbooks are not supported". Test with real encrypted flag bits.
- python-reviewer MED **fixed**: finished empty `<row/>` elements piled up in memory; `sheetData` is now cleared per row (300k rows < 5 MB).
- react-reviewer MED **fixed**: downloads and other raw `fetch` calls (reconciliation CSV, report export, scenario change delete, import template) bypassed the 401 handling and could send `Bearer null`; all now share `endSessionIfExpired`. Event contract tests added (`client.test.ts`, 5 tests). An `AuthContext` component test for `me` becoming null is not written.
- Note: `test_movements.py::test_applied_movement_is_audited_without_pay_for_admin` failed once during a run that overlapped other test runs, and passed on 5 later runs. Treat as unexplained until it recurs.

### Dependency audit (25 Nov 2026, after the upgrade)
- Backend: `pip-audit -r backend/requirements.txt`: no known vulnerabilities.
- Frontend shipped packages: `npm audit --omit=dev`: 2 moderate in react-router 6.30.6 (backslash open redirect in `<Link>`/`useNavigate`; SSR hydration). Fix needs react-router 7 (breaking). The app builds no links from user input and has no SSR. **Open.**
- Frontend dev tooling only (not in the built app): vitest/vite/esbuild/tinypool advisories, 1 high and 2 critical in tinypool. Fix needs a vitest major upgrade. **Open**; the CI gate audits shipped packages only.
- `pytest` is in `backend/requirements.txt`, so it ships in the API image. **Open**: split dev requirements.

### Roles, entity scope and the permission centre (26 Nov 2026)
security-reviewer findings: **fixed** `/positions/reconciliation` and `/costs/rules` for local roles; forecast assumptions to scoped callers; ExCo without business units; migration downgrade. **Decisions for the user:** admin password reset and creation of pay-holding logins (becomes a pay holder; extends decision 7 to account takeover; needs a rule such as no admin reset for roles with pay or approval rights, a user-completed reset link and session revocation); admin reading people fields in the audit log and headcount in the overview (decision 8); `distinct_approvers=false` on a policy (decision 7); a local HR login creating records under any business unit of its entity (entity alone grants it). Budget approval requests have no organisation (pre-existing).

### User rulings on the open items (26 Nov 2026)
- Admin password reset and creating pay-holding logins: **accepted** (admin can become a pay holder; every create, update and reset is audited).
- Admin reading people fields in the audit log and headcount in the overview: **accepted**.
- Admin switching off distinct approvers: **accepted**.
- Local HR creating records outside the approval process: **closed**: scoped logins cannot create employees directly; positions go through headcount approval, changes through movements.
- SLT now sees pay for its division. Managers have no access (role kept for old records only; cannot sign in).
