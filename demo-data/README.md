# Demo data (fictional)

Everything here is invented: no real people, pay or companies. Use it on a dev or trial database only.

| File | Contents |
|---|---|
| `employees.csv` | 2,025 employees, 2,000.0 FTE (125 part-time at 0.8, 20 on notice), 7 business units, 28 divisions, 84 departments, 30 legal entities in 10 countries (US, CA, GB, IE, DE, FR, NL, ES, PL, SG). No names. |
| `fx_rates.csv` | Monthly average rates to USD for EUR, GBP, CAD, PLN, SGD, Jan 2025 to Dec 2027. Illustrative only. Same columns as the FX import template. |
| `generate_demo_data.py` | Rebuilds both files (fixed seed, same output each run). |

Reporting lines: CEO (E900001) -> 7 ExCo (one per business unit, "President, ...") -> 4 SLT each (one per division, "Director, ...") -> department heads -> team leads -> staff. Nobody reports across business units except ExCo to the CEO.

The CEO's title starts with "Chief", so the app hides it from lists by default. Set `SWP_HIDE_CHIEF_ROLES=false` to show it.

## Load (macOS Terminal, empty database)
```
cd backend && source .venv/bin/activate
export SWP_DATABASE_URL=sqlite:///./demo.db SWP_JWT_SECRET=$(openssl rand -hex 32)
alembic upgrade head
python scripts/load_demo_data.py ../demo-data/employees.csv ../demo-data/fx_rates.csv
```
This creates three dev logins (admin, hr, finance @demo.local) with random passwords, written to `backend/dev-credentials.txt`. Delete that file when done.

Optional hiring-flow demo (positions DEMO-01 to DEMO-10, offers, starters, demo approver logins):
```
SWP_DEMO_PASSWORD='<12+ characters>' python scripts/seed_hiring_demo.py
```
Never run either script against a production database.
