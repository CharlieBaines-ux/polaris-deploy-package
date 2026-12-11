import io

from app.core.permissions import Role
from app.services.import_service import TEMPLATES
from tests.conftest import auth, make_user


def csv_bytes(kind, rows):
    cols = TEMPLATES[kind]
    lines = [",".join(cols)] + [",".join(r.get(c, "") for c in cols) for r in rows]
    return "\n".join(lines).encode()


EMP = {"employee_id": "I001", "start_date": "2024-01-01", "contract_type": "permanent",
       "working_pattern": "full_time", "fte": "1.0", "business_unit": "BU1", "division": "BU1-D",
       "department": "BU1-DEP", "legal_entity": "E-UK", "country": "GB", "work_location": "LON",
       "cost_centre": "CC1", "job_title": "Analyst", "grade": "G5", "base_salary": "50000", "currency_code": "GBP"}


def upload(client, h, kind, data, name="f.csv"):
    return client.post(f"/api/v1/imports/{kind}/preview", headers=h, files={"file": (name, io.BytesIO(data))})


def test_valid_employee_import_previews_then_commits(client, hr):
    r = upload(client, hr, "employees", csv_bytes("employees", [EMP, {**EMP, "employee_id": "I002", "manager_employee_id": "I001"}]))
    assert r.status_code == 201 and r.json()["error_count"] == 0
    # nothing written yet
    assert client.get("/api/v1/employees/I001", headers=hr).status_code == 404
    c = client.post(f"/api/v1/imports/jobs/{r.json()['job_id']}/commit", headers=hr)
    assert c.status_code == 200 and c.json()["status"] == "committed"
    assert client.get("/api/v1/employees/I002?as_at=2024-02-01", headers=hr).json()["manager_id"] == "I001"
    assert client.post(f"/api/v1/imports/jobs/{r.json()['job_id']}/commit", headers=hr).status_code == 409


def test_row_level_errors_block_commit_and_nothing_is_written(client, hr):
    data = csv_bytes("employees", [EMP, {**EMP, "employee_id": "I002", "business_unit": "NOPE"},
                                   {**EMP, "employee_id": "I003", "fte": "abc"}, {**EMP}])
    j = upload(client, hr, "employees", data).json()
    assert j["error_count"] == 3
    assert {e["row"] for e in j["errors"]} == {3, 4, 5}
    assert client.post(f"/api/v1/imports/jobs/{j['job_id']}/commit", headers=hr).status_code == 422
    assert client.get("/api/v1/employees/I001", headers=hr).status_code == 404
    rep = client.get(f"/api/v1/imports/jobs/{j['job_id']}/errors.csv", headers=hr)
    assert rep.text.startswith("row,field,message")


def test_existing_records_are_never_silently_overwritten(client, hr):
    j = upload(client, hr, "employees", csv_bytes("employees", [EMP])).json()
    client.post(f"/api/v1/imports/jobs/{j['job_id']}/commit", headers=hr)
    again = upload(client, hr, "employees", csv_bytes("employees", [{**EMP, "job_title": "Changed"}])).json()
    assert again["error_count"] == 1 and "already exists" in again["errors"][0]["message"]


def test_wrong_headers_and_file_types_rejected(client, hr):
    assert upload(client, hr, "employees", b"foo,bar\n1,2\n").status_code == 422
    assert upload(client, hr, "employees", b"x", name="f.exe").status_code == 422
    assert upload(client, hr, "bogus", b"x").status_code == 404


def test_position_import_and_template(client, hr):
    row = {"position_id": "PI1", "status": "approved", "effective_from": "2024-01-01", "business_unit": "BU1",
           "division": "BU1-D", "department": "BU1-DEP", "legal_entity": "E-UK", "country": "GB",
           "work_location": "LON", "cost_centre": "CC1", "job_title": "Analyst", "grade": "G5",
           "approved_fte": "1", "currency_code": "GBP"}
    j = upload(client, hr, "positions", csv_bytes("positions", [row])).json()
    assert j["error_count"] == 0
    client.post(f"/api/v1/imports/jobs/{j['job_id']}/commit", headers=hr)
    assert client.get("/api/v1/positions/PI1?as_at=2024-02-01", headers=hr).json()["status"] == "approved"
    assert client.get("/api/v1/imports/positions/template", headers=hr).text.startswith("position_id,")


def test_xlsx_supported(client, hr):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(TEMPLATES["employees"])
    ws.append([EMP.get(c, "") for c in TEMPLATES["employees"]])
    buf = io.BytesIO()
    wb.save(buf)
    r = upload(client, hr, "employees", buf.getvalue(), name="f.xlsx")
    assert r.status_code == 201 and r.json()["error_count"] == 0


def test_only_import_permission_can_upload(client, db):
    make_user(db, "f@x.com", Role.FINANCE)
    r = upload(client, auth(client, "f@x.com"), "employees", csv_bytes("employees", [EMP]))
    assert r.status_code == 403


def test_approved_position_import_is_refused_once_headcount_approval_is_in_force(client, db, hr):
    from tests.conftest import _ensure_users
    _ensure_users(client, db)  # installs the default approval policies
    row = {"position_id": "PI2", "status": "approved", "effective_from": "2024-01-01", "business_unit": "BU1",
           "division": "BU1-D", "department": "BU1-DEP", "legal_entity": "E-UK", "country": "GB",
           "work_location": "LON", "cost_centre": "CC1", "job_title": "Analyst", "grade": "G5",
           "approved_fte": "1", "currency_code": "GBP"}
    j = upload(client, hr, "positions", csv_bytes("positions", [row])).json()
    assert j["error_count"] == 1 and "Headcount approval" in j["errors"][0]["message"]
    ok = upload(client, hr, "positions", csv_bytes("positions", [{**row, "status": "proposed"}])).json()
    assert ok["error_count"] == 0
