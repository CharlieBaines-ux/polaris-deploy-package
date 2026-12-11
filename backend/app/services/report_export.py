"""Render a report table (as built for the screen) to CSV, XLSX or PDF. The PDF writer is a small text-only one
(built-in Courier, Latin-1) so exports need no extra dependency."""
import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
NUMERIC = ("number", "money")


def safe_text(v: Any) -> str:
    """Neutralise spreadsheet formula injection in text echoed from uploaded files."""
    s = "" if v is None else str(v)
    return "'" + s if s.startswith(FORMULA_PREFIXES) else s


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(T[\d:.+\-Z]+)?$")


def cell_text(col: dict[str, str], v: Any) -> str:
    """Cell value as text. Only genuine numbers and dates pass through raw: anything else, whatever the column
    type, is neutralised, because it may echo text from uploaded files."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float, Decimal, date, datetime)):
        return str(v)
    s = str(v)
    if col["type"] in NUMERIC and _number(s) is not None and s.lower().lstrip("+-") not in ("nan", "inf", "infinity", "snan"):
        return s
    if col["type"] == "date" and _ISO_DATE.match(s):
        return s
    return safe_text(s)


def to_csv(table: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = table["columns"]
    w.writerow([safe_text(c["label"]) for c in cols])
    for r in table["rows"]:
        w.writerow([cell_text(c, r.get(c["key"])) for c in cols])
    return buf.getvalue()


def _number(v: Any):
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def to_xlsx(table: dict[str, Any]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    cols = table["columns"]
    ws.append([safe_text(c["label"]) for c in cols])
    for r in table["rows"]:
        out = []
        for c in cols:
            v = r.get(c["key"])
            n = _number(v) if c["type"] in NUMERIC and v not in (None, "") and not isinstance(v, bool) else None
            out.append(n if n is not None and n.is_finite() else cell_text(c, v))
        ws.append(out)
    if table.get("notes"):
        ws.append([])
        for n in table["notes"]:
            ws.append([safe_text(n)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------- PDF ----------------
PAGE_W, PAGE_H, MARGIN, FONT, LEAD = 842, 595, 30, 7, 10
CHAR_W = FONT * 0.6  # Courier glyph width; text is clipped to the column, never overflows
MAX_CELL = 60


def _esc(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _widths(cols: list[dict[str, str]], rows: list[list[str]]) -> list[int]:
    chars = [min(MAX_CELL, max([len(c["label"])] + [len(r[i]) for r in rows[:200]] + [3])) for i, c in enumerate(cols)]
    usable = (PAGE_W - 2 * MARGIN) / CHAR_W - 2 * len(cols)
    scale = min(1.0, usable / max(1, sum(chars)))
    return [max(4, int(n * scale)) for n in chars]


def to_pdf(table: dict[str, Any]) -> bytes:
    cols = table["columns"]
    flat = lambda t: " ".join(str(t).split()).replace("\u2212", "-").replace("\u2192", "->")  # noqa: E731
    rows = [[flat(cell_text(c, r.get(c["key"]))) for c in cols] for r in table["rows"]]
    widths = _widths(cols, rows)

    def line(cells: list[str]) -> str:
        parts = []
        for cell, w in zip(cells, widths, strict=True):
            parts.append((cell if len(cell) <= w else cell[: max(1, w - 1)] + "~").ljust(w))
        return "  ".join(parts)

    clip = lambda t: flat(t)[: int((PAGE_W - 2 * MARGIN) / CHAR_W)]  # noqa: E731
    body = [clip(table["title"]), ""]
    body += [clip(n) for n in table.get("notes", [])]
    body += ["", line([c["label"] for c in cols]), "-" * min(190, len(line([c["label"] for c in cols])))]
    body += [line(r) for r in rows]
    if table.get("truncated"):
        body += ["", f"Showing {len(rows)} of {table['total']} rows."]
    per_page = int((PAGE_H - 2 * MARGIN) / LEAD)
    pages = [body[i:i + per_page] for i in range(0, len(body), per_page)] or [[]]

    objs: list[bytes] = []
    add = lambda b: objs.append(b) or len(objs)  # noqa: E731  (returns the 1-based object number)
    add(b"")  # 1: catalog (filled below)
    add(b"")  # 2: pages (filled below)
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")  # fixed pitch keeps columns aligned
    kids = []
    for lines in pages:
        text = ["BT", f"/F1 {FONT} Tf", f"{LEAD} TL", f"{MARGIN} {PAGE_H - MARGIN - FONT} Td"]
        text += [f"({_esc(s)}) '" for s in lines]
        text.append("ET")
        stream = "\n".join(text).encode("latin-1")
        c = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                        b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (PAGE_W, PAGE_H, c, font)))
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
