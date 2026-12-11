"""Role -> permission matrix. Scope (which org units) is enforced separately."""
from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    HR = "hr"  # HR Director
    FINANCE = "finance"  # Finance Director
    LOCAL_HR = "local_hr"  # a watered-down HR view of the legal entities they are responsible for
    LOCAL_FINANCE = "local_finance"  # a watered-down finance view of the legal entities they are responsible for
    CPO = "cpo"  # Chief People Officer: as HR Director
    CFO = "cfo"  # Chief Financial Officer: as Finance Director
    CEO = "ceo"  # sees everything ExCo can see, company-wide
    EXCO = "exco"  # the chiefs; each manages a business unit
    SLT = "slt"
    MANAGER = "manager"
    VIEWER = "viewer"


class Perm(StrEnum):
    EMPLOYEE_VIEW = "employee:view"
    EMPLOYEE_EDIT = "employee:edit"
    COMPENSATION_VIEW = "compensation:view"
    COMPENSATION_EDIT = "compensation:edit"
    ORG_VIEW = "org:view"
    ORG_EDIT = "org:edit"
    EXPORT = "export"
    AUDIT_VIEW = "audit:view"
    USER_ADMIN = "user:admin"
    POSITION_VIEW = "position:view"
    POSITION_EDIT = "position:edit"
    POSITION_APPROVE = "position:approve"
    IMPORT = "import"
    FX_EDIT = "fx:edit"
    COST_RULE_EDIT = "cost_rule:edit"
    COST_RULE_VALIDATE = "cost_rule:validate"
    COST_OVERRIDE = "cost:override"
    COST_COMPONENT_EDIT = "cost_component:edit"
    EXTERNAL_VIEW = "external:view"
    EXTERNAL_EDIT = "external:edit"
    APPROVAL_REQUEST = "approval:request"
    APPROVAL_ACT = "approval:act"
    APPROVAL_CONFIG = "approval:config"
    OFFER_VIEW = "offer:view"
    OFFER_EDIT = "offer:edit"
    OFFER_ISSUE = "offer:issue"
    RECRUITMENT_VIEW = "recruitment:view"
    RECRUITMENT_EDIT = "recruitment:edit"
    BUDGET_VIEW = "budget:view"
    BUDGET_EDIT = "budget:edit"
    RECONCILE_VIEW = "reconcile:view"
    SCENARIO_VIEW = "scenario:view"
    SCENARIO_EDIT = "scenario:edit"
    ORG_DESIGN_VIEW = "org_design:view"
    ORG_DESIGN_EDIT = "org_design:edit"


ROLE_PERMISSIONS: dict[Role, frozenset[Perm]] = {
    Role.ADMIN: frozenset({Perm.ORG_VIEW, Perm.ORG_EDIT, Perm.AUDIT_VIEW, Perm.USER_ADMIN, Perm.APPROVAL_CONFIG}),
    Role.HR: frozenset(
        {Perm.EMPLOYEE_VIEW, Perm.EMPLOYEE_EDIT, Perm.COMPENSATION_VIEW, Perm.COMPENSATION_EDIT,
         Perm.ORG_VIEW, Perm.ORG_EDIT, Perm.EXPORT, Perm.POSITION_VIEW, Perm.POSITION_EDIT,
         Perm.POSITION_APPROVE, Perm.IMPORT, Perm.COST_COMPONENT_EDIT, Perm.EXTERNAL_VIEW,
         Perm.EXTERNAL_EDIT, Perm.APPROVAL_REQUEST, Perm.APPROVAL_ACT, Perm.OFFER_VIEW, Perm.OFFER_EDIT, Perm.OFFER_ISSUE,
         Perm.RECRUITMENT_VIEW, Perm.RECRUITMENT_EDIT, Perm.BUDGET_VIEW, Perm.RECONCILE_VIEW, Perm.SCENARIO_VIEW, Perm.SCENARIO_EDIT,
         Perm.ORG_DESIGN_VIEW, Perm.ORG_DESIGN_EDIT}
    ),
    Role.FINANCE: frozenset(
        {Perm.EMPLOYEE_VIEW, Perm.COMPENSATION_VIEW, Perm.ORG_VIEW, Perm.EXPORT, Perm.POSITION_VIEW,
         Perm.FX_EDIT, Perm.COST_RULE_EDIT, Perm.COST_RULE_VALIDATE, Perm.COST_OVERRIDE,
         Perm.COST_COMPONENT_EDIT, Perm.EXTERNAL_VIEW, Perm.EXTERNAL_EDIT, Perm.APPROVAL_REQUEST, Perm.APPROVAL_ACT,
         Perm.OFFER_VIEW, Perm.RECRUITMENT_VIEW, Perm.BUDGET_VIEW, Perm.BUDGET_EDIT, Perm.RECONCILE_VIEW, Perm.SCENARIO_VIEW, Perm.SCENARIO_EDIT,
         Perm.ORG_DESIGN_VIEW}
    ),
    Role.LOCAL_HR: frozenset(
        {Perm.EMPLOYEE_VIEW, Perm.EMPLOYEE_EDIT, Perm.COMPENSATION_VIEW, Perm.COMPENSATION_EDIT, Perm.ORG_VIEW,
         Perm.EXPORT, Perm.POSITION_VIEW, Perm.POSITION_EDIT, Perm.EXTERNAL_VIEW, Perm.APPROVAL_REQUEST,
         Perm.OFFER_VIEW, Perm.OFFER_EDIT, Perm.RECRUITMENT_VIEW, Perm.RECRUITMENT_EDIT}),
    Role.LOCAL_FINANCE: frozenset(
        {Perm.EMPLOYEE_VIEW, Perm.COMPENSATION_VIEW, Perm.ORG_VIEW, Perm.EXPORT, Perm.POSITION_VIEW,
         Perm.EXTERNAL_VIEW, Perm.OFFER_VIEW, Perm.RECRUITMENT_VIEW, Perm.BUDGET_VIEW}),
    Role.EXCO: frozenset({Perm.EMPLOYEE_VIEW, Perm.COMPENSATION_VIEW, Perm.ORG_VIEW, Perm.EXPORT, Perm.POSITION_VIEW, Perm.EXTERNAL_VIEW,
                       Perm.APPROVAL_ACT, Perm.OFFER_VIEW, Perm.RECRUITMENT_VIEW, Perm.BUDGET_VIEW, Perm.SCENARIO_VIEW, Perm.ORG_DESIGN_VIEW}),
    # SLT: full view of the division they manage, pay included (user ruling 26 Nov 2026).
    Role.SLT: frozenset({Perm.EMPLOYEE_VIEW, Perm.COMPENSATION_VIEW, Perm.ORG_VIEW, Perm.POSITION_VIEW, Perm.EXTERNAL_VIEW,
                         Perm.APPROVAL_REQUEST, Perm.APPROVAL_ACT, Perm.OFFER_VIEW, Perm.RECRUITMENT_VIEW}),
    # Managers do not use Polaris (user ruling 26 Nov 2026): the role is kept only so old records still load. It holds
    # nothing, cannot sign in and cannot be given to a login; the hiring-manager approval step is covered by SLT or HR.
    Role.MANAGER: frozenset(),
    Role.VIEWER: frozenset({Perm.ORG_VIEW}),
}
# The chiefs hold exactly their department head's permissions (and sit on the same approval steps).
ROLE_PERMISSIONS[Role.CPO] = ROLE_PERMISSIONS[Role.HR]
ROLE_PERMISSIONS[Role.CFO] = ROLE_PERMISSIONS[Role.FINANCE]
ROLE_PERMISSIONS[Role.CEO] = ROLE_PERMISSIONS[Role.EXCO]

# Approval steps are written in the five workflow roles; these logins take the step of the role they match.
APPROVAL_ROLE: dict[str, str] = {"cpo": "hr", "cfo": "finance", "ceo": "exco"}


def approval_role(role: str) -> str:
    """The workflow role a login acts as on an approval step (the CPO is HR, the CFO Finance, the CEO ExCo)."""
    return APPROVAL_ROLE.get(role, role)

ROLE_LABELS: dict[Role, str] = {
    Role.ADMIN: "Administrator", Role.HR: "HR Director", Role.LOCAL_HR: "Local HR", Role.FINANCE: "Finance Director",
    Role.LOCAL_FINANCE: "Local Finance", Role.CPO: "Chief People Officer", Role.CFO: "Chief Financial Officer",
    Role.CEO: "CEO", Role.EXCO: "ExCo (business unit)", Role.SLT: "SLT (division)", Role.MANAGER: "Manager (no access)",
    Role.VIEWER: "Viewer",
}
# What a login's scope is made of: None = company-wide. Local HR/finance: legal entities; ExCo/managers: business
# units; SLT: divisions. Required = the login sees nothing without one.
NO_ACCESS_ROLES = frozenset({Role.MANAGER})  # cannot sign in or be given to a login
ROLE_SCOPE_KIND: dict[Role, str | None] = {
    Role.LOCAL_HR: "legal_entity", Role.LOCAL_FINANCE: "legal_entity", Role.EXCO: "business_unit",
    Role.SLT: "division",
}
# An ExCo login needs its business units: with none it would see the whole company, which is the CEO login.
SCOPE_REQUIRED = frozenset({Role.LOCAL_HR, Role.LOCAL_FINANCE, Role.SLT, Role.EXCO})

# Roles whose employee access is limited to their assigned scope.
SCOPED_ROLES = frozenset({Role.SLT, Role.MANAGER, Role.LOCAL_HR, Role.LOCAL_FINANCE})


def is_scoped(role: Role, scope) -> bool:
    """SLT members (a division) and managers (business units) are always limited to what they were assigned. An ExCo
    user manages a business unit: limited to the ones they were given (a CCO covering one BU); with none they see the
    whole company. ``scope`` is a ``Scope`` (or a set of business unit ids)."""
    whole_bus = getattr(scope, "bu_ids", scope)
    return role in SCOPED_ROLES or (role == Role.EXCO and bool(whole_bus))


def has_permission(role: Role, perm: Perm) -> bool:
    return perm in ROLE_PERMISSIONS.get(role, frozenset())
