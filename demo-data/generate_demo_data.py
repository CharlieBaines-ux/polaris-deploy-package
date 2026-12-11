"""Generate FICTIONAL demo data for Polaris: employees.csv and fx_rates.csv.

Nothing here is real: no names, no real pay, no real companies. Rates are illustrative, not market rates.
Structure: 1 CEO -> 7 ExCo (one business unit each) -> 4 SLT each (one division each) -> department heads
-> team leads -> staff. Everyone below the CEO reports inside their own business unit; only ExCo report to the CEO.
2,025 employees, 2,000.0 FTE (1,900 full time + 125 at 0.8). 30 legal entities in 10 countries.

Usage (macOS Terminal):  python3 generate_demo_data.py [output_dir]   # default: this script's folder
Deterministic (fixed seed). Rows are ordered so every manager comes before their reports.
"""
import csv
import random
import sys
from datetime import date, timedelta
from pathlib import Path

rng = random.Random(20261210)
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent
OUT.mkdir(parents=True, exist_ok=True)

# country: (code, currency, salary factor vs USD-equivalent, employer social %, pension %, city, entity suffix)
COUNTRIES = {
    "United States": ("US", "USD", 1.00, 0.0765, 0.04, "Chicago", "Inc."),
    "Canada": ("CA", "CAD", 1.15, 0.07, 0.04, "Toronto", "Ltd."),
    "United Kingdom": ("GB", "GBP", 0.62, 0.138, 0.05, "Manchester", "Ltd"),
    "Ireland": ("IE", "EUR", 0.78, 0.1105, 0.05, "Dublin", "Ltd"),
    "Germany": ("DE", "EUR", 0.80, 0.21, 0.03, "Frankfurt", "GmbH"),
    "France": ("FR", "EUR", 0.74, 0.42, 0.04, "Lyon", "SAS"),
    "Netherlands": ("NL", "EUR", 0.78, 0.19, 0.06, "Utrecht", "B.V."),
    "Spain": ("ES", "EUR", 0.55, 0.31, 0.02, "Valencia", "S.L."),
    "Poland": ("PL", "PLN", 1.30, 0.20, 0.03, "Krakow", "Sp. z o.o."),
    "Singapore": ("SG", "SGD", 1.10, 0.17, 0.00, "Singapore", "Pte. Ltd."),
}
# 3 fictional entities per country = 30
ENTITIES = []  # (entity_id, entity_name, country)
for country, (code, *_rest, suffix) in COUNTRIES.items():
    for n, kind in enumerate(("Operations", "Services", "Holdings"), start=1):
        ENTITIES.append((f"ENT-{code}-{n}", f"Polaris Demo {kind} {code} {suffix}", country))

BUS = [
    ("Commercial", ["Sales North", "Sales South", "Partnerships", "Marketing"]),
    ("Operations", ["Fulfilment", "Supply Planning", "Quality", "Facilities"]),
    ("Technology", ["Platform Engineering", "Data & Analytics", "Infrastructure", "Security"]),
    ("Finance & Risk", ["Financial Control", "FP&A", "Treasury", "Risk & Compliance"]),
    ("People & Corporate", ["HR Operations", "Talent", "Legal", "Corporate Affairs"]),
    ("Product", ["Product Management", "Design", "Research", "Product Operations"]),
    ("Customer Services", ["Contact Centre", "Customer Success", "Claims", "Service Improvement"]),
]
DEPT_KINDS = ["Delivery", "Specialists", "Support"]
# grade: (base USD-equivalent low, high, target bonus %)
GRADES = {"G11": (420000, 420000, 0.60), "G10": (260000, 320000, 0.45), "G9": (170000, 220000, 0.30),
          "G8": (115000, 150000, 0.20), "G7": (85000, 110000, 0.12), "G6": (68000, 85000, 0.08),
          "G5": (55000, 68000, 0.06), "G4": (44000, 55000, 0.05), "G3": (34000, 44000, 0.03)}
STAFF_TITLES = {"G6": "Senior Specialist", "G5": "Specialist", "G4": "Analyst", "G3": "Associate"}

TODAY = date(2026, 12, 10)
rows: list[dict] = []
pos_n = 0


def start_between(y0: int, y1: int) -> date:
    a, b = date(y0, 1, 1), min(date(y1, 12, 31), TODAY - timedelta(days=30))
    return a + timedelta(days=rng.randint(0, (b - a).days))


def add(eid, bu, div, dep, ent, title, grade, manager="", slt="", exco="", fte="1.0", start=None):
    global pos_n
    pos_n += 1
    country = ent[2]
    code, ccy, factor, social, pension, city, _ = COUNTRIES[country]
    lo, hi, bonus = GRADES[grade]
    salary = round(rng.uniform(lo, hi) * factor / 100) * 100
    start = start or start_between(2008, 2026)
    eff = max(date(2026, 4, 1), start)
    comps = {
        "employer_social_security_annual": round(salary * social, 2),
        "employer_pension_annual": round(salary * pension, 2),
        "target_bonus_annual": round(salary * bonus, 2),
        "benefits_total_annual": round(salary * 0.05, 2),
        "other_allowances_annual": round(salary * (0.03 if int(grade[1:]) >= 8 else 0.0), 2),
        "other_employment_costs_annual": round(salary * 0.01, 2),
    }
    rows.append({
        "employee_id": eid, "lifecycle_status": "Active", "start_date": start.isoformat(),
        "continuous_service_date": start.isoformat(), "contract_type": "Permanent",
        "work_pattern": "Full-time" if fte == "1.0" else "Part-time", "fte": fte,
        "business_unit_id": bu[0], "business_unit": bu[1], "division_id": div[0], "division": div[1],
        "department_id": dep[0], "department": dep[1], "entity_id": ent[0], "entity_name": ent[1],
        "employing_country": country, "employing_country_code": code, "work_location": city,
        "cost_centre": f"CC-{dep[0][4:]}", "job_title": title, "grade": grade, "position_id": f"POS-{pos_n:06d}",
        "manager_employee_id": manager, "slt_member_employee_id": slt, "exco_employee_id": exco,
        "base_salary_annual": f"{salary:.2f}", "salary_currency": ccy, "salary_effective_date": eff.isoformat(),
        "cost_effective_date": eff.isoformat(), **{k: f"{v:.2f}" for k, v in comps.items()},
        "total_employment_cost_annual": f"{salary + sum(comps.values()):.2f}",
        "actual_bonus_paid_ytd": f"{round(comps['target_bonus_annual'] * rng.uniform(0.6, 1.1), 2):.2f}",
        "expected_leave_date": "", "actual_last_working_date": "",
    })


# Build the tree. Departments are assigned entities round-robin so all 30 entities are used.
depts = []  # (bu, div, dep, entity)
ent_i = 0
for b, (bu_name, divs) in enumerate(BUS, start=1):
    bu = (f"BU-{b:02d}", bu_name)
    for d, div_name in enumerate(divs, start=1):
        div = (f"DIV-{b:02d}-{d}", div_name)
        for k, kind in enumerate(DEPT_KINDS, start=1):
            dep = (f"DEP-{b:02d}-{d}-{k}", f"{div_name} {kind}")
            depts.append((bu, div, dep, ENTITIES[ent_i % len(ENTITIES)]))
            ent_i += 1

TOTAL, PART_TIME = 2025, 125
leaders = 1 + 7 + 28 + len(depts)  # CEO, ExCo, SLT, department heads
staff_total = TOTAL - leaders
# split staff over departments (sizes 15..30), exact total
sizes = [rng.randint(15, 30) for _ in depts]
while sum(sizes) != staff_total:
    i = rng.randrange(len(sizes))
    sizes[i] += 1 if sum(sizes) < staff_total else (-1 if sizes[i] > 12 else 0)

ceo_id = "E900001"
first = depts[0]
add(ceo_id, first[0], first[1], (first[2][0], first[2][1]), ENTITIES[0], "Chief Executive Officer", "G11",
    start=date(2012, 3, 1))
lid = 900002
staff_n = 100001
plan_staff = []  # staff rows after all leaders so managers always precede reports
for b in range(7):
    bdepts = depts[b * 12:(b + 1) * 12]
    bu = bdepts[0][0]
    exco = f"E{lid}"; lid += 1
    add(exco, bu, bdepts[0][1], bdepts[0][2], bdepts[0][3], f"President, {bu[1]}", "G10", manager=ceo_id)
    for d in range(4):
        ddepts = bdepts[d * 3:(d + 1) * 3]
        div = ddepts[0][1]
        slt = f"E{lid}"; lid += 1
        add(slt, bu, div, ddepts[0][2], ddepts[0][3], f"Director, {div[1]}", "G9", manager=exco, exco=exco)
        for (_, _, dep, ent) in ddepts:
            head = f"E{lid}"; lid += 1
            add(head, bu, div, dep, ent, f"Head of {dep[1]}", "G8", manager=slt, slt=slt, exco=exco)
            plan_staff.append((bu, div, dep, ent, head, slt, exco, sizes[depts.index((bu, div, dep, ent))]))

# staff: team leads (1 per ~8) report to the head, others to a team lead
part_time_left = PART_TIME
staff_rows_start = len(rows)
for bu, div, dep, ent, head, slt, exco, n in plan_staff:
    leads = []
    n_leads = max(1, n // 8)
    for _ in range(n_leads):
        eid = f"E{staff_n}"; staff_n += 1
        add(eid, bu, div, dep, ent, "Team Lead", "G7", manager=head, slt=slt, exco=exco)
        leads.append(eid)
    for i in range(n - n_leads):
        eid = f"E{staff_n}"; staff_n += 1
        g = rng.choices(["G6", "G5", "G4", "G3"], weights=[15, 30, 35, 20])[0]
        add(eid, bu, div, dep, ent, STAFF_TITLES[g], g, manager=leads[i % len(leads)], slt=slt, exco=exco)

# part-timers (0.8) and a few people on notice, never the first two staff IDs (the hiring demo uses those)
candidates = [r for r in rows[staff_rows_start:] if r["job_title"] != "Team Lead" and r["employee_id"] > "E100002"]
for r in rng.sample(candidates, PART_TIME):
    r["fte"], r["work_pattern"] = "0.8", "Part-time"
for r in rng.sample(candidates, 20):
    r["lifecycle_status"] = "Notice"
    r["expected_leave_date"] = (TODAY + timedelta(days=rng.randint(14, 90))).isoformat()
for r in rng.sample(candidates, 60):
    r["contract_type"] = "Fixed-term"

with open(OUT / "employees.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)

# FX: monthly averages, 1 unit of currency = rate USD, Jan 2025 to Dec 2027. Illustrative, not market rates.
BASE = {"EUR": 1.08, "GBP": 1.27, "CAD": 0.73, "PLN": 0.25, "SGD": 0.74}
with open(OUT / "fx_rates.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["base_currency", "quote_currency", "rate_date", "rate_type", "rate", "source"])
    for y in (2025, 2026, 2027):
        for m in range(1, 13):
            for ccy, base in BASE.items():
                rate = base * (1 + 0.02 * rng.uniform(-1, 1))
                w.writerow([ccy, "USD", date(y, m, 1).isoformat(), "monthly_average", f"{rate:.6f}",
                            "DEMO-ILLUSTRATIVE-NOT-REAL"])

fte = sum(float(r["fte"]) for r in rows)
print(f"employees.csv: {len(rows)} employees, {fte:.1f} FTE, "
      f"{len({r['entity_id'] for r in rows})} entities, {len({r['employing_country'] for r in rows})} countries")
print("fx_rates.csv: 5 currencies x 36 months to USD")
