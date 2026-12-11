from datetime import date

import pytest

from app.core.permissions import Role
from tests.conftest import approve_all, approve_via_workflow, auth, make_user, raise_request, second_hr
from tests.test_approvals import offer_body, offer_submit
from tests.test_positions import pos_payload

A = "/api/v1"
R = f"{A}/recruitment"
TODAY = date.today().isoformat()
TERMS = {"proposed_salary": "55000", "currency_code": "GBP", "contract_type": "permanent",
         "start_date": "2024-06-01", "bonus_target": "5000", "benefits_cost": "2000"}


@pytest.fixture
def pos(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P001")
    return hr


def open_vacancy(client, h, **over):
    body = {"position_id": "P001", "fte": "1.0", "target_start_date": "2024-06-01", **over}
    r = client.post(f"{R}/vacancies", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def to_preferred(client, h, ref="VAC-00001", name="A. Candidate"):
    client.post(f"{R}/vacancies/{ref}/initiate", headers=h)
    c = client.post(f"{R}/vacancies/{ref}/candidates", json={"name": name}, headers=h).json()
    for stage in ("interview", "preferred"):
        r = client.post(f"{R}/candidates/{c['candidate_ref']}/stage", json={"stage": stage}, headers=h)
        assert r.status_code == 200, r.text
    return c["candidate_ref"]


def issued_offer(client, db, h, cand):
    r = client.post(f"{R}/candidates/{cand}/offer", json=TERMS, headers=h)
    assert r.status_code == 201, r.text
    ref = r.json()["offer_ref"]
    approve_all(client, db, offer_submit(client, h, ref))
    assert client.post(f"{A}/offers/{ref}/issue", headers=h).status_code == 422  # the requester cannot issue
    assert client.post(f"{A}/offers/{ref}/issue", headers=second_hr(client, db)).status_code == 200
    return ref


# ---- vacancies ----
def test_vacancy_needs_an_approved_position(client, hr):
    client.post(f"{A}/positions", json=pos_payload(), headers=hr)  # proposed only
    r = client.post(f"{R}/vacancies", json={"position_id": "P001", "fte": "1.0"}, headers=hr)
    assert r.status_code == 422 and "approved" in r.text


def test_vacancies_cannot_exceed_vacant_fte(client, pos):
    open_vacancy(client, pos)
    r = client.post(f"{R}/vacancies", json={"position_id": "P001", "fte": "0.5"}, headers=pos)
    assert r.status_code == 422 and "vacant" in r.text
    client.post(f"{R}/vacancies/VAC-00001/cancel", json={"reason": "role changed"}, headers=pos)
    assert client.post(f"{R}/vacancies", json={"position_id": "P001", "fte": "0.5"}, headers=pos).status_code == 201


def test_candidates_only_after_recruitment_initiated_and_stages_are_sequential(client, pos):
    open_vacancy(client, pos)
    assert client.post(f"{R}/vacancies/VAC-00001/candidates", json={"name": "X"}, headers=pos).status_code == 422
    client.post(f"{R}/vacancies/VAC-00001/initiate", headers=pos)
    c = client.post(f"{R}/vacancies/VAC-00001/candidates", json={"name": "X"}, headers=pos).json()
    assert c["stage"] == "shortlist"
    skip = client.post(f"{R}/candidates/{c['candidate_ref']}/stage", json={"stage": "preferred"}, headers=pos)
    assert skip.status_code == 422
    assert client.post(f"{R}/candidates/{c['candidate_ref']}/stage", json={"stage": "rejected", "reason": "no"},
                       headers=pos).json()["stage"] == "rejected"
    assert client.post(f"{R}/candidates/{c['candidate_ref']}/stage", json={"stage": "interview"},
                       headers=pos).status_code == 422  # terminal


def test_offer_only_for_preferred_candidate_and_stage_follows_offer(client, db, pos):
    open_vacancy(client, pos)
    client.post(f"{R}/vacancies/VAC-00001/initiate", headers=pos)
    c = client.post(f"{R}/vacancies/VAC-00001/candidates", json={"name": "A"}, headers=pos).json()["candidate_ref"]
    assert client.post(f"{R}/candidates/{c}/offer", json=TERMS, headers=pos).status_code == 422
    for s in ("interview", "preferred"):
        client.post(f"{R}/candidates/{c}/stage", json={"stage": s}, headers=pos)
    ref = client.post(f"{R}/candidates/{c}/offer", json=TERMS, headers=pos).json()["offer_ref"]
    stage = lambda: client.get(f"{R}/vacancies/VAC-00001", headers=pos).json()["candidates"][0]["stage"]  # noqa: E731
    assert stage() == "offer_approval"
    approve_all(client, db, offer_submit(client, pos, ref))
    assert stage() == "offer_authorised"
    client.post(f"{A}/offers/{ref}/issue", headers=second_hr(client, db))
    assert stage() == "offer_issued"


# ---- accept / decline ----
def test_accept_requires_an_issued_offer_and_creates_pending_starter(client, db, pos):
    open_vacancy(client, pos)
    cand = to_preferred(client, pos)
    ref = issued_offer(client, db, pos, cand)
    s = client.post(f"{A}/offers/{ref}/accept", json={"accepted_on": TODAY, "acceptance_ref": "LTR-1"}, headers=second_hr(client, db))
    assert s.status_code == 200, s.text
    st = client.get(f"{A}/starters", headers=pos).json()
    assert len(st) == 1 and st[0]["status"] == "pending" and st[0]["employee_id"] is None
    assert st[0]["expected_start_date"] == "2024-06-01" and st[0]["acceptance_ref"] == "LTR-1" and st[0]["position_id"] == "P001"
    assert client.post(f"{A}/offers/{ref}/accept", json={"accepted_on": TODAY, "acceptance_ref": "LTR-1"}, headers=second_hr(client, db)).status_code == 422


def test_cannot_accept_an_unissued_offer(client, db, pos):
    open_vacancy(client, pos)
    cand = to_preferred(client, pos)
    ref = client.post(f"{R}/candidates/{cand}/offer", json=TERMS, headers=pos).json()["offer_ref"]
    assert client.post(f"{A}/offers/{ref}/accept", json={"accepted_on": TODAY, "acceptance_ref": "LTR-1"}, headers=second_hr(client, db)).status_code == 422


def test_decline_creates_no_starter_and_reopens_the_seat(client, db, pos):
    open_vacancy(client, pos)
    ref = issued_offer(client, db, pos, to_preferred(client, pos))
    assert client.post(f"{A}/offers/{ref}/decline", json={"reason": "took another job"}, headers=second_hr(client, db)).status_code == 200
    assert client.get(f"{A}/starters", headers=pos).json() == []
    v = client.get(f"{R}/vacancies/VAC-00001", headers=pos).json()
    assert v["status"] == "open" and v["candidates"][0]["stage"] == "declined"


# ---- starter -> employee ----
def accepted_starter(client, db, h):
    open_vacancy(client, h)
    ref = issued_offer(client, db, h, to_preferred(client, h))
    client.post(f"{A}/offers/{ref}/accept", json={"accepted_on": TODAY, "acceptance_ref": "LTR-1"},
                headers=second_hr(client, db))
    return client.get(f"{A}/starters", headers=h).json()[0]["starter_ref"]


COMMENCE = {"actual_start_date": TODAY, "fte": "1.0", "working_pattern": "full_time"}


def test_commencement_needs_an_assigned_unique_employee_id(client, db, pos):
    s = accepted_starter(client, db, pos)
    assert client.post(f"{A}/starters/{s}/commence", json=COMMENCE, headers=pos).status_code == 422
    client.post(f"{A}/employees", headers=pos, json={
        "employee_id": "E900", "start_date": "2023-01-01", "contract_type": "permanent", "working_pattern": "full_time",
        "fte": "1.0", "assignment": {"business_unit": "BU2", "division": "BU2-D", "department": "BU2-DEP",
                                      "legal_entity": "E-UK", "country": "GB", "work_location": "LON",
                                      "cost_centre": "CC1", "job_title": "x", "grade": "G5"}})
    assert client.post(f"{A}/starters/{s}/employee-id", json={"employee_id": "E900"}, headers=pos).status_code == 422
    assert client.post(f"{A}/starters/{s}/employee-id", json={"employee_id": "E777"}, headers=pos).status_code == 200


def test_commencement_creates_employee_occupies_position_and_fills_vacancy(client, db, pos):
    s = accepted_starter(client, db, pos)
    client.post(f"{A}/starters/{s}/employee-id", json={"employee_id": "E777"}, headers=pos)
    r = client.post(f"{A}/starters/{s}/commence", json=COMMENCE, headers=pos)
    assert r.status_code == 200, r.text
    e = client.get(f"{A}/employees/E777?as_at={TODAY}", headers=pos).json()
    assert e["position_id"] == "P001" and e["business_unit"] == "BU1" and e["salary"]["base_salary"] == "55000.00"
    p = client.get(f"{A}/positions/P001?as_at={TODAY}", headers=pos).json()
    assert p["occupants"] == ["E777"] and p["effective_status"] == "occupied"
    v = client.get(f"{R}/vacancies/VAC-00001", headers=pos).json()
    assert v["status"] == "filled" and v["candidates"][0]["stage"] == "started"
    cost = client.get(f"{A}/costs/employees/E777?as_at={TODAY}&currency=GBP", headers=pos).json()
    assert {l["component"]: l["actual_amount"] for l in cost["lines"]}["target_bonus"] == "5000.00"
    assert client.get(f"{A}/starters", headers=pos).json()[0]["status"] == "active"
    assert client.post(f"{A}/starters/{s}/commence", json=COMMENCE, headers=pos).status_code == 422  # once only


def test_commencement_cannot_precede_acceptance_or_over_occupy(client, db, pos):
    s = accepted_starter(client, db, pos)
    client.post(f"{A}/starters/{s}/employee-id", json={"employee_id": "E777"}, headers=pos)
    early = client.post(f"{A}/starters/{s}/commence", json={**COMMENCE, "actual_start_date": "2024-04-01"}, headers=pos)
    assert early.status_code == 422
    big = client.post(f"{A}/starters/{s}/commence", json={**COMMENCE, "fte": "1.2"}, headers=pos)
    assert big.status_code == 422  # exceeds the position's approved FTE


# ---- access ----
@pytest.mark.usefixtures("slt_without_pay")
def test_scoped_leader_sees_only_own_bu_and_no_spend(client, db, pos):
    open_vacancy(client, pos)
    client.post(f"{R}/vacancies/VAC-00001/costs", headers=pos,
                json={"kind": "agency_fee", "amount": "9000", "currency_code": "GBP", "incurred_on": "2024-05-01"})
    make_user(db, "slt2@x.com", Role.SLT, ("BU2",))
    make_user(db, "slt1@x.com", Role.SLT, ("BU1",))
    other, own = auth(client, "slt2@x.com"), auth(client, "slt1@x.com")
    assert client.get(f"{R}/vacancies", headers=other).json() == []
    assert client.get(f"{R}/vacancies/VAC-00001", headers=other).status_code == 404
    assert [v["vacancy_ref"] for v in client.get(f"{R}/vacancies", headers=own).json()] == ["VAC-00001"]
    assert client.get(f"{R}/vacancies/VAC-00001/costs", headers=own).status_code == 403
    assert client.post(f"{R}/vacancies", json={"position_id": "P001", "fte": "0.1"}, headers=own).status_code == 403


def test_dashboard_reports_open_vacancies(client, db, pos):
    open_vacancy(client, pos)
    d = client.get(f"{A}/dashboard/executive?as_at=2026-11-23", headers=pos).json()
    assert d["recruitment"]["open_vacancies"] == 1 and float(d["recruitment"]["open_vacancy_fte"]) == 1.0
    assert "open_vacancies" not in d["unavailable"]


# ---- review fixes: state machine and FTE ----
def test_declined_candidate_is_terminal_and_seat_can_be_offered_to_someone_else(client, db, pos):
    open_vacancy(client, pos)
    ref = issued_offer(client, db, pos, to_preferred(client, pos))
    client.post(f"{A}/offers/{ref}/decline", json={"reason": "no"}, headers=second_hr(client, db))
    cands = client.get(f"{R}/vacancies/VAC-00001", headers=pos).json()["candidates"]
    assert cands[0]["stage"] == "declined" and cands[0]["offer_ref"] is None
    nxt = client.post(f"{R}/vacancies/VAC-00001/candidates", json={"name": "B"}, headers=pos).json()["candidate_ref"]
    for s in ("interview", "preferred"):
        client.post(f"{R}/candidates/{nxt}/stage", json={"stage": s}, headers=pos)
    assert client.post(f"{R}/candidates/{nxt}/offer", json=TERMS, headers=pos).status_code == 201


def test_cancelling_a_starter_releases_the_candidate(client, db, pos):
    s = accepted_starter(client, db, pos)
    client.post(f"{A}/starters/{s}/cancel", json={"reason": "changed mind"}, headers=pos)
    c = client.get(f"{R}/vacancies/VAC-00001", headers=pos).json()["candidates"][0]
    assert c["stage"] == "withdrawn" and c["offer_ref"] is None


def test_cannot_cancel_a_vacancy_with_a_live_offer(client, db, pos):
    open_vacancy(client, pos)
    issued_offer(client, db, pos, to_preferred(client, pos))
    r = client.post(f"{R}/vacancies/VAC-00001/cancel", json={"reason": "x"}, headers=pos)
    assert r.status_code == 422 and "OFR-" in r.text


def test_future_dated_commencement_is_refused(client, db, pos):
    s = accepted_starter(client, db, pos)
    client.post(f"{A}/starters/{s}/employee-id", json={"employee_id": "E777"}, headers=pos)
    r = client.post(f"{A}/starters/{s}/commence", json={**COMMENCE, "actual_start_date": "2999-01-01"}, headers=pos)
    assert r.status_code == 422


def test_partial_fill_keeps_vacancy_open_and_caps_the_remainder(client, db, pos):
    s = accepted_starter(client, db, pos)
    client.post(f"{A}/starters/{s}/employee-id", json={"employee_id": "E777"}, headers=pos)
    assert client.post(f"{A}/starters/{s}/commence", json={**COMMENCE, "fte": "0.6"}, headers=pos).status_code == 200
    v = client.get(f"{R}/vacancies/VAC-00001", headers=pos).json()
    assert v["fte"] == "1.000" and float(v["remaining_fte"]) == 0.4 and v["status"] == "open"


def test_admin_audit_log_never_shows_offer_or_spend_amounts(client, db, pos):
    open_vacancy(client, pos)
    client.post(f"{R}/vacancies/VAC-00001/costs", headers=pos,
                json={"kind": "agency_fee", "amount": "9876", "currency_code": "GBP", "incurred_on": "2024-05-01"})
    to_preferred(client, pos)
    client.post(f"{R}/candidates/CAN-00001/offer", json={**TERMS, "proposed_salary": "54321"}, headers=pos)
    make_user(db, "adm@x.com", Role.ADMIN)
    text = client.get(f"{A}/admin/audit", headers=auth(client, "adm@x.com")).text
    assert "9876" not in text and "54321" not in text


def test_offer_outcome_needs_a_different_person_evidence_and_sane_dates(client, db, pos):
    open_vacancy(client, pos)
    ref = issued_offer(client, db, pos, to_preferred(client, pos))
    hr2 = second_hr(client, db)
    same = client.post(f"{A}/offers/{ref}/accept", json={"acceptance_ref": "LTR-1"}, headers=pos)
    assert same.status_code == 422 and "raised the offer" in same.text
    assert client.post(f"{A}/offers/{ref}/decline", json={"reason": "x"}, headers=pos).status_code == 422
    assert client.post(f"{A}/offers/{ref}/accept", json={"accepted_on": TODAY}, headers=hr2).status_code == 422  # no evidence
    assert client.post(f"{A}/offers/{ref}/accept", json={"accepted_on": "2024-05-01", "acceptance_ref": "L"}, headers=hr2).status_code == 422  # before issue
    assert client.post(f"{A}/offers/{ref}/accept", json={"accepted_on": "2999-01-01", "acceptance_ref": "L"}, headers=hr2).status_code == 422
    assert client.post(f"{A}/offers/{ref}/accept", json={"acceptance_ref": "LTR-9"}, headers=hr2).status_code == 200


# ---- the flow hands over by itself: an approved role is already waiting in recruitment ----
def test_approving_a_new_role_opens_its_vacancy(client, pos):
    vs = client.get(f"{R}/vacancies", headers=pos).json()
    assert [(v["position_id"], v["fte"], v["auto_opened"], v["initiated_on"]) for v in vs] == [("P001", "1.000", True, None)]


def test_opening_a_vacancy_takes_over_the_automatic_one(client, pos):
    v = open_vacancy(client, pos, fte="0.5")
    vs = client.get(f"{R}/vacancies", headers=pos).json()
    assert len(vs) == 1 and vs[0]["vacancy_ref"] == v["vacancy_ref"] and vs[0]["fte"] == "0.500" and not vs[0]["auto_opened"]


def test_pipeline_shows_each_position_with_its_stage(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload("P001"), headers=hr)
    client.post(f"{A}/positions", json=pos_payload("P002"), headers=hr)
    raise_request(client, db, hr, "headcount", "P002")
    client.post(f"{A}/positions", json=pos_payload("P003"), headers=hr)
    approve_via_workflow(client, db, hr, "headcount", "P003")
    stages = {r["position_id"]: (r["stage"], r["vacancy_ref"] is not None) for r in client.get(f"{R}/pipeline", headers=hr).json()}
    assert stages == {"P001": ("proposed", False), "P002": ("role_approval", False), "P003": ("vacancy", True)}


def test_pipeline_shows_only_positions_in_the_callers_scope(client, db, hr):
    client.post(f"{A}/positions", json=pos_payload("P001", bu="BU1"), headers=hr)
    client.post(f"{A}/positions", json=pos_payload("P002", bu="BU2"), headers=hr)
    make_user(db, "slt-bu1@x.com", Role.SLT, ("BU1",))
    rows = client.get(f"{R}/pipeline", headers=auth(client, "slt-bu1@x.com")).json()
    assert [r["position_id"] for r in rows] == ["P001"]


def test_offer_is_raised_straight_from_a_vacancy_with_just_a_name(client, db, pos):
    v = open_vacancy(client, pos)  # not initiated, no candidates: there is no applicant tracking
    r = client.post(f"{R}/vacancies/{v['vacancy_ref']}/offer", headers=pos, json={**TERMS, "candidate_name": "Alex Doe"})
    assert r.status_code == 201, r.text
    assert r.json()["candidate_name"] == "Alex Doe" and r.json()["status"] == "draft"
    assert client.get(f"{R}/vacancies/{v['vacancy_ref']}", headers=pos).json()["initiated_on"] is not None
