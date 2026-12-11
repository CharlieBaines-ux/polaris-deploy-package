"""Admin permission centre: list logins, create them with a role and the right kind of scope, change role/scope,
deactivate, reset a password. Admin never gets pay or people data from this."""
import pytest
from sqlalchemy import select

from app.core.permissions import Role
from app.models import AuditEvent, User
from tests.conftest import PASSWORD, auth, make_user

A = "/api/v1"
PW = "a-long-enough-password"


@pytest.fixture
def ad(client, db):
    make_user(db, "admin@x.com", Role.ADMIN)
    return auth(client, "admin@x.com")


def create(client, h, email, role, **scope):
    return client.post(f"{A}/admin/users", headers=h, json={"email": email, "password": PW, "role": role, **scope})


def login(client, email, password=PW):
    r = client.post(f"{A}/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def listing(client, h):
    r = client.get(f"{A}/admin/users", headers=h)
    assert r.status_code == 200, r.text
    return {u["email"]: u for u in r.json()}


# ---------------- creating logins with the right scope kind ----------------
@pytest.mark.parametrize("role,scope", [
    ("hr", {}), ("finance", {}), ("cpo", {}), ("cfo", {}), ("ceo", {}), ("viewer", {}), ("admin", {}),
    ("exco", {"business_unit_codes": ["BU1"]}),
    ("slt", {"division_codes": ["BU1-D"]}),
    ("local_hr", {"legal_entity_codes": ["E-UK"]}), ("local_finance", {"legal_entity_codes": ["E-UK"]}),
])
def test_each_role_can_be_created_with_its_kind_of_scope(client, ad, role, scope):
    assert create(client, ad, f"{role}-new@x.com", role, **scope).status_code == 201


@pytest.mark.parametrize("role,scope,needle", [
    ("slt", {}, "division"),
    ("slt", {"business_unit_codes": ["BU1"]}, "division"),
    ("local_hr", {}, "legal entit"),
    ("exco", {}, "CEO"),
    ("manager", {"business_unit_codes": ["BU1"]}, "Managers do not have access"),
    ("local_finance", {"business_unit_codes": ["BU1"]}, "Only ExCo and managers"),
    ("local_hr", {"legal_entity_codes": ["NOPE"]}, "Unknown legal entity"),
    ("hr", {"legal_entity_codes": ["E-UK"]}, "Only local HR and local finance"),
    ("ceo", {"business_unit_codes": ["BU1"]}, "Only ExCo and managers"),
    ("cpo", {"business_unit_codes": ["BU1"]}, "Only ExCo and managers"),
    ("exco", {"legal_entity_codes": ["E-UK"]}, "Only local HR and local finance"),
    ("exco", {"division_codes": ["BU1-D"]}, "Only an SLT member"),
])
def test_a_scope_that_does_not_fit_the_role_is_refused(client, db, ad, role, scope, needle):
    r = create(client, ad, "n@x.com", role, **scope)
    assert r.status_code == 422 and needle in r.text, r.text
    assert db.scalars(select(User).where(User.email == "n@x.com")).first() is None


def test_listing_shows_role_active_flag_and_scope_codes(client, db, ad):
    create(client, ad, "slt@x.com", "slt", division_codes=["BU1-D"])
    create(client, ad, "lhr@x.com", "local_hr", legal_entity_codes=["E-UK"])
    create(client, ad, "ex@x.com", "exco", business_unit_codes=["BU2"])
    users = listing(client, ad)
    assert users["slt@x.com"]["scope"] == {"business_units": [], "divisions": ["BU1-D"], "legal_entities": []}
    assert users["lhr@x.com"]["scope"]["legal_entities"] == ["E-UK"]
    assert users["ex@x.com"]["scope"]["business_units"] == ["BU2"]
    assert users["slt@x.com"]["role"] == "slt" and users["slt@x.com"]["is_active"] is True
    assert "password_hash" not in str(users)


def test_only_admin_manages_logins(client, db, ad):
    for role in (Role.HR, Role.CPO, Role.EXCO, Role.LOCAL_HR, Role.VIEWER):
        make_user(db, f"{role.value}@x.com", role)
        h = auth(client, f"{role.value}@x.com")
        assert client.get(f"{A}/admin/users", headers=h).status_code == 403
        assert create(client, h, "z@x.com", "viewer").status_code == 403


# ---------------- changing a login ----------------
def test_change_role_and_scope_together(client, db, ad):
    uid = create(client, ad, "p@x.com", "slt", division_codes=["BU1-D"]).json()["id"]
    r = client.patch(f"{A}/admin/users/{uid}", headers=ad,
                     json={"role": "local_hr", "legal_entity_codes": ["E-UK"]})
    assert r.status_code == 200, r.text
    u = listing(client, ad)["p@x.com"]
    assert u["role"] == "local_hr" and u["scope"] == {"business_units": [], "divisions": [], "legal_entities": ["E-UK"]}


def test_changing_role_without_a_fitting_scope_is_refused_and_changes_nothing(client, ad):
    uid = create(client, ad, "p@x.com", "slt", division_codes=["BU1-D"]).json()["id"]
    r = client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"role": "local_hr"})
    assert r.status_code == 422
    u = listing(client, ad)["p@x.com"]
    assert u["role"] == "slt" and u["scope"]["divisions"] == ["BU1-D"]


def test_replace_scope_keeps_the_role(client, ad):
    uid = create(client, ad, "p@x.com", "exco", business_unit_codes=["BU1"]).json()["id"]
    assert client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"business_unit_codes": ["BU2"]}).status_code == 200
    assert listing(client, ad)["p@x.com"]["scope"]["business_units"] == ["BU2"]
    # an ExCo with no business unit would see the whole company by omission: that is the CEO login
    r = client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"business_unit_codes": []})
    assert r.status_code == 422 and "CEO" in r.text
    assert listing(client, ad)["p@x.com"]["scope"]["business_units"] == ["BU2"]


def test_a_changed_scope_takes_effect_on_the_next_request(client, db, ad):
    from tests.conftest import employee_payload
    make_user(db, "hr@x.com", Role.HR)
    hr = auth(client, "hr@x.com")
    for body in (employee_payload("E001"), employee_payload("E003", bu="BU2")):
        assert client.post(f"{A}/employees", json=body, headers=hr).status_code == 201
    uid = create(client, ad, "ex@x.com", "exco", business_unit_codes=["BU1"]).json()["id"]
    ex = login(client, "ex@x.com")
    assert [e["employee_id"] for e in client.get(f"{A}/employees", headers=ex).json()["items"]] == ["E001"]
    client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"business_unit_codes": ["BU2"]})
    assert [e["employee_id"] for e in client.get(f"{A}/employees", headers=ex).json()["items"]] == ["E003"]


def test_deactivated_login_is_locked_out_at_once(client, db, ad):
    uid = create(client, ad, "p@x.com", "viewer").json()["id"]
    h = login(client, "p@x.com")
    assert client.get(f"{A}/auth/me", headers=h).status_code == 200
    assert client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"is_active": False}).status_code == 200
    assert client.get(f"{A}/auth/me", headers=h).status_code == 401
    assert client.post(f"{A}/auth/login", data={"username": "p@x.com", "password": PW}).status_code == 401
    client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"is_active": True})
    assert client.get(f"{A}/auth/me", headers=h).status_code == 200


def test_admin_cannot_lock_itself_out_or_strip_the_last_admin(client, db, ad):
    me = listing(client, ad)["admin@x.com"]["id"]
    assert client.patch(f"{A}/admin/users/{me}", headers=ad, json={"is_active": False}).status_code == 422
    assert client.patch(f"{A}/admin/users/{me}", headers=ad, json={"role": "viewer"}).status_code == 422
    other = create(client, ad, "a2@x.com", "admin").json()["id"]
    assert client.patch(f"{A}/admin/users/{other}", headers=ad, json={"role": "viewer"}).status_code == 200


def test_unknown_user_is_404(client, ad):
    assert client.patch(f"{A}/admin/users/00000000-0000-0000-0000-000000000001", headers=ad,
                        json={"is_active": False}).status_code == 404
    assert client.patch(f"{A}/admin/users/not-a-uuid", headers=ad, json={"is_active": False}).status_code in (404, 422)


# ---------------- passwords ----------------
def test_admin_resets_a_password(client, db, ad):
    uid = create(client, ad, "p@x.com", "viewer").json()["id"]
    assert client.post(f"{A}/admin/users/{uid}/password", headers=ad, json={"password": "short"}).status_code == 422
    r = client.post(f"{A}/admin/users/{uid}/password", headers=ad, json={"password": "another-long-password"})
    assert r.status_code == 200
    assert client.post(f"{A}/auth/login", data={"username": "p@x.com", "password": PW}).status_code == 401
    assert client.post(f"{A}/auth/login", data={"username": "p@x.com", "password": "another-long-password"}).status_code == 200


# ---------------- audit and catalogue ----------------
def test_changes_are_audited_without_secrets(client, db, ad):
    uid = create(client, ad, "p@x.com", "slt", division_codes=["BU1-D"]).json()["id"]
    client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"role": "exco", "business_unit_codes": ["BU1"]})
    client.post(f"{A}/admin/users/{uid}/password", headers=ad, json={"password": "another-long-password"})
    client.patch(f"{A}/admin/users/{uid}", headers=ad, json={"is_active": False})
    actions = [e.action for e in db.scalars(select(AuditEvent).where(AuditEvent.object_type == "user"))]
    assert actions[-4:] == ["create", "update", "password_reset", "update"]
    blob = str([(e.before, e.after) for e in db.scalars(select(AuditEvent).where(AuditEvent.object_type == "user"))])
    assert "another-long-password" not in blob and PW not in blob and "$argon2" not in blob
    upd = [e for e in db.scalars(select(AuditEvent).where(AuditEvent.action == "update", AuditEvent.object_type == "user"))][0]
    assert upd.before["role"] == "slt" and upd.after["role"] == "exco"


def test_role_catalogue_lists_labels_scope_kind_and_permissions(client, ad):
    r = client.get(f"{A}/admin/roles", headers=ad)
    assert r.status_code == 200, r.text
    roles = {x["role"]: x for x in r.json()}
    assert roles["hr"]["label"] == "HR Director" and roles["finance"]["label"] == "Finance Director"
    assert roles["local_hr"]["scope_kind"] == "legal_entity" and roles["slt"]["scope_kind"] == "division"
    assert roles["exco"]["scope_kind"] == "business_unit" and roles["ceo"]["scope_kind"] is None
    assert roles["cpo"]["permissions"] == roles["hr"]["permissions"]
    assert "compensation:view" not in roles["admin"]["permissions"]  # the admin has no pay access
    assert roles["slt"]["scope_required"] is True and roles["exco"]["scope_required"] is True


def test_a_manager_login_cannot_sign_in_or_use_an_old_token(client, db):
    from tests.conftest import PASSWORD
    make_user(db, "old-mgr@x.com", Role.MANAGER, ("BU1",))
    assert client.post(f"{A}/auth/login", data={"username": "old-mgr@x.com", "password": PASSWORD}).status_code == 401
    from app.core.security import create_access_token
    u = db.scalars(select(User).where(User.email == "old-mgr@x.com")).one()
    h = {"Authorization": f"Bearer {create_access_token(str(u.id))}"}
    assert client.get(f"{A}/auth/me", headers=h).status_code == 401


def test_the_role_catalogue_does_not_offer_managers(client, ad):
    assert "manager" not in {r["role"] for r in client.get(f"{A}/admin/roles", headers=ad).json()}
