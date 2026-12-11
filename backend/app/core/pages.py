"""Which pages (tabs) a login sees. One list, in navigation order, shared by the API and the UI: the UI shows exactly
these tabs and nothing else. A page appears when the role holds any of its permissions; pages that cover the whole
company by business unit and division are hidden from logins limited to legal entities."""
from dataclasses import dataclass

from app.core.permissions import Perm, Role, has_permission

REPORT_PERMS = (Perm.EMPLOYEE_VIEW, Perm.POSITION_VIEW, Perm.RECRUITMENT_VIEW, Perm.OFFER_VIEW, Perm.EXTERNAL_VIEW,
                Perm.BUDGET_VIEW, Perm.COMPENSATION_VIEW)

# One tab for the whole flow: role approval, recruitment, offer approval, starters, leavers and movements.
HIRING_PERMS = (Perm.APPROVAL_REQUEST, Perm.APPROVAL_ACT, Perm.RECRUITMENT_VIEW, Perm.OFFER_VIEW, Perm.EMPLOYEE_VIEW)


@dataclass(frozen=True)
class Page:
    path: str
    label: str
    any_of: tuple[Perm, ...]
    company_structure: bool = False  # hidden from legal-entity-scoped logins


PAGES: tuple[Page, ...] = (
    Page("/dashboard", "Executive Dashboard", (Perm.EMPLOYEE_VIEW,)),
    Page("/alerts", "Alerts", (Perm.EMPLOYEE_VIEW,)),
    Page("/employees", "Employees", (Perm.EMPLOYEE_VIEW, Perm.COMPENSATION_VIEW)),
    Page("/external-workforce", "External Workforce", (Perm.EXTERNAL_VIEW,)),
    Page("/positions", "Positions & Headcount", (Perm.POSITION_VIEW,)),
    Page("/hiring", "Hiring and Workforce", HIRING_PERMS),
    Page("/budgets", "Budgets & Forecasts", (Perm.BUDGET_VIEW,)),
    Page("/organisation-design", "Organisation & Scenarios", (Perm.EMPLOYEE_VIEW, Perm.SCENARIO_VIEW), company_structure=True),
    # Administration, data reconciliation and reporting share one tab; the UI shows the sections the login may use.
    Page("/administration", "Administration",
         (Perm.IMPORT, Perm.AUDIT_VIEW, Perm.APPROVAL_CONFIG, Perm.ORG_EDIT, Perm.RECONCILE_VIEW, *REPORT_PERMS)),
    Page("/logins", "Logins & Permissions", (Perm.USER_ADMIN,)),
)


def pages_for(role: Role, entity_scoped: bool = False) -> list[dict[str, str]]:
    return [{"path": p.path, "label": p.label} for p in PAGES
            if any(has_permission(role, perm) for perm in p.any_of) and not (entity_scoped and p.company_structure)]
