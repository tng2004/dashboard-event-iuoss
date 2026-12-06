"""Dashboard Yearbook (/api/yb): chặn khi thiếu header proxy, phân quyền, ảnh (tải lên, chuyển, thùng rác),
danh sách mã 6 số. Dùng SQLite + thư mục tạm cho cả "MySQL yearbook" lẫn thư mục yearbook."""
import io
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="album-yb-test-"))
# chạy riêng file này: cấu hình giống test_app (chạy chung thì test_app đã đặt trước)
os.environ.setdefault("DB_URL", f"sqlite:///{(_TMP / 'album.db').as_posix()}")
for key, value in {"MEDIA_DIR": _TMP / "media", "UPLOAD_DIR": _TMP / "uploads", "CERT_DIR": _TMP / "certs",
                   "VISITS_FILE": _TMP / "visits.json", "SESSIONS_FILE": _TMP / "sessions.json", "RESTART_FLAG": _TMP / "restart.request"}.items():
    os.environ.setdefault(key, str(value))
os.environ.setdefault("SECRET_KEY", "khoa-chi-dung-cho-test")
os.environ.setdefault("CONFIG_CACHE_TTL", "0")
os.environ.setdefault("ADMIN_HOST", "")
os.environ.setdefault("LANDING_EVENT", "")

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import db as database  # noqa: E402
from app import permissions  # noqa: E402
from app import yearbook as yb  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import AdminRole, AdminUser, AdminUserRole  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_code  # noqa: E402

SECRET = "bi-mat-proxy-test"
YB_DIR = _TMP / "yearbook"


@pytest.fixture(scope="module", autouse=True)
def setup_env():
    old = (settings.yb_proxy_secret, settings.yb_dir, settings.yb_db_url)
    settings.yb_proxy_secret, settings.yb_dir = SECRET, YB_DIR
    settings.yb_db_url = f"sqlite:///{(_TMP / 'yearbook.db').as_posix()}"
    yb.reset_engine()
    (YB_DIR / "data" / "photos").mkdir(parents=True, exist_ok=True)
    (YB_DIR / "data" / "refs.csv").write_text("Nguyễn Văn A,ITITIU21001,111111\r\n", "utf-8")
    db_file = database.engine.url.database
    if db_file:
        Path(db_file).parent.mkdir(parents=True, exist_ok=True)   # test_app có thể đã xoá thư mục tạm của nó
    database.init_db()
    permissions.ensure_defaults()
    with database.SessionLocal.begin() as db:
        roles = {r.name: r for r in db.scalars(select(AdminRole))}
        for username, role in (("ybmanager", "Yearbook – Quản lý"), ("ybviewer", "Yearbook – Chỉ xem"),
                               ("runonly", "Nhân viên quầy")):
            if not db.scalar(select(AdminUser).where(AdminUser.username == username)):
                user = AdminUser(username=username, full_name=username, password_hash=hash_code("mat-khau-123"))
                db.add(user)
                db.flush()
                db.add(AdminUserRole(admin_id=user.id, role_id=roles[role].id))
    yield
    settings.yb_proxy_secret, settings.yb_dir, settings.yb_db_url = old
    yb.reset_engine()
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope="module")
def client():
    return TestClient(app)   # không chạy lifespan: dashboard Yearbook không cần bộ nhận diện


def jpeg(color=(200, 120, 40), size=(64, 80)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def login(client, username) -> dict:
    r = client.post("/api/yb/login", json={"username": username, "password": "mat-khau-123"},
                    headers={"X-YB-Proxy": SECRET})
    assert r.status_code == 200, r.text
    return {"X-YB-Proxy": SECRET, "X-Admin-Session": r.json()["session"]}


def test_needs_proxy_header(client):
    assert client.get("/api/yb/me").status_code == 404
    assert client.get("/yb-admin").status_code == 404
    assert client.get("/api/yb/me", headers={"X-YB-Proxy": "sai"}).status_code == 404
    assert client.get("/yb-admin", headers={"X-YB-Proxy": SECRET}).status_code == 200


def test_login_requires_yearbook_permission(client):
    r = client.post("/api/yb/login", json={"username": "runonly", "password": "mat-khau-123"},
                    headers={"X-YB-Proxy": SECRET})
    assert r.status_code == 403


def test_photo_lifecycle(client):
    h = login(client, "ybmanager")
    files = [("files", ("ITITIU21001_1.jpg", jpeg(), "image/jpeg")),
             ("files", ("DSC00022.jpg", jpeg(), "image/jpeg"))]   # không đoán MSSV từ tên máy ảnh
    r = client.post("/api/yb/photos", files=files, headers=h).json()
    assert r["count"] == {"new": 1, "replaced": 0, "skip": 0, "error": 1}
    assert (YB_DIR / "data" / "photos" / "ITITIU21001" / "ITITIU21001_1.jpg").exists()

    # tải lại trùng tên: bỏ qua; gán MSSV sẵn: tên file mang MSSV
    r = client.post("/api/yb/photos", files=[("files", ("ITITIU21001_1.jpg", jpeg(), "image/jpeg"))], headers=h).json()
    assert r["count"]["skip"] == 1
    r = client.post("/api/yb/photos", data={"mssv": "BABAWE19185"},
                    files=[("files", ("DSC00022.jpg", jpeg(), "image/jpeg"))], headers=h).json()
    assert r["results"][0]["name"] == "BABAWE19185_DSC00022.jpg" and r["results"][0]["known"] is False

    st = client.get("/api/yb/students/ITITIU21001", headers=h).json()
    assert st["name"] == "Nguyễn Văn A" and st["codes"] == ["111111"] and len(st["photos"]) == 1
    pid = st["photos"][0]["id"]
    thumb = client.get(f"/api/yb/photos/{pid}/thumb", headers=h)
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"

    moved = client.patch(f"/api/yb/photos/{pid}", json={"mssv": "ITITIU21002"}, headers=h).json()
    assert moved["mssv"] == "ITITIU21002" and moved["name"] == "ITITIU21002_1.jpg"
    assert not (YB_DIR / "data" / "photos" / "ITITIU21001").exists()   # thư mục rỗng được dọn

    assert client.delete(f"/api/yb/photos/{pid}", headers=h).status_code == 200
    trash = client.get("/api/yb/trash", headers=h).json()
    assert trash[0]["name"] == "ITITIU21002_1.jpg"
    restored = client.post(f"/api/yb/trash/{trash[0]['id']}/restore", headers=h).json()
    assert (YB_DIR / "data" / "photos" / "ITITIU21002" / restored["name"]).exists()
    assert client.get("/api/yb/trash", headers=h).json() == []

    logs = client.get("/api/yb/logs", headers=h).json()
    assert any("khôi phục" in x["action"] for x in logs["results"])


def test_refs_edit_and_generate(client):
    h = login(client, "ybmanager")
    r = client.put("/api/yb/refs/ITITIU21003", json={"name": "Trần B", "codes": []}, headers=h)
    assert r.status_code == 200 and len(r.json()["codes"][0]) == 6
    assert client.put("/api/yb/refs/ITITIU21004", json={"name": "C", "codes": ["111111"]},
                      headers=h).status_code == 409   # mã đã thuộc người khác
    gen = client.post("/api/yb/refs/generate", json={"missing": True}, headers=h).json()
    assert "BABAWE19185" in gen["mssv"] and "ITITIU21002" in gen["mssv"]
    text = (YB_DIR / "data" / "refs.csv").read_bytes().decode("utf-8")   # giữ nguyên CRLF như yearbook đang dùng
    assert text.startswith("Nguyễn Văn A,ITITIU21001,111111\r\n") and "Trần B,ITITIU21003," in text
    assert list((YB_DIR / "data" / "refs-history").glob("refs-*.csv"))

    csv_file = "Họ tên,MSSV,Mã\nLê C,ITITIU21005,\nSai,XX,123\n".encode()
    dry = client.post("/api/yb/refs/import", data={"mode": "merge", "dry_run": "true"},
                      files={"file": ("ds.csv", csv_file, "text/csv")}, headers=h).json()
    assert dry["added"] == 1 and dry["new_codes"] == 1 and dry["problems"]
    assert "ITITIU21005" not in (YB_DIR / "data" / "refs.csv").read_text("utf-8")   # chỉ xem trước


def test_viewer_permissions(client):
    h = login(client, "ybviewer")
    rows = client.get("/api/yb/students", headers=h).json()["results"]
    assert rows and all("codes" not in r for r in rows)   # không có yb.refs: không thấy mã
    assert client.get("/api/yb/refs", headers=h).status_code == 403
    assert client.post("/api/yb/photos", files=[("files", ("ITITIU21009.jpg", jpeg(), "image/jpeg"))],
                       headers=h).status_code == 403
    assert client.get("/api/yb/admins", headers=h).status_code == 403
    assert client.get("/api/yb/overview", headers=h).status_code == 200
