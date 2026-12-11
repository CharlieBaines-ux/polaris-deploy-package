# Phase 10 UAT checklist

Use a scratch copy of the database, never a live one. Each scenario: tick **Pass**, or write what happened under **Notes**. A scenario is a pass only if the expected result is seen, not assumed. Sign-off belongs to the named business owner.

Roles come from `backend/app/core/permissions.py`. "Scoped" means the user has business-unit assignments (SLT and manager always; ExCo only when given BUs).

## Sign-off
| Area | Business owner | Date | Signed |
|---|---|---|---|
| HR (register, positions, recruitment, imports) | | | [ ] |
| Finance (costs, FX, budgets, forecast, reconciliation) | | | [ ] |
| ExCo (approvals, dashboard, scorecards) | | | [ ] |
| SLT / managers (scoped views, approvals) | | | [ ] |
| Admin (users, policies, audit) | | | [ ] |
| Security review (separate from UAT) | | | [ ] |

## 1. Admin
Expected: super user for users, approval policies and audit. No pay data, no direct position writes.
- [ ] Create a user: ExCo and managers with business units, an SLT member with division(s) (an SLT user without a division, or an ExCo user with one, is refused); the audit log shows the create with no pay fields.
- [ ] Admin cannot see salary or cost pages (403 or hidden). Pass / fail: ___
- [ ] Admin cannot create or edit a position directly (403). Pass / fail: ___
- [ ] Audit log shows logins, failed logins and changes; "verify chain" reports intact.
- [ ] Admin cannot change or delete an audit event through the API (no endpoint) and cannot change one with raw SQL (migration 0012, Postgres to be confirmed).
- [ ] Approval policies: changing one is audited; a policy needs at least one unconditional step.

## 2. HR
- [ ] Employee register: create, edit (effective-dated), view history; invalid business keys rejected.
- [ ] Salary is visible and editable on HR screens (COMPENSATION_VIEW / EDIT).
- [ ] Position register: a position can be raised for approval; the approved headcount baseline is correct.
- [ ] Recruitment: a vacancy opens only against an approved position with vacant FTE; a candidate moves through stages; an offer is raised and needs final-offer approval before issue.
- [ ] Offer accept needs a different person from the offer creator plus an evidence reference.
- [ ] Starter: assign an Employee ID by hand; commencing creates the employee, occupies the seat and fills the vacancy.
- [ ] Leaver: notice, then leave; position outcome is vacant (freeze or close goes through an approval).
- [ ] Imports: preview shows row-level errors; commit only after preview; a job is readable only by its uploader.
- [ ] Reconciliation (Oct 2026 or the agreed period): HR and Finance totals agree within the tolerance; issues file downloads.
- [ ] Organisation design: the live tree (Group → BU → division → department) matches the register; reporting lines for a department are right; a proposal (move, merge, add, rename, remove, move positions, set owner) compares correctly with live and changes nothing on the register; a final proposal cannot be changed.

## 3. Finance
- [ ] FX: monthly rates load; a missing rate is reported as a gap, not filled with a guess.
- [ ] Cost rules: country rules are visible and Finance-approved before use.
- [ ] Budgets: create a version with lines; submit; approve through the workflow (the line editor cannot approve); superseded versions keep history.
- [ ] Actuals: load within a defined financial year only; actuals are never overwritten.
- [ ] Variance: totals and BU drill-down agree with the budget and actual lines; forecast is shown as unavailable when grouping by a dimension forecast rows do not carry.
- [ ] Forecast: horizon 12–24 months; unsupported items listed in warnings.
- [ ] Finance cannot edit employee master data (no EMPLOYEE_EDIT) and cannot approve its own budget.

## 4. ExCo
- [ ] Unscoped ExCo: company-wide dashboard, scorecards and reports.
- [ ] Scoped ExCo (they manage a business unit, e.g. BU-04 only): every employee, position, approval, money view (budget, actuals, variance, forecast, cost summary) shows only BU-04. Company-wide finance writes return 403.
- [ ] Scoped ExCo gets 404 for an employee outside the scope; scenarios and reconciliation return 403.
- [ ] ExCo can act on SLT-step approvals (recorded as "[ExCo covering SLT step]"); segregation of duties still applies (cannot approve own request).

## 5. SLT (scoped to a division)
An SLT member manages a division inside a business unit and reports to ExCo. They see their division only, not the rest of its business unit.
- [ ] Sees only assigned BUs; cannot see salary or cost fields (no COMPENSATION_VIEW).
- [ ] Approves headcount and external requests in own division; cannot approve ones in another division of the same BU or in another BU.
- [ ] Scorecard for the own division shows headcount, FTE, starters, leavers and external counts; the whole business unit or another division returns 404.
- [ ] Dashboard hides the finance block when scoped.
- [ ] Organisation design shows only the own division (inside its business unit), no cost, and no proposed structures.

## 5a. Roles and tabs
- [ ] Each of HR Director, Local HR, Finance Director, Local Finance, ExCo, SLT, CEO, Chief People Officer, Chief Financial Officer, Admin: sign in and check the tabs shown match the role (admin: Administration and Logins & Permissions only); a direct link to a hidden page says "Not available".
- [ ] Local HR and Local Finance see only their legal entities everywhere (register, positions, costs, reports); no scorecards, organisation design, scenarios, reconciliation, imports or budget writes.
- [ ] HR Director / CPO can act on an SLT approval step (recorded as covering) but not on their own request.
- [ ] Admin: create each kind of login (scope kind enforced), change role and scope, deactivate and reactivate, reset a password; the last administrator cannot be removed.

## 6. Manager (scoped)
- [ ] Sees own reports and BU positions; no pay.
- [ ] Can raise approval requests and act on approvals in scope, but cannot open vacancies (no RECRUITMENT_EDIT) and cannot approve a request they raised.
- [ ] Cannot reach admin, finance or reconciliation pages.

## 7. Viewer
- [ ] Can see organisation reference data only (org:view).
- [ ] Every other page and API returns 403 or is hidden.

## 8. Cross-role checks
- [ ] Every API route with pay data refuses a user without COMPENSATION_VIEW (try each role's token).
- [ ] Exports (CSV, XLSX, PDF) are limited to hr, finance and exco, and match the on-screen table, with the row cap (10,000) shown.
- [ ] Alerts and dashboards show nothing a role cannot see elsewhere.
- [ ] Log-out clears the session; an expired token returns 401.
- [ ] A confidential scenario is hidden from everyone except its owner and named participants.

## 9. Data and calculations
- [ ] Fully loaded cost reconciles to its component lines for a sample of 5 employees (manual check against the cost rules).
- [ ] Original payroll values are unchanged when the reporting currency changes.
- [ ] A split allocation reconciles to 100%.
- [ ] Target bonus and actual bonus stay separate.
- [ ] Effective-dated change: the historical report still shows the old value for the old date.

## 10. Operations
- [ ] `GET /api/health` shows `database: ok`; stopping the database turns it to 503.
- [ ] Backup taken, restored to a scratch database, `alembic upgrade head` a no-op, audit chain intact (see `deploy-readiness.md`).
- [ ] Session timeout and the 30-minute token lifetime behave as configured.

## Not covered by this checklist (yet)
Performance targets (spec §20, to set with IT), accessibility audit, mobile-only flows beyond the login and banner, user training material.
