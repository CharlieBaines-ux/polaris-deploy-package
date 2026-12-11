# Phase 10 deploy readiness

Verified here: backend tests (SQLite), Alembic single head and upgrade on SQLite, frontend lint/build/tests, CI YAML parses.
**Not verified here:** Postgres, Docker, Docker Compose, nginx and TLS. None is installed on the dev machine. Do not treat any item below as proven on those until someone runs it.

## Configuration (startup checks)
| Setting | Required | Behaviour |
|---|---|---|
| `SWP_DATABASE_URL` | yes | No default. The app refuses to start without it, so no password lives in source. |
| `SWP_JWT_SECRET` | yes | At least 32 characters; checked at startup (`validate_settings`). |
| `SWP_CORS_ORIGINS` | only if the UI is on another origin | Default empty. The Compose setup serves UI and API from one origin through nginx. |
| `SWP_ENABLE_DOCS` | no | Default `false`; API docs off. |
| `SWP_ACCESS_TOKEN_MINUTES` | no | Default 30. |
| `SWP_DB_PASSWORD` (Compose) | yes | Used to build the Postgres URL and the Postgres password. Set it in the host environment, not in a file in the repo. |

## Docker and Compose review
- `backend/Dockerfile`: python 3.12-slim, non-root user `app` (uid 10001), runs `alembic upgrade head` then uvicorn. Build context now excludes `.venv`, `*.db*`, `dev-credentials.txt`, `.env` and `tests/` (`backend/.dockerignore`). **Not built here.**
- `frontend/Dockerfile`: node 22 build, nginx 1.27 serving `dist`. Context excludes `node_modules`, `dist`, `.env`. **Not built here.**
- `docker-compose.yml`: Postgres 16 on an internal network only (not published); API, web and nginx proxy on the same internal network; only the proxy publishes 80 and 443.
- Gaps: no `restart:` policy, no resource limits, no log rotation. Decide with IT.
- `deploy/nginx.conf`: HTTP redirects to HTTPS, TLS 1.2+, HSTS, `nosniff`, `X-Frame-Options DENY`, 25 MB body limit. **Certificates are not in the repo** (`deploy/certs/` is git-ignored). No rate limiting yet (decision 1 in `security-findings.md`).
- Note: the `api` service has `SWP_JWT_SECRET` and the DB URL in its environment. Keep the Compose file out of any public place that contains real values.

## Postgres compatibility (review only, no run)
- The app uses SQLAlchemy 2.0 and psycopg 3. The model and migration code avoids SQLite-only features, except the migration `0012` triggers (dialect-specific, written for Postgres PL/pgSQL) and `op.batch_alter_table` (used for SQLite FK changes; a no-op-style rebuild on Postgres).
- Known Postgres risks not tested: concurrent reference generation (count+1), offer approval race, occupancy without row locks, and the `IntegrityError` → 409 mapping on those paths. See `security-findings.md`.
- **First action on a Postgres host:** `alembic upgrade head` on an empty database, then `pytest` with `SWP_DATABASE_URL` pointing at a scratch Postgres. Expect failures to be triaged, not waved through.

## Migrations
- Alembic head: `0012` (audit append-only triggers). `tests/test_migrations.py` runs the chain on SQLite and compares to the models (names only).
- SQLite DDL is not transactional: a failed migration can leave partial tables. Check before re-running.

## Health
- `GET /api/health` → `{"status":"ok","database":"ok"}` or 503 `{"status":"error","database":"unavailable"}`. Used by the Compose healthcheck.

## CI
- `.github/workflows/ci.yml`: backend pytest + Alembic single-head check and upgrade (SQLite); frontend `npm ci`, lint, build, tests. **Not run on GitHub yet.** It runs on SQLite only; Postgres is not in CI.

## Backup and restore (procedure to rehearse, not yet rehearsed)
1. **Backup (Postgres):** `pg_dump --format=custom --file=swp-$(date +%F).dump swp` from inside the `db` container, run daily, copies kept off the host. Include the `pgdata` volume only if you also need an offline file copy.
2. **Backup (secrets):** the `SWP_JWT_SECRET` and `SWP_DB_PASSWORD` values, stored in the corporate secret store (not in the repo or in backups alongside the dump).
3. **Restore rehearsal:** stop `api`; `pg_restore --clean --if-exists --dbname=swp swp-<date>.dump`; `alembic upgrade head` (should be a no-op if the dump is at head); start `api`; check `/api/health`, log in as admin, check `GET /api/v1/admin/audit/verify` returns `chain_intact: true`.
4. **Audit chain after restore:** the hash chain must verify. A restore to an older point is a gap in the chain by design; record the restore out of band.
5. **Targets:** RPO and RTO are not set. Spec §20 says define them with IT before production. Decision.

## Still to be decided (not invented here)
Hosting (Linux host, network, DNS, TLS certificates), SSO or MFA, RPO/RTO, retention period for import jobs and audit, log destination and retention, who runs on-call, log access.
