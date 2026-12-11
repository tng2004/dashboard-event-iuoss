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


def test_ceremony_matching(client, monkeypatch):
    """Khớp ảnh kỷ yếu với ảnh buổi lễ: chạy nền, ghi yb_ceremony_matches, xem / xuất CSV / ảnh thu nhỏ; quyền."""
    import time

    from app import yb_match
    from app.db import Event, Photo

    h = login(client, "ybmanager")
    for mssv in ("ITITIU21009", "ITITIU21008"):
        client.post("/api/yb/photos", data={"mssv": mssv}, files=[("files", (f"{mssv}_a.jpg", jpeg(), "image/jpeg"))], headers=h)
    with database.SessionLocal.begin() as db:
        event = db.scalar(select(Event).where(Event.slug == settings.yb_event))
        if event is None:
            event = Event(slug=settings.yb_event, name="Lễ tốt nghiệp", kind="graduation", source_dir=str(_TMP / "le"))
            db.add(event)
            db.flush()
        photo = Photo(event_id=event.id, rel_path="buoi-sang/IMG_0001.jpg", path_hash="le-1", file_size=1, mtime_ns=1,
                      token="tokenlemot0000000000000000000001", status="done")
        db.add(photo)
        db.flush()
        pid, eid = photo.id, event.id
    (settings.media_dir / str(eid)).mkdir(parents=True, exist_ok=True)
    (settings.media_dir / str(eid) / "tokenlemot0000000000000000000001_t.jpg").write_bytes(jpeg())

    class Index:   # chỉ mục khuôn mặt giả: mã của ITITIU21009 khớp ảnh buổi lễ
        def search(self, event_id, queries, threshold, tolerance, mode):
            assert event_id == eid and mode == "any"
            return [(pid, 0.91, [0])] if queries == [b"mat-21009"] else []

    monkeypatch.setattr(yb_match, "_encode", lambda pool, mssv, name: {"ITITIU21009": b"mat-21009"}.get(mssv, b"khac"))
    monkeypatch.setattr(client.app.state, "pool", None, raising=False)
    monkeypatch.setattr(client.app.state, "index", Index(), raising=False)

    viewer = login(client, "ybviewer")
    assert client.post("/api/yb/ceremony/matches/run", json={}, headers=viewer).status_code == 403
    r = client.post("/api/yb/ceremony/matches/run", json={}, headers=h)
    assert r.status_code == 200, r.text
    for _ in range(100):
        if yb_match.status()["state"] != "running":
            break
        time.sleep(0.05)
    job = yb_match.status()
    assert job["state"] == "done" and job["matched"] == 1 and job["last"]["matched"] == 1

    data = client.get("/api/yb/ceremony/matches?status=matched", headers=viewer).json()
    assert [(i["mssv"], i["matches"]) for i in data["items"]] == [("ITITIU21009", 1)]
    assert data["stats"]["matched"] == 1 and data["stats"]["ceremony_photos"] == 1
    assert "ITITIU21008" in [i["mssv"] for i in client.get("/api/yb/ceremony/matches?status=none", headers=h).json()["items"]]
    got = client.get("/api/yb/ceremony/matches/ititiu21009", headers=h).json()
    assert [p["name"] for p in got["photos"]] == ["IMG_0001.jpg"]
    img = client.get(f"/api/yb/ceremony/matched-photo/{pid}", headers=viewer)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/yb/ceremony/matched-photo/{pid}?size=p", headers=h).status_code == 404   # chưa có bản xem trước
    assert client.get(f"/api/yb/ceremony/matches.csv", headers=viewer).status_code == 403
    csv_text = client.get("/api/yb/ceremony/matches.csv?status=matched", headers=h).content.decode("utf-8-sig")
    assert "ITITIU21009" in csv_text and "IMG_0001.jpg" in csv_text

    # quét lại một sinh viên: không còn khớp thì kết quả cũ bị thay
    monkeypatch.setattr(yb_match, "_encode", lambda pool, mssv, name: None)
    assert client.post("/api/yb/ceremony/matches/run", json={"mssv": ["ITITIU21009"]}, headers=h).json()["total"] == 1
    for _ in range(100):
        if yb_match.status()["state"] != "running":
            break
        time.sleep(0.05)
    assert yb_match.status()["no_face"] == 1
    assert client.get("/api/yb/ceremony/matches/ITITIU21009", headers=h).json()["photos"] == []
    assert yb_match.status()["last"]["matched"] == 1   # quét chọn lọc không ghi đè "lần quét toàn bộ gần nhất"


def test_survey_controls(client):
    import json
    eng = yb.engine()
    with eng.begin() as conn:
        conn.execute(yb.survey_tickets.insert().values(id="a" * 32, ip="1.2.3.4", done_at=yb.func.now()))
        conn.execute(yb.survey_responses.insert().values(
            mssv="ITITIU21001", ho_ten="Nguyễn Văn A", email="a@x.vn", phone="0901234567", viec_lam="Đã có việc làm",
            khu_vuc="Tư nhân", linh_vuc="Khác: Robot", kenh="Tự chủ động tìm kiếm", ho_tro="Đào tạo kỹ năng mềm | Khác: =x",
            gop_y="=SUM(A1)", ticket="a" * 32, ip="1.2.3.4"))
    mgr, viewer = login(client, "ybmanager"), login(client, "ybviewer")

    d = client.get("/api/yb/survey", headers=viewer).json()   # thống kê: ai vào dashboard cũng xem được
    assert d["stats"]["total"] == 1 and d["stats"]["inList"] == 1
    assert {"label": "Khác", "n": 1} in d["stats"]["charts"]["linh_vuc"]
    assert d["settings"]["required"] is True and d["settings"]["open"] is None
    # phiếu từng người (email, SĐT) và điều khiển cần quyền riêng
    assert client.get("/api/yb/survey/responses", headers=viewer).status_code == 403
    assert client.put("/api/yb/survey/settings", json={"open": True}, headers=viewer).status_code == 403

    r = client.get("/api/yb/survey/responses?q=a@x", headers=mgr).json()
    assert r["total"] == 1 and r["items"][0]["phone"] == "0901234567"
    assert client.get("/api/yb/survey/responses?q=@@", headers=mgr).json()["total"] == 0
    assert client.get("/api/yb/survey/responses/ititiu21001", headers=mgr).json()["row"]["gop_y"] == "=SUM(A1)"
    csv_text = client.get("/api/yb/survey.csv", headers=mgr).content.decode("utf-8-sig")
    assert "'=SUM(A1)" in csv_text and "Nguyễn Văn A" in csv_text

    s = client.put("/api/yb/survey/settings", json={"open": True, "accepting": False}, headers=mgr).json()
    assert s["open"] is True and s["accepting"] is False and s["required"] is True and s["updated_by"] == "ybmanager"
    saved = json.loads((YB_DIR / "data" / "grad-settings.json").read_text("utf-8"))
    assert saved["open"] is True and saved["accepting"] is False

    assert client.post("/api/yb/survey/responses/ITITIU21001/delete", json={"reset_ticket": True}, headers=mgr).json()["ok"]
    with eng.connect() as conn:
        assert conn.execute(yb.select(yb.survey_tickets.c.done_at)).scalar() is None
    assert client.post("/api/yb/survey/responses/ITITIU21001/delete", json={}, headers=mgr).status_code == 404
