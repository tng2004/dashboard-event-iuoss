"""Module Chứng nhận (đợt chứng nhận cho workshop / sự kiện khác): phân quyền, tự định vị chỗ ghi chữ trên PDF,
nhập danh sách CSV / Excel, tạo hàng loạt, ZIP, tra cứu công khai, gửi email (SMTP giả)."""
import ctypes
import io
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="album-cb-test-"))
os.environ.setdefault("DB_URL", f"sqlite:///{(_TMP / 'album.db').as_posix()}")
for key, value in {"MEDIA_DIR": _TMP / "media", "UPLOAD_DIR": _TMP / "uploads", "CERT_DIR": _TMP / "certs",
                   "VISITS_FILE": _TMP / "visits.json", "SESSIONS_FILE": _TMP / "sessions.json",
                   "RESTART_FLAG": _TMP / "restart.request"}.items():
    os.environ.setdefault(key, str(value))
os.environ.setdefault("SECRET_KEY", "khoa-chi-dung-cho-test")
os.environ.setdefault("CONFIG_CACHE_TTL", "0")
os.environ.setdefault("ADMIN_HOST", "")
os.environ.setdefault("LANDING_EVENT", "")

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import certbatch, certgen, certlocate, permissions  # noqa: E402
from app import db as database  # noqa: E402
from app.db import AdminRole, AdminUser, AdminUserRole  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_code  # noqa: E402

pytestmark = pytest.mark.skipif(not certgen.pdf_supported(), reason="cần pypdfium2")


@pytest.fixture(scope="module", autouse=True)
def setup_env():
    db_file = database.engine.url.database
    if db_file:
        Path(db_file).parent.mkdir(parents=True, exist_ok=True)
    database.init_db()
    permissions.ensure_defaults()
    with database.SessionLocal.begin() as db:
        roles = {r.name: r for r in db.scalars(select(AdminRole))}
        if "Chứng nhận – test" not in roles:
            role = AdminRole(name="Chứng nhận – test", description="", permissions="cert.batches", is_system=False)
            db.add(role)
            db.flush()
            roles[role.name] = role
        for username, role in (("certman", "Chứng nhận – test"), ("counter", "Nhân viên quầy")):
            if not db.scalar(select(AdminUser).where(AdminUser.username == username)):
                user = AdminUser(username=username, full_name=username, password_hash=hash_code("mat-khau-123"))
                db.add(user)
                db.flush()
                db.add(AdminUserRole(admin_id=user.id, role_id=roles[role].id))
    yield
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def login(client, username) -> dict:
    r = client.post("/api/admin/login", json={"username": username, "password": "mat-khau-123"})
    assert r.status_code == 200, r.text
    return {"X-Admin-Session": r.json()["session"]}


def make_pdf(lines: list[tuple[str, float, float, float]], paths=()) -> bytes:
    """PDF A4 ngang có chữ thật (lớp chữ đọc được): (chữ, x, y tính từ dưới, cỡ)."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    pdf = pdfium.PdfDocument.new()
    page = pdf.new_page(842, 595)
    data = certgen.font_path("playfair").read_bytes()
    buf = (ctypes.c_uint8 * len(data)).from_buffer_copy(data)
    font = raw.FPDFText_LoadFont(pdf.raw, buf, len(data), raw.FPDF_FONT_TRUETYPE, 1)
    for text, x, y, size in lines:
        obj = raw.FPDFPageObj_CreateTextObj(pdf.raw, font, size)
        wide = ctypes.create_string_buffer((text + "\0").encode("utf-16-le"))
        raw.FPDFText_SetText(obj, ctypes.cast(wide, raw.FPDF_WIDESTRING))
        raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, x, y)
        raw.FPDFPage_InsertObject(page.raw, obj)
    for x0, y0, x1 in paths:
        path = raw.FPDFPageObj_CreateNewPath(x0, y0)
        raw.FPDFPath_LineTo(path, x1, y0)
        raw.FPDFPageObj_SetStrokeColor(path, 0, 0, 0, 255)
        raw.FPDFPageObj_SetStrokeWidth(path, ctypes.c_float(1))
        raw.FPDFPath_SetDrawMode(path, raw.FPDF_FILLMODE_NONE, True)
        raw.FPDFPage_InsertObject(page.raw, path)
    raw.FPDFPage_GenerateContent(page.raw)
    out = io.BytesIO()
    pdf.save(out)
    raw.FPDFFont_Close(font)
    pdf.close()
    return out.getvalue()


def pdf_text(data: bytes) -> str:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(data)
    try:
        tp = pdf[0].get_textpage()
        text = tp.get_text_range()
        tp.close()
        return text
    finally:
        pdf.close()


def wait_job(client, headers):
    for _ in range(300):
        job = client.get("/api/admin/cert-batches/job/status", headers=headers).json()["job"]
        if job and not job["running"]:
            return job
        time.sleep(0.05)
    raise AssertionError("job chưa xong")


def test_locate_placeholders_dots_anchor_blank():
    data = make_pdf([("GIẤY CHỨNG NHẬN", 260, 470, 36), ("{Họ và tên}", 360, 330, 28), ("Đơn vị: {don_vi}", 200, 250, 16)])
    stored, found = certlocate.locate(data, "pdf")
    assert found["method"] == "placeholder" and not found["warnings"]
    keys = {f["key"]: f for f in found["fields"]}
    assert set(keys) == {"ho_ten", "don_vi"}
    assert keys["ho_ten"]["align"] == "center" and abs(keys["ho_ten"]["size"] * 595 - 28) < 0.5
    assert keys["don_vi"]["align"] == "left"
    text = pdf_text(stored)
    assert "{" not in text and "GIẤY CHỨNG NHẬN" in text and "Đơn vị:" in text

    _, found = certlocate.locate(make_pdf([("CHỨNG NHẬN", 300, 470, 36), ("Ông/Bà: ..............................", 250, 330, 16)]), "pdf")
    assert found["method"] == "dots" and found["fields"][0]["align"] == "left"

    _, found = certlocate.locate(make_pdf([("CERTIFICATE OF PARTICIPATION", 200, 470, 30),
                                           ("for attending the workshop", 300, 200, 14)]), "pdf")
    assert found["method"] == "anchor" and 0.25 < found["fields"][0]["y"] < 0.6

    img = Image.new("RGB", (1200, 850), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((300, 120, 900, 200), fill="black")       # tiêu đề
    d.rectangle((400, 640, 800, 670), fill="black")       # chữ ký
    buf = io.BytesIO()
    img.save(buf, "PNG")
    _, found = certlocate.locate(buf.getvalue(), "image")
    assert found["method"] == "blank" and 0.3 < found["fields"][0]["y"] < 0.7


def test_column_key():
    assert certlocate.column_key("Họ và tên") == "ho_ten"
    assert certlocate.column_key("E-mail") == "email"
    assert certlocate.column_key("Đơn vị công tác") == "don_vi_cong_tac"


def test_permission(client):
    h = login(client, "counter")
    assert client.get("/api/admin/cert-batches", headers=h).status_code == 403
    assert client.get("/api/admin/cert-batches").status_code == 401


def xlsx(rows: list[list[str]]) -> bytes:
    strings, cells_xml = [], []
    for ri, row in enumerate(rows, start=1):
        cells = []
        for ci, value in enumerate(row):
            strings.append(value)
            cells.append(f'<c r="{chr(65 + ci)}{ri}" t="s"><v>{len(strings) - 1}</v></c>')
        cells_xml.append(f'<row r="{ri}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns}><sheets><sheet name="S" sheetId="1"/></sheets></workbook>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(cells_xml)}</sheetData></worksheet>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
    return buf.getvalue()


def test_batch_flow(client, monkeypatch):
    h = login(client, "certman")
    r = client.post("/api/admin/cert-batches", json={"name": "Workshop AI 2026"}, headers=h)
    assert r.status_code == 200, r.text
    bid, slug = r.json()["batch"]["id"], r.json()["batch"]["slug"]
    assert slug == "workshop-ai-2026"
    base = f"/api/admin/cert-batches/{bid}"

    # mẫu PDF có mã giữ chỗ: tự định vị, tự thêm cột don_vi
    pdf = make_pdf([("CHỨNG NHẬN", 300, 470, 36), ("{Họ tên}", 360, 330, 28), ("Đơn vị: {Đơn vị}", 200, 250, 16)])
    r = client.post(f"{base}/certificates/template", files={"file": ("mau.pdf", pdf, "application/pdf")}, headers=h)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["located"]["method"] == "placeholder"
    assert {c["key"] for c in s["batch"]["columns"]} >= {"ho_ten", "don_vi"}
    fields = s["config"]["fields"]
    fields.append({**fields[0], "id": "ngay", "key": "ngay", "label": "Ngày", "text": "TP.HCM, ngày 06/12/2026",
                   "y": 0.8, "size": 0.025})
    r = client.put(f"{base}/certificates/template", json={"fields": fields, "output": "pdf"}, headers=h)
    assert r.status_code == 200 and len(r.json()["config"]["fields"]) == 3

    # nhập Excel (xem trước rồi nhập thật), rồi CSV cập nhật theo email
    book = xlsx([["Họ và tên", "Email", "Đơn vị"], ["Nguyễn Văn An", "an@example.com", "Khoa CNTT"],
                 ["Trần Thị Bình", "binh@example.com", "Khoa Kinh tế"], ["", "x@example.com", ""]])
    r = client.post(f"{base}/recipients/import", files={"file": ("ds.xlsx", book)}, data={"dry_run": "true"}, headers=h)
    assert r.status_code == 200 and r.json()["rows"] == 2 and r.json()["error_count"] == 1
    assert client.get(f"{base}/recipients", headers=h).json()["total"] == 0
    r = client.post(f"{base}/recipients/import", files={"file": ("ds.xlsx", book)}, headers=h)
    assert r.json()["added"] == 2, r.text
    csv_data = "Họ tên;Email;Đơn vị\nNguyễn Văn An;AN@example.com;Phòng Đào tạo\n".encode("utf-8-sig")
    r = client.post(f"{base}/recipients/import", files={"file": ("ds.csv", csv_data)}, headers=h)
    assert r.json()["added"] == 0 and r.json()["updated"] == 1
    items = client.get(f"{base}/recipients", headers=h).json()["items"]
    an = next(i for i in items if i["email"] == "an@example.com")
    assert an["data"]["don_vi"] == "Phòng Đào tạo" and len(an["code"]) == 8

    r = client.post(f"{base}/certificates/preview", json={"fields": fields, "output": "pdf", "recipient": an["id"]}, headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"

    # tạo hàng loạt
    r = client.post(f"{base}/generate", json={"scope": "missing"}, headers=h)
    assert r.status_code == 200, r.text
    job = wait_job(client, h)
    assert job["done"] == 2 and not job["failed"], job
    items = client.get(f"{base}/recipients", headers=h).json()["items"]
    assert all(i["cert"] for i in items)
    r = client.get(f"{base}/recipients/{an['id']}/file", headers=h)
    assert r.status_code == 200 and "Phòng Đào tạo" in pdf_text(r.content) and "Nguyễn Văn An" in pdf_text(r.content)
    assert client.get(f"{base}/recipients/{an['id']}/view?size=s", headers=h).status_code == 200

    r = client.post(f"{base}/zip", json={"ids": []}, headers=h)
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert names == ["001 - Nguyễn Văn An.pdf", "002 - Trần Thị Bình.pdf"]

    # tra cứu công khai: đóng thì 404, mở thì tìm bằng email hoặc mã
    assert client.get(f"/api/certs/b/{slug}").status_code == 404
    client.patch(base, json={"is_public": True, "lookup": "any"}, headers=h)
    assert client.get(f"/api/certs/b/{slug}").json()["name"] == "Workshop AI 2026"
    r = client.post(f"/api/certs/b/{slug}/lookup", json={"q": "an@example.com"})
    assert r.status_code == 200 and r.json()["items"][0]["name"] == "Nguyễn Văn An"
    token = r.json()["items"][0]["token"]
    assert client.post(f"/api/certs/b/{slug}/lookup", json={"q": an["code"].lower()}).json()["items"][0]["token"] == token
    assert client.post(f"/api/certs/b/{slug}/lookup", json={"q": "khong@co.vn"}).status_code == 404
    assert client.get(f"/api/certs/file/{token}").status_code == 200
    assert client.get(f"/api/certs/view/{token}").status_code == 200
    assert client.get("/api/certs/file/khong-co-token-nay").status_code == 404
    assert client.get(f"/chung-nhan/{slug}").status_code == 200
    assert client.get("/cert-admin").status_code == 200

    # gửi email bằng SMTP giả
    sent = []

    class FakeSMTP:
        def send_message(self, msg): sent.append(msg)
        def quit(self): pass

    monkeypatch.setattr(certbatch, "_connect", lambda conf=None: FakeSMTP())
    monkeypatch.setattr(certbatch, "smtp_config", lambda: {"host": "smtp.test", "from": "noreply@test.vn", "from_name": "",
                                                           "reply_to": "", "port": 587, "ssl": False, "user": "", "password": ""})
    r = client.put(f"{base}/mail", json={"subject": "Chứng nhận {ten_dot} – {ho_ten}", "body": "Đơn vị {don_vi}. Mã {ma}. {link}",
                                         "attach": True}, headers=h)
    assert r.status_code == 200, r.text
    assert client.put(f"{base}/mail", json={"subject": "{khong_co}", "body": "x"}, headers=h).status_code == 400
    r = client.post(f"{base}/mail/send", json={"scope": "unsent"}, headers=h)
    assert r.status_code == 200, r.text
    job = wait_job(client, h)
    assert job["kind"] == "mail" and job["done"] == 2, job
    assert len(sent) == 2 and sent[0]["Subject"] == "Chứng nhận Workshop AI 2026 – Nguyễn Văn An"
    assert any(p.get_filename() == "Chung nhan - Nguyễn Văn An.pdf" for p in sent[0].iter_attachments())
    assert client.get(f"{base}/recipients?status=unsent", headers=h).json()["total"] == 0

    # nhân bản đợt (chép mẫu, cột, email), xoá đợt
    r = client.post("/api/admin/cert-batches", json={"name": "Workshop AI 2026", "copy_from": bid}, headers=h)
    copy = r.json()
    assert copy["batch"]["slug"] == "workshop-ai-2026-2" and copy["config"] and copy["batch"]["recipients"] == 0
    hub = client.get("/api/admin/hub", headers=h).json()
    assert hub["certificates"]["batches"] == 2 and hub["certificates"]["made"] == 2
    assert client.delete(f"/api/admin/cert-batches/{copy['batch']['id']}", headers=h).status_code == 200
    assert client.delete(base, headers=h).status_code == 200
    assert client.get(f"/api/certs/file/{token}").status_code == 404
