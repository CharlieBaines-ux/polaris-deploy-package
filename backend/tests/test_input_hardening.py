"""Phase 10 input hardening: xlsx bombs, body size, log redaction, LIKE wildcards."""
import io
import zipfile

import pytest
from openpyxl import Workbook
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient as StarletteClient

from app.services import import_service
from app.services.import_service import ImportFileError, parse_file
from tests.conftest import employee_payload


def _xlsx(sheet_xml_rows: str | None = None) -> bytes:
    wb = Workbook()
    wb.active.append(["employee_id", "name"])
    wb.active.append(["E1", "x"])
    buf = io.BytesIO()
    wb.save(buf)
    if sheet_xml_rows is None:
        return buf.getvalue()
    src = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                text = data.decode()
                start, end = text.index("<sheetData>") + len("<sheetData>"), text.index("</sheetData>")
                data = (text[:start] + sheet_xml_rows + text[end:]).encode()
            z.writestr(info, data)
    return out.getvalue()


def test_xlsx_row_with_more_cells_than_excel_allows_is_rejected():
    bomb = _xlsx('<row r="1">' + "<c/>" * 20_000 + "</row>")
    with pytest.raises(ImportFileError, match="too many cells"):
        parse_file("bomb.xlsx", bomb)


def test_xlsx_decompressed_size_is_counted_not_trusted(monkeypatch):
    monkeypatch.setattr(import_service, "MAX_UNCOMPRESSED", 500)  # real bytes of a normal workbook exceed this
    with pytest.raises(ImportFileError, match="expands beyond"):
        parse_file("ok.xlsx", _xlsx())


def test_normal_xlsx_still_parses():
    assert parse_file("ok.xlsx", _xlsx()) == [{"employee_id": "E1", "name": "x"}]


def test_engine_hides_sql_parameters_in_errors():
    from app.core.database import get_engine
    assert get_engine().hide_parameters is True


def test_body_size_limit_returns_413_before_the_app_runs():
    from app.core.body_limit import BodySizeLimit

    reached = []

    async def endpoint(request):
        reached.append(True)
        await request.body()
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/x", endpoint, methods=["POST"])])
    app.add_middleware(BodySizeLimit, max_bytes=100)
    c = StarletteClient(app)
    assert c.post("/x", content=b"a" * 50).status_code == 200
    assert c.post("/x", content=b"a" * 101).status_code == 413
    chunked = c.post("/x", content=iter([b"a" * 60, b"a" * 60]))  # no content-length: counted while streaming
    assert chunked.status_code == 413


def test_create_app_installs_body_limit():
    from app.core.body_limit import BodySizeLimit
    from app.main import create_app
    assert any(m.cls is BodySizeLimit for m in create_app().user_middleware)


def test_search_treats_percent_and_underscore_literally(client, hr):
    client.post("/api/v1/employees", json=employee_payload(), headers=hr)
    assert client.get("/api/v1/employees?q=%25", headers=hr).json()["total"] == 0
    assert client.get("/api/v1/employees?q=_", headers=hr).json()["total"] == 0


def test_oversized_request_to_real_api_route_gets_413_before_auth(client):
    big = b"x" * (25 * 1024 * 1024 + 1)
    r = client.post("/api/v1/employees", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.headers.get("cache-control") == "no-store"


def test_chunked_oversized_json_to_real_api_route_gets_413(client):
    def chunks():
        for _ in range(26):
            yield b"x" * (1024 * 1024)

    r = client.post("/api/v1/employees", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_encrypted_xlsx_is_a_bad_upload_not_a_server_error():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", b"<worksheet/>")
    raw = bytearray(buf.getvalue())
    for sig, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):  # general-purpose flag: bit 0 = encrypted
        raw[raw.index(sig) + offset] |= 0x01
    with pytest.raises(ImportFileError, match="Encrypted"):
        parse_file("enc.xlsx", bytes(raw))


def test_many_empty_rows_do_not_accumulate_in_memory():
    import tracemalloc

    from app.services.import_service import _scan_sheet

    xml = b'<worksheet xmlns="x"><sheetData>' + b"<row/>" * 300_000 + b"</sheetData></worksheet>"
    tracemalloc.start()
    _scan_sheet(io.BytesIO(xml))
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak < 5 * 1024 * 1024, f"peak {peak} bytes: finished rows are still held"
