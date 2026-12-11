# Polaris Workforce Intelligence: deployment notes

Source snapshot of `main` at commit 7593747 (3 Dec 2026). FastAPI backend (`backend/`), React/Vite frontend (`frontend/`), Docker Compose + nginx (`docker-compose.yml`, `deploy/`).

## Prerequisites
- Python 3.12, Node.js 22 + npm
- PostgreSQL 16 for a real environment (SQLite works for a trial only)
- Optional: Docker + Docker Compose for the containerised setup
- TLS certificate and hostname (nginx expects certs in `deploy/certs/`, not included)

macOS install: `brew install python@3.12 node@22 postgresql@16` (Docker: `brew install --cask docker`).

## Environment variables (names only; set your own values)
| Name | Required | Notes |
|---|---|---|
| `SWP_DATABASE_URL` | Yes | SQLAlchemy URL, e.g. `postgresql+psycopg://user:pass@host:5432/swp`. No default. |
| `SWP_JWT_SECRET` | Yes | At least 32 chars. Generate: `openssl rand -hex 32`. Placeholder values are refused. |
| `SWP_DB_PASSWORD` | Compose only | Postgres password used by `docker-compose.yml`. |
| `SWP_ADMIN_PASSWORD` | Optional | First admin password for the CLI (else prompted; 12+ chars). |
| `SWP_CORS_ORIGINS` | Optional | JSON list, only if the UI is served from another origin. |
| `SWP_ENABLE_DOCS` | Optional | `true` exposes API docs. Default off. |
| `SWP_HIDE_CHIEF_ROLES` | Optional | Default `true`. |

Copy `.env.example` to `.env` and fill it in. Never commit `.env`.

## Run (manual)
Backend:
```
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export SWP_DATABASE_URL=...  SWP_JWT_SECRET=...
alembic upgrade head
python -m app.cli create-admin admin@yourcompany.com
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Frontend:
```
cd frontend
npm ci
npm run dev        # dev server on :5173, proxies /api to :8000
npm run build      # production build in frontend/dist, serve behind nginx
```
After first sign-in as admin, install default approval policies: `POST /api/v1/approvals/policies/install-defaults`.

## Run (Docker, untested)
```
cp .env.example .env   # set SWP_DB_PASSWORD and SWP_JWT_SECRET
# put TLS cert/key in deploy/certs/ and set the hostname in deploy/nginx.conf
docker compose up -d --build
docker compose exec api python -m app.cli create-admin admin@yourcompany.com
```

## Logins (none are shipped in this package)
No accounts or passwords are included. Each environment creates its own:
1. **First admin** (built-in command; prompts for the password and stores only its hash in your database):
   ```
   cd backend && source .venv/bin/activate
   python -m app.cli create-admin admin@yourcompany.com
   ```
   Docker: `docker compose exec api python -m app.cli create-admin admin@yourcompany.com`.
   Password must be 12+ characters. `SWP_ADMIN_PASSWORD` can supply it non-interactively instead of the prompt.
2. **Everyone else:** sign in as admin, open **Logins & Permissions**, create each login with its role and scope (business units, divisions or legal entities), and set a temporary password there.

## Tests
Backend: `cd backend && python -m pytest -q` (509 tests, SQLite). Frontend: `npm run lint && npx vitest run`.

## Known gaps
- Only SQLite has been run. PostgreSQL, Docker/Compose, nginx and CI (`.github/workflows/ci.yml`) have never been run.
- nginx config needs the real hostname, TLS ciphers/timeouts and certs.
- Open owner decisions: FX policy, country cost rules, approval thresholds, SSO/MFA, business-unit visibility by role, hosting.
- Open security items: see `docs/phase10/security-findings.md` (login lockout is nginx-only, JWT in sessionStorage, no token revocation, split DB roles, Compose hardening, npm advisories).
- No real data included. Fictional demo data (2,025 employees, FX rates) and load steps are in `demo-data/README.md`.
