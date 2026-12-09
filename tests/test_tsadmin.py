"""Dashboard Tuyển sinh IU (/ts-admin, /api/ts): phân quyền ts.*, chuyển tiếp tới API quản trị của game
(server game giả bằng cách thay httpx), nhật ký, thẻ trên dashboard tổng."""
import json
import os
import shutil
import tempfile
from pathlib import Path

import httpx
import pytest

_TMP = Path(tempfile.mkdtemp(prefix="album-ts-test-"))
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
from sqlalchemy import select  # noqa: E402

from app import permissions, ts_admin  # noqa: E402
from app import db as database  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import AdminLog, AdminRole, AdminUser, AdminUserRole  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_code  # noqa: E402

ROLES = {"TS – xem": "ts.view", "TS – quản lý": "ts.view,ts.manage,ts.export", "Không TS": "runners.view",
         "TS – quầy": "ts.redeem"}
USERS = {"tsview": "TS – xem", "tsman": "TS – quản lý", "notsuser": "Không TS", "tsquay": "TS – quầy"}


@pytest.fixture(scope="module", autouse=True)
def setup_env():
    db_file = database.engine.url.database
    if db_file:
        Path(db_file).parent.mkdir(parents=True, exist_ok=True)
    database.init_db()
    permissions.ensure_defaults()
    with database.SessionLocal.begin() as db:
        roles = {r.name: r for r in db.scalars(select(AdminRole))}
        for name, perms in ROLES.items():
            if name not in roles:
                roles[name] = AdminRole(name=name, description="", permissions=perms, is_system=False)
                db.add(roles[name])
        db.flush()
        for username, role in USERS.items():
            if not db.scalar(select(AdminUser).where(AdminUser.username == username)):
                user = AdminUser(username=username, full_name=username, password_hash=hash_code("mat-khau-123"))
                db.add(user)
                db.flush()
                db.add(AdminUserRole(admin_id=user.id, role_id=roles[role].id))
    yield
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture()
def game(monkeypatch):
    """Server game giả: ghi lại request, trả lời như API /api/admin của game (kiểm tra x-admin-pin)."""
    monkeypatch.setattr(settings, "ts_game_url", "http://game.test")
    monkeypatch.setattr(settings, "ts_game_admin_pin", "pin-dung")
    monkeypatch.setattr(settings, "ts_public_url", "https://tuyensinh.example.com/")
    monkeypatch.setattr(settings, "ts_bot_url", "")
    monkeypatch.setattr(settings, "ts_game_staff_pin", "quay-dung")
    monkeypatch.setattr(settings, "ts_bot_dir", "")
    calls = []

    def answer(method, url, headers=None, content=None, **_kw):
        calls.append((method, url, headers or {}, content))
        req = httpx.Request(method, url)
        if (headers or {}).get("x-admin-pin") != "pin-dung" and "/api/admin/" in url:
            return httpx.Response(401, json={"error": "Sai mã"}, request=req)
        if "/api/staff/" in url:
            if (headers or {}).get("x-staff-pin") != "quay-dung" or "x-admin-pin" in (headers or {}):
                return httpx.Response(401, json={"error": "Sai mã quầy."}, request=req)
            if url.endswith("/recent"):
                return httpx.Response(200, json={"recent": []}, request=req)
            if b'"000000"' in (content or b""):
                return httpx.Response(404, json={"error": "Mã không hợp lệ."}, request=req)
            return httpx.Response(200, json={"code": "123456", "label": "Áo", "redeemed": False, "ok": True}, request=req)
        if url.endswith("/api/admin/overview"):
            return httpx.Response(200, json={"players": {"total": 12, "today": 3, "tests": 1},
                                             "gifts": {"total": 8, "redeemed": 5}}, request=req)
        if "/api/admin/export.csv" in url:
            return httpx.Response(200, content=b"\xef\xbb\xbfho_ten\r\nA\r\n", request=req,
                                  headers={"content-type": "text/csv; charset=utf-8",
                                           "content-disposition": "attachment; filename=nguoi-choi.csv"})
        if url.endswith("/api/admin/stock") and method == "POST":
            return httpx.Response(200, json={"ok": True}, request=req)
        if url.endswith("/api/admin/school"):
            return httpx.Response(400, json={"error": "Tên trường quá ngắn."}, request=req)
        return httpx.Response(200, json={"path": url}, request=req)

    monkeypatch.setattr(ts_admin.httpx, "request", answer)
    monkeypatch.setattr(ts_admin.httpx, "get", lambda url, headers=None, **kw: answer("GET", url, headers))
    return calls


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def login(client, username) -> dict:
    r = client.post("/api/admin/login", json={"username": username, "password": "mat-khau-123"})
    assert r.status_code == 200, r.text
    return {"X-Admin-Session": r.json()["session"]}


def test_page_and_permissions(client, game):
    assert client.get("/ts-admin").status_code == 200
    assert client.get("/api/ts/game/overview").status_code == 401
    assert client.get("/api/ts/game/overview", headers=login(client, "notsuser")).status_code == 403
    viewer = login(client, "tsview")
    r = client.get("/api/ts/game/overview", headers=viewer)
    assert r.status_code == 200 and r.json()["players"]["total"] == 12
    assert game[-1][2]["x-admin-pin"] == "pin-dung"   # mã của game do Album gắn, trình duyệt không biết
    # chỉ xem: không ghi, không xuất CSV
    assert client.post("/api/ts/game/stock", headers=viewer, json={"prizeId": "a"}).status_code == 403
    assert client.get("/api/ts/game/export.csv", headers=viewer).status_code == 403
    info = client.get("/api/ts/info", headers=viewer).json()
    assert info == {"public_url": "https://tuyensinh.example.com", "can_view": True, "bot": False, "bot_files": False,
                    "can_manage": False, "can_export": False, "can_redeem": False}


def test_query_forwarded_and_route_checked(client, game):
    viewer = login(client, "tsview")
    r = client.get("/api/ts/game/players?q=an&only=test&offset=50", headers=viewer)
    assert r.json()["path"] == "http://game.test/api/admin/players?q=an&only=test&offset=50"
    assert client.get("/api/ts/game/..%2F..%2Fhealth", headers=viewer).status_code == 404


def test_manage_writes_are_logged(client, game):
    manager = login(client, "tsman")
    r = client.post("/api/ts/game/stock", headers=manager, json={"prizeId": "ao", "weight": 5, "qty": 10})
    assert r.status_code == 200, r.text
    method, url, _headers, body = game[-1]
    assert (method, url) == ("POST", "http://game.test/api/admin/stock") and b'"prizeId":"ao"' in body
    with database.SessionLocal() as db:
        last = db.scalars(select(AdminLog).order_by(AdminLog.id.desc())).first()
    assert (last.username, last.action, last.detail) == ("tsman", "Tuyển sinh: Sửa kho quà / tỉ lệ", "ao")
    # lỗi của game hiển thị đúng lời nhắn, theo dạng {"detail": ...}
    r = client.post("/api/ts/game/school", headers=manager, json={"name": "A"})
    assert r.status_code == 400 and r.json()["detail"] == "Tên trường quá ngắn."
    r = client.get("/api/ts/game/export.csv", headers=manager)
    assert r.status_code == 200 and r.content.startswith(b"\xef\xbb\xbf")
    assert "attachment" in r.headers["content-disposition"]


def test_wrong_game_pin_is_not_a_session_error(client, game, monkeypatch):
    monkeypatch.setattr(settings, "ts_game_admin_pin", "pin-sai")
    r = client.get("/api/ts/game/overview", headers=login(client, "tsview"))
    assert r.status_code == 502 and "TS_GAME_ADMIN_PIN" in r.json()["detail"]


def test_game_down_and_disabled(client, game, monkeypatch):
    def down(*_a, **_kw):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(ts_admin.httpx, "request", down)
    viewer = login(client, "tsview")
    r = client.get("/api/ts/game/overview", headers=viewer)
    assert r.status_code == 502 and "mini game" in r.json()["detail"]
    monkeypatch.setattr(settings, "ts_game_url", "")
    assert client.get("/api/ts/game/overview", headers=viewer).status_code == 503


def test_hub_card(client, game, monkeypatch):
    data = client.get("/api/admin/hub", headers=login(client, "tsview")).json()
    a = data["admissions"]
    assert a["ok"] and (a["players"], a["today"], a["gifts"], a["redeemed"]) == (12, 3, 8, 5)
    assert a["url"] == "/ts-admin" and a["public_url"] == "https://tuyensinh.example.com" and a["bot"] is None
    assert client.get("/api/admin/hub", headers=login(client, "notsuser")).json()["admissions"] is None
    monkeypatch.setattr(settings, "ts_game_url", "")
    assert client.get("/api/admin/hub", headers=login(client, "tsview")).json()["admissions"] is None


def test_bot_status(client, game, monkeypatch):
    monkeypatch.setattr(settings, "ts_bot_url", "http://bot.test")
    monkeypatch.setattr(ts_admin.httpx, "get", lambda url, **kw: httpx.Response(
        200, json={"ok": True, "llm": False, "kb": {"doan": 4}}, request=httpx.Request("GET", url)))
    r = client.get("/api/ts/bot", headers=login(client, "tsview"))
    d = r.json()
    assert (d["ok"], d["llm"], d["kb"], d["zalo"]) == (True, False, {"doan": 4}, None)


def test_admin_host_restricts_ts(client, game, monkeypatch):
    headers = {**login(client, "tsview"), "host": "run.example.com"}
    monkeypatch.setattr(settings, "admin_host", "run-dashboard.example.com")
    assert client.get("/ts-admin", headers={"host": "run.example.com"}).status_code == 404
    assert client.get("/api/ts/game/overview", headers=headers).status_code == 404


def test_staff_counter(client, game):
    staff = login(client, "tsquay")
    info = client.get("/api/ts/info", headers=staff).json()
    assert info["can_redeem"] and not info["can_view"]
    assert client.get("/api/ts/game/overview", headers=staff).status_code == 403     # quầy không xem số liệu
    assert client.post("/api/ts/staff/redeem", headers=login(client, "tsview"), json={"code": "123456"}).status_code == 403
    assert client.get("/api/ts/staff/recent", headers=staff).json() == {"recent": []}
    assert game[-1][2]["x-staff-pin"] == "quay-dung" and "x-admin-pin" not in game[-1][2]
    assert client.post("/api/ts/staff/redeem", headers=staff, json={"code": "12ab"}).status_code == 400
    assert client.post("/api/ts/staff/hack", headers=staff, json={"code": "123456"}).status_code == 404
    r = client.post("/api/ts/staff/lookup", headers=staff, json={"code": "000000"})
    assert r.status_code == 404 and r.json()["detail"] == "Mã không hợp lệ."
    r = client.post("/api/ts/staff/redeem", headers={**staff, "cf-connecting-ip": "1.2.3.4"}, json={"code": " 123456 "})
    assert r.status_code == 200 and game[-1][3] == b'{"code": "123456"}'
    with database.SessionLocal() as db:
        last = db.scalars(select(AdminLog).order_by(AdminLog.id.desc())).first()
    assert (last.username, last.action, last.detail) == ("tsquay", "Tuyển sinh: Trao quà tại quầy", "123456")
    hub = client.get("/api/admin/hub", headers=staff).json()["admissions"]
    assert hub["redeem_only"] and hub["url"] == "/ts-admin#quay"


def test_staff_counter_off_and_wrong_pin(client, game, monkeypatch):
    staff = login(client, "tsquay")
    monkeypatch.setattr(settings, "ts_game_staff_pin", "quay-sai")
    r = client.get("/api/ts/staff/recent", headers=staff)
    assert r.status_code == 502 and "TS_GAME_STAFF_PIN" in r.json()["detail"]
    monkeypatch.setattr(settings, "ts_game_staff_pin", "")
    assert client.get("/api/ts/staff/recent", headers=staff).status_code == 404
    assert client.get("/api/ts/info", headers=staff).json()["can_redeem"] is False


@pytest.fixture()
def botdir(game, monkeypatch, tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "kb" / "_mau").mkdir(parents=True)
    import datetime
    today = datetime.date.today().isoformat()
    rows = [{"t": f"{today}T01:00:00Z", "u": "aaa", "q": "Học phí bao nhiêu?", "a": "10 triệu", "handoff": False,
             "reason": "ok", "top": ["hoc-phi.md#Học phí"], "llm": False, "linked": False},
            {"t": f"{today}T02:00:00Z", "u": "bbb", "q": "Cho gặp cán bộ", "a": "Đã chuyển", "handoff": True,
             "reason": "yeu-cau-nguoi-that", "top": [], "llm": False, "linked": True},
            {"t": f"{today}T03:00:00Z", "u": "aaa", "q": "x", "error": "hỏng"}]
    (tmp_path / "logs" / f"{today}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\nkhong-phai-json\n", encoding="utf-8")
    (tmp_path / "kb" / "hoc-phi.md").write_text("---\nnam: 2026\nnguon: QĐ 1\ntrang_thai: san-sang\n---\n## Học phí\n10 triệu\n",
                                                encoding="utf-8")
    (tmp_path / "kb" / "diem-chuan.md").write_text("---\nnam: 2026\nnguon: (điền)\ntrang_thai: cho-du-lieu\n---\n## (tiêu đề mục 1)\n(nội dung)\n",
                                                   encoding="utf-8")
    monkeypatch.setattr(settings, "ts_bot_dir", str(tmp_path))
    return tmp_path


def test_bot_stats_and_logs(client, botdir):
    viewer = login(client, "tsview")
    assert client.get("/api/ts/info", headers=viewer).json()["bot_files"] is True
    d = client.get("/api/ts/bot/stats?days=7", headers=viewer).json()
    assert (d["total"], d["handoff"], d["errors"], d["users"], d["linked"]) == (3, 1, 1, 2, 1)
    assert len(d["days"]) == 7 and d["days"][-1]["total"] == 3
    assert {r["id"]: r["n"] for r in d["reasons"]} == {"ok": 1, "yeu-cau-nguoi-that": 1, "loi": 1}
    assert d["docs"] == [{"name": "hoc-phi.md", "n": 1}]
    logs = client.get("/api/ts/bot/logs", headers=viewer).json()
    assert logs["total"] == 3 and logs["items"][0]["reason"] == "loi"            # mới nhất trước
    assert [x["q"] for x in client.get("/api/ts/bot/logs?only=handoff", headers=viewer).json()["items"]] == ["Cho gặp cán bộ"]
    assert len(client.get("/api/ts/bot/logs?q=HỌC PHÍ", headers=viewer).json()["items"]) == 1
    assert client.get("/api/ts/bot/stats", headers=login(client, "tsquay")).status_code == 403
    hub = client.get("/api/admin/hub", headers=viewer).json()["admissions"]
    assert hub["bot_today"] == 3


def test_bot_kb_edit(client, botdir):
    viewer, manager = login(client, "tsview"), login(client, "tsman")
    files = {f["path"]: f for f in client.get("/api/ts/bot/kb", headers=viewer).json()["files"]}
    assert files["hoc-phi.md"]["active"] and files["hoc-phi.md"]["sections"] == 1 and not files["hoc-phi.md"]["warnings"]
    assert not files["diem-chuan.md"]["active"]
    f = client.get("/api/ts/bot/kb/file?path=hoc-phi.md", headers=viewer).json()
    assert "10 triệu" in f["content"]
    body = {"path": "hoc-phi.md", "content": f["content"] + "## Học bổng\nCó\n", "mtime": f["mtime"]}
    assert client.post("/api/ts/bot/kb/file", headers=viewer, json=body).status_code == 403
    r = client.post("/api/ts/bot/kb/file", headers=manager, json=body)
    assert r.status_code == 200 and r.json()["info"]["sections"] == 2 and r.json()["reloaded"] is False
    assert "Học bổng" in (botdir / "kb" / "hoc-phi.md").read_text(encoding="utf-8")
    assert len(list((botdir / "kb").glob("hoc-phi.md.*.bak"))) == 1                # bản sao trước khi ghi
    # người khác vừa sửa: mtime cũ bị từ chối
    assert client.post("/api/ts/bot/kb/file", headers=manager, json={**body, "mtime": 1}).status_code == 409
    # tên file lạ / thoát khỏi kb/
    for bad in ("../x.md", "a/b.md", "X.md", "a.txt", "..\\x.md"):
        assert client.post("/api/ts/bot/kb/file", headers=manager, json={"path": bad, "content": "x", "create": True}).status_code == 400
    r = client.post("/api/ts/bot/kb/file", headers=manager, json={"path": "moi.md", "content": "## A\nB\n", "create": True})
    assert r.status_code == 200 and (botdir / "kb" / "moi.md").exists()
    assert client.post("/api/ts/bot/kb/file", headers=manager, json={"path": "moi.md", "content": "x", "create": True}).status_code == 409
    with database.SessionLocal() as db:
        last = db.scalars(select(AdminLog).order_by(AdminLog.id.desc())).first()
    assert (last.action, last.detail) == ("Tuyển sinh: Thêm tài liệu chatbot", "moi.md")


def test_zalo_webhook_and_oauth_proxy(client, game, monkeypatch):
    monkeypatch.setattr(settings, "ts_bot_url", "http://bot.test")
    monkeypatch.setattr(settings, "hub_host", "dash.example.com")
    sent = []

    def post(url, content=None, headers=None, **_kw):
        sent.append((url, content, headers))
        if url.endswith("/oauth/start"):
            return httpx.Response(200, json={"url": "https://oauth.zaloapp.com/v4/oa/permission?x=1"}, request=httpx.Request("POST", url))
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("POST", url))
    monkeypatch.setattr(ts_admin.httpx, "post", post)
    monkeypatch.setattr(ts_admin.httpx, "get", lambda url, params=None, **kw: httpx.Response(
        200, text=f"<h2>OK {params}</h2>", request=httpx.Request("GET", url)))
    raw = b'{"event_name":"user_send_text","timestamp":"1"}'
    sig = {"X-ZEvent-Signature": "mac=abc", "content-type": "application/json"}
    # chỉ ở tên miền dashboard tổng
    assert client.post("/zalo/webhook", content=raw, headers={**sig, "host": "run.example.com"}).status_code == 404
    r = client.post("/zalo/webhook", content=raw, headers={**sig, "host": "dash.example.com"})
    assert r.status_code == 200 and sent[-1][0] == "http://bot.test/zalo/webhook"
    assert sent[-1][1] == raw and sent[-1][2]["x-zevent-signature"] == "mac=abc"      # nguyên văn, kèm chữ ký
    r = client.get("/zalo/oauth/callback?code=c1&state=s1", headers={"host": "dash.example.com"})
    assert r.status_code == 200 and "c1" in r.text and "s1" in r.text
    # nút Kết nối: chỉ ts.manage
    assert client.post("/api/ts/bot/zalo/connect", headers=login(client, "tsview")).status_code == 403
    r = client.post("/api/ts/bot/zalo/connect", headers=login(client, "tsman"))
    assert r.status_code == 200 and r.json()["url"].startswith("https://oauth.zaloapp.com/")
    s = client.get("/api/ts/bot", headers=login(client, "tsview")).json()
    assert s["urls"] == {"webhook": "https://dash.example.com/zalo/webhook",
                         "callback": "https://dash.example.com/zalo/oauth/callback"}
    # chatbot tắt: webhook báo 503 (Zalo gửi lại sau)
    def down(*_a, **_kw):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(ts_admin.httpx, "post", down)
    assert client.post("/zalo/webhook", content=raw, headers={**sig, "host": "dash.example.com"}).status_code == 503


def test_zalo_domain_verification_file(client):
    r = client.get("/zalo_verifierKkMu59d9Oqro-UfhbzrjKahTk0YcgsnVCZWn.html")
    assert r.status_code == 200 and "zalo-platform-site-verification" in r.text
    assert client.get("/zalo_verifierKhongCo123.html").status_code == 404
    assert client.get("/zalo_verifier..%2F..%2Fmain.html").status_code == 404


def test_admissions_landing(client, monkeypatch):
    monkeypatch.setattr(settings, "hub_host", "dash.example.com")
    r = client.get("/tuyen-sinh", headers={"host": "dash.example.com"})
    assert r.status_code == 200 and "Tuyển sinh Trường Đại học Quốc tế" in r.text
    assert "/static/landing/app.js" in r.text and "<script>" not in r.text     # CSP: không script nội tuyến
    assert client.get("/tuyen-sinh", headers={"host": "run.example.com"}).status_code == 404
    assert client.get("/static/landing/data.js").status_code == 200
