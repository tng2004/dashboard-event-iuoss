"""Chạy: .venv\\Scripts\\python.exe -m pytest -q

Mặc định dùng SQLite tạm. Đặt TEST_DB_URL để chạy trên một MySQL trống (test sẽ XOÁ bảng sau khi chạy).
Phần cần ảnh mặt thật: đặt TEST_FACES_DIR chứa obama.jpg, obama2.jpg, biden.jpg, two_people.jpg
(thư mục examples của github.com/ageitgey/face_recognition).
"""
import asyncio
import os
import re
import shutil
import tempfile
from pathlib import Path

import cv2
import numpy as np
import pytest

TMP = Path(tempfile.mkdtemp(prefix="album-test-"))
os.environ["DB_URL"] = os.environ.get("TEST_DB_URL") or f"sqlite:///{(TMP / 'test.db').as_posix()}"
os.environ["MEDIA_DIR"] = str(TMP / "media")
os.environ["SECRET_KEY"] = "khoa-chi-dung-cho-test"
os.environ["UPLOAD_DIR"] = str(TMP / "uploads")
os.environ["CERT_DIR"] = str(TMP / "certs")
os.environ["VISITS_FILE"] = str(TMP / "visits.json")
os.environ["SESSIONS_FILE"] = str(TMP / "sessions.json")
os.environ["RESTART_FLAG"] = str(TMP / "restart.request")
os.environ["WORKERS"] = "1"
os.environ["CONFIG_CACHE_TTL"] = "0"   # test gọi thẳng hàm sửa cấu hình (không qua trang quản trị)
# không để cấu hình của máy chủ thật trong .env ảnh hưởng tới test
os.environ["LANDING_EVENT"] = ""
os.environ["ADMIN_HOST"] = ""
os.environ["PUBLIC_URL"] = ""
os.environ["MATCH_THRESHOLD"] = "0.58"

from fastapi.testclient import TestClient  # noqa: E402

from app import db as database  # noqa: E402
from app import vision  # noqa: E402
from app.db import AdminLog, Event, Face, Photo, RunnerProfile  # noqa: E402
from app.indexer import index_event  # noqa: E402
from app.limits import Busy, Gate, RateLimiter, SessionStore  # noqa: E402
from app.main import app  # noqa: E402
from app.matcher import FaceIndex, _distinct  # noqa: E402
from app.runners import (RunnerDataError, assign_certificates, export_photos, import_runners,  # noqa: E402
                         normalize_id_number, parse_birth_date, set_pickup, set_terms)
from app.security import hash_code, verify_code  # noqa: E402

FACES = Path(os.environ.get("TEST_FACES_DIR", "__none__"))


@pytest.fixture(scope="module", autouse=True)
def schema():
    database.Base.metadata.drop_all(database.engine)
    database.init_db()
    yield
    database.Base.metadata.drop_all(database.engine)
    database.engine.dispose()
    shutil.rmtree(TMP, ignore_errors=True)


@pytest.fixture(scope="module")
def client(schema):
    with TestClient(app) as c:
        yield c


def add_event(slug, source, **kw):
    with database.SessionLocal.begin() as db:
        db.add(Event(slug=slug, name=slug, source_dir=str(source), **kw))


def jpeg(img):
    return vision.to_jpeg(img)


def bib_image(text="1234"):
    img = np.full((600, 800, 3), 255, np.uint8)
    cv2.putText(img, text, (180, 350), cv2.FONT_HERSHEY_SIMPLEX, 6, (0, 0, 0), 14, cv2.LINE_AA)
    return img


def test_distinct_faces():
    assert _distinct({0: {1: 0.1}, 1: {2: 0.1}})
    assert _distinct({0: {1: 0.1, 2: 0.2}, 1: {1: 0.1}})
    assert not _distinct({0: {1: 0.1}, 1: {1: 0.2}})


def test_gate_rejects_when_full():
    async def scenario():
        gate = Gate(workers=1, max_queue=0, timeout=1)
        async with gate:
            with pytest.raises(Busy):
                async with gate:
                    pass
        async with gate:  # nhả chỗ xong thì nhận tiếp
            pass
        gate = Gate(workers=1, max_queue=5, timeout=0.05)
        async with gate:
            with pytest.raises(Busy):
                async with gate:
                    pass
        assert gate.waiting == 0

    asyncio.run(scenario())


def test_rate_limit_and_sessions():
    limiter = RateLimiter(2)
    assert limiter.retry_after("a") == 0 and limiter.retry_after("a") == 0
    assert limiter.retry_after("a") > 0 and limiter.retry_after("b") == 0
    store = SessionStore(ttl=100, max_items=2)
    first, _, third = store.put(1), store.put(2), store.put(3)
    assert store.get(first) is None and store.get(third) == 3
    assert SessionStore(ttl=-1, max_items=2).get("x") is None


def test_access_code():
    stored = hash_code("bí mật")
    assert verify_code("bí mật", stored) and not verify_code("sai", stored)


def test_bad_images_rejected():
    with pytest.raises(vision.BadImage):
        vision.decode(b"not an image")
    with pytest.raises(vision.BadImage):
        vision.decode(jpeg(np.zeros((100, 100, 3), np.uint8)), max_pixels=50)


def test_both_engines_must_agree():
    add_event("old", TMP)
    unit, other = np.zeros(128, np.float32), np.zeros(128, np.float32)
    unit[0], other[1] = 1, 1
    dlib = np.full(128, 0.05, np.float32)
    query = np.concatenate([unit, dlib]).tobytes()
    faces = {
        "both": np.concatenate([unit, dlib]).tobytes(),                 # cả hai đồng ý: khớp
        "sface-only": np.concatenate([unit, dlib + 0.1]).tobytes(),     # dlib cách ~1.13: không khớp
        "dlib-only": np.concatenate([other, dlib]).tobytes(),           # SFace cosine 0: không khớp
        "old-sface": unit.tobytes(),                                    # dữ liệu cũ chỉ có SFace
        "old-dlib": np.concatenate([unit * 1.4, dlib]).tobytes(),       # phần đầu không phải vector SFace
    }
    with database.SessionLocal.begin() as db:
        event_id = db.query(Event).filter_by(slug="old").one().id
        for n, (name, encoding) in enumerate(faces.items()):
            photo = Photo(event_id=event_id, rel_path=f"{n}.jpg", path_hash=str(n), file_size=1,
                          mtime_ns=1, token=f"old-{name}")
            db.add(photo)
            db.flush()
            db.add(Face(event_id=event_id, photo_id=photo.id, encoding=encoding))
        expected = db.query(Photo).filter_by(token="old-both").one().id
    found = FaceIndex(database.SessionLocal).search(event_id, [query], 0.58, 0.5)
    assert [r[0] for r in found] == [expected]
    assert found[0][1] == pytest.approx(1.0)


def test_bib_index_and_search(client):
    source = TMP / "run"
    source.mkdir()
    (source / "a.jpg").write_bytes(jpeg(bib_image()))
    (source / "hỏng.jpg").write_bytes(b"broken")
    add_event("run", source, bib_enabled=True, kind="run")
    stats = index_event("run")
    assert (stats["new"], stats["errors"]) == (1, 1)
    assert not any(index_event("run").values())  # chạy lại không xử lý trùng
    again = index_event("run", reindex=True)
    assert (again["new"], again["errors"]) == (1, 1)

    found = client.get("/api/events/run/bib/1234").json()
    assert found["total"] == 1
    assert client.get(found["results"][0]["thumb"]).headers["cache-control"].endswith("immutable")
    assert client.get("/api/events/run/bib/9999").json()["total"] == 0

    upload = client.post("/api/events/run/detect", data={"consent": "true"},
                         files={"file": ("a.jpg", jpeg(bib_image()))}).json()
    assert "1234" in upload["bibs"] and upload["faces"] == []

    (source / "a.jpg").unlink()
    assert index_event("run")["removed"] == 1
    assert client.get("/api/events/run/bib/1234").json()["total"] == 0
    assert client.get(found["results"][0]["thumb"]).status_code == 404


def test_upload_guards(client):
    add_event("locked", TMP, access_code_hash=hash_code("abc123"))
    files = {"file": ("a.jpg", jpeg(np.zeros((50, 50, 3), np.uint8)))}
    url = "/api/events/locked/detect"
    assert client.post(url, files=files, data={"consent": "true"}).status_code == 403
    ok = {"X-Access-Code": "abc123"}
    assert client.post(url, files=files, headers=ok).status_code == 400  # thiếu đồng ý
    assert client.post(url, files=files, headers=ok, data={"consent": "true"}).status_code == 200
    assert client.post(url, headers=ok, data={"consent": "true"},
                       files={"file": ("a.jpg", b"junk")}).status_code == 400
    assert client.post(url, headers=ok, data={"consent": "true"},
                       files={"file": ("a.jpg", b"0" * (7 * 1024 * 1024))}).status_code == 413
    chunked = client.post(url, headers=ok, content=(b"0" * 1024 * 1024 for _ in range(8)))
    assert chunked.status_code == 413
    assert client.post("/api/events/locked/search", headers=ok,
                       json={"session": "nope", "faces": [0]}).status_code == 410
    assert client.get("/api/events/locked/photos/abc/original").status_code == 404
    assert client.get("/media/../.env").status_code == 404


def test_runner_import_rejects_bad_files():
    add_event("bad-csv", TMP)
    with pytest.raises(RunnerDataError, match="Thiếu cột"):
        import_runners("bad-csv", "Tên,Tuổi\nA,20\n".encode())
    with pytest.raises(RunnerDataError, match="trùng"):
        import_runners("bad-csv", "Số BIB,Họ tên,SĐT\n1,A,0901111111\n1,B,0902222222\n".encode())
    with pytest.raises(RunnerDataError, match="UTF-8"):
        import_runners("bad-csv", "Bib,Ho ten,SDT\n1,Ánh,0901111111\n".encode("cp1252"))  # file ANSI cũ


def test_id_number_and_birth_date_parsing():
    assert normalize_id_number("079 203 001 234") == "079203001234"
    assert normalize_id_number("79203001234") == "079203001234"  # Excel làm mất số 0 ở đầu
    assert normalize_id_number("12345") == ""
    for text in ("31/12/2000", "31-12-2000", "31.12.2000", "2000-12-31", "2000-12-31 00:00:00", "31122000"):
        assert str(parse_birth_date(text)) == "2000-12-31", text
    assert str(parse_birth_date("1/2/1999")) == "1999-02-01"  # ngày/tháng/năm
    for text in ("31/02/2000", "2000", "", "12/31/2000", "01/01/1800"):
        assert parse_birth_date(text) is None, text


def test_runner_portal(client):
    add_event("marathon", TMP, kind="run")
    csv_v1 = ("﻿Số BIB;Họ và tên;Tên BIB;Cự ly;Size áo;Số điện thoại;Số CCCD;Ngày sinh;Email;Đối tượng\n"
              "1234;Nguyễn Văn A;ANH A;21km;L;0901 234 567;079203001234;31/12/2000;A@Example.com;Sinh viên\n"
              "a0099;Trần Thị B;;5km;S;+84912345678;;1/2/1990;;Khách lẻ\n"
              "a0100;Trần Văn C;;5km;M;0912345678;;1/2/1990;;Khách lẻ\n").encode()
    assert import_runners("marathon", csv_v1) == {"new": 3, "updated": 0, "not_in_file": 0, "warnings": []}
    url = "/api/events/marathon/runner"

    def login(**body):
        return client.post(f"{url}/login", json=body)

    assert login(id_number="079203009999").status_code == 403
    assert login(id_number="123").status_code == 400
    assert login(phone="0901234567").status_code == 400  # thiếu ngày sinh
    assert login(phone="0901234567", birth_date="01/01/2000").status_code == 403
    assert login(phone="0909999999", birth_date="31/12/2000").status_code == 403
    by_phone = login(phone="0901-234-567", birth_date="2000-12-31")
    assert by_phone.status_code == 200 and by_phone.json()["runner"]["bib"] == "1234"
    # 2 VĐV cùng SĐT và ngày sinh: không đoán, báo liên hệ BTC
    assert login(phone="912345678", birth_date="01/02/1990").status_code == 409
    ok = login(id_number="79203001234")  # Excel làm mất số 0 ở đầu
    assert ok.status_code == 200
    assert ok.json()["runner"]["category"] == "Sinh viên"
    me = ok.json()["runner"]
    assert (me["full_name"], me["bib_name"], me["distance"], me["shirt_size"]) == ("Nguyễn Văn A", "ANH A", "21km", "L")
    assert me["photo_at"] is None and me["certificate"] is None
    auth = {"X-Runner-Session": ok.json()["session"]}
    assert client.get(f"{url}/me").status_code == 401
    assert client.get("/api/events/run/runner/me", headers=auth).status_code in (401, 404)  # phiên của sự kiện khác

    # gửi ảnh: được nén lại thành JPEG, gửi lại thì thay ảnh cũ
    assert client.get(f"{url}/photo", headers=auth).status_code == 404
    assert client.post(f"{url}/photo", headers=auth, files={"file": ("x.jpg", b"junk")}).status_code == 400
    up = client.post(f"{url}/photo", headers=auth, files={"file": ("x.png", vision.to_jpeg(bib_image()))})
    assert up.status_code == 200 and up.json()["photo_at"]
    first = list((TMP / "uploads").rglob("*.jpg"))
    assert len(first) == 1
    client.post(f"{url}/photo", headers=auth, files={"file": ("x.jpg", vision.to_jpeg(bib_image("77")))})
    second = list((TMP / "uploads").rglob("*.jpg"))
    assert len(second) == 1 and second != first
    photo = client.get(f"{url}/photo", headers=auth)
    assert photo.status_code == 200 and photo.content[:2] == b"\xff\xd8"

    # cập nhật danh sách: đổi size áo, giữ nguyên ảnh đã gửi
    csv_v2 = "Số BIB,Họ tên,Số điện thoại,Size áo\n1234,Nguyễn Văn A,0901234567,XL\n".encode()
    assert import_runners("marathon", csv_v2) == {"new": 0, "updated": 1, "not_in_file": 2, "warnings": []}
    me = client.get(f"{url}/me", headers=auth).json()
    assert me["shirt_size"] == "XL" and me["photo_at"]
    # file không có cột CCCD/ngày sinh thì giữ nguyên thông tin cũ
    assert login(id_number="079203001234").status_code == 200
    # số giấy tờ / SĐT sai ở vài dòng: vẫn nhập, kèm cảnh báo; hộ chiếu đăng nhập được
    warned = import_runners("marathon", "Số BIB,Họ tên,SĐT,CCCD\n1234,Nguyễn Văn A,0901234567,12ab\n"
                                        "a0099,Trần Thị B,12345678,P1234567A\n".encode())
    assert len(warned["warnings"]) == 2 and "12ab" in warned["warnings"][0] and "12345678" in warned["warnings"][1]
    assert login(id_number="p1234567a").json()["runner"]["bib"] == "A0099"
    with pytest.raises(RunnerDataError, match="số điện thoại"):
        import_runners("marathon", "Số BIB,Họ tên,SĐT\n1,A,1\n2,B,2\n3,C,3\n4,D,4\n5,E,5\n".encode())
    with pytest.raises(RunnerDataError, match="ngày sinh"):
        import_runners("marathon", "Số BIB,Họ tên,SĐT,Ngày sinh\n1234,A,0901234567,30/02/2000\n".encode())

    # xuất ảnh để làm chứng nhận, rồi gán chứng nhận theo số BIB
    out = TMP / "export"
    assert export_photos("marathon", out) == 1 and (out / "1234.jpg").is_file()
    certs = TMP / "made-certs"
    certs.mkdir()
    (certs / "1234.pdf").write_bytes(b"%PDF-1.4 v1")
    (certs / "5555.pdf").write_bytes(b"%PDF-1.4 ?")
    stats = assign_certificates("marathon", certs)
    assert stats == {"assigned": 1, "no_runner": ["5555.pdf"], "no_certificate": 2}
    link = client.get(f"{url}/me", headers=auth).json()["certificate"]
    got = client.get(link)
    assert got.status_code == 200 and got.content == b"%PDF-1.4 v1"
    assert "chung-nhan-1234.pdf" in got.headers["content-disposition"]

    (certs / "1234.pdf").write_bytes(b"%PDF-1.4 v2")  # làm lại chứng nhận: link cũ hết hiệu lực
    assign_certificates("marathon", certs)
    assert client.get(link).status_code == 404
    assert client.get(client.get(f"{url}/me", headers=auth).json()["certificate"]).content == b"%PDF-1.4 v2"
    assert len(list((TMP / "certs").rglob("*.pdf"))) == 1


def test_terms_qr_and_shirt_pickup(client):
    add_event("pickup", TMP, kind="run")
    import_runners("pickup", ("Số BIB,Họ tên,SĐT,Size áo,Ngày sinh,Số CCCD\n501,Lê C,0911111111,M,05/06/2001,"
                              "079201005555\n502,Phạm D,0922222222,S,,\n").encode())
    runner_url, staff_url = "/api/events/pickup/runner", "/api/events/pickup/staff"
    auth = {"X-Runner-Session": client.post(f"{runner_url}/login", json={"phone": "0911111111",
                                                                         "birth_date": "5/6/2001"}).json()["session"]}

    # chưa bật điều khoản và phát áo
    me = client.get(f"{runner_url}/me", headers=auth).json()
    assert (me["has_terms"], me["terms_accepted"], me["pickup_enabled"]) == (False, True, False)
    assert client.get(f"{runner_url}/qr", headers=auth).status_code == 404
    assert client.post(f"{staff_url}/login", json={"username": "x", "password": "y"}).status_code == 404

    # nhân viên quầy là tài khoản dashboard có quyền "pickup"
    from sqlalchemy import func, select

    from app.db import AdminRole, AdminUser, AdminUserRole
    with database.SessionLocal.begin() as db:
        roles = {r.name: r.id for r in db.scalars(select(AdminRole))}
        for name, role in (("quaypk", "Nhân viên quầy"), ("xempk", "Chỉ xem")):
            account = AdminUser(username=name, full_name=name.upper(), password_hash=hash_code("mat-khau-quay"))
            db.add(account)
            db.flush()
            db.add(AdminUserRole(admin_id=account.id, role_id=roles[role]))

    set_terms("pickup", "1. Tôi tự chịu trách nhiệm về sức khoẻ.\n2. Tuân thủ hướng dẫn của BTC.")
    set_pickup("pickup", True)
    listed = {e["slug"]: e for e in client.get("/api/events").json()}["pickup"]
    assert (listed["runners"], listed["terms"], listed["pickup"]) == (True, True, True)

    # phải xác nhận điều khoản mới có mã QR
    assert client.get(f"{runner_url}/terms", headers=auth).json()["accepted"] is False
    assert client.get(f"{runner_url}/qr", headers=auth).status_code == 409
    assert client.post(f"{runner_url}/terms/accept", headers=auth).json()["terms_accepted"] is True
    qr = client.get(f"{runner_url}/qr", headers=auth)
    assert qr.status_code == 200 and qr.headers["content-type"].startswith("image/svg+xml")

    # đọc lại mã QR như camera điện thoại: là đường dẫn tới trang nhân viên
    svg = qr.text
    size = int(svg.split('width="')[1].split('"')[0])
    img = np.full((size, size), 255, np.uint8)
    for x, y in re.findall(r"M(\d+),(\d+)h", svg):
        img[int(y):int(y) + 8, int(x):int(x) + 8] = 0
    link = cv2.QRCodeDetector().detectAndDecode(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR))[0]
    assert link.startswith("http://testserver/staff?e=pickup&t=")
    token = link.split("t=")[1]

    # nhân viên
    staff_login = lambda u, p: client.post(f"{staff_url}/login", json={"username": u, "password": p})  # noqa: E731
    assert staff_login("quaypk", "sai-mat-khau").status_code == 403
    no_right = staff_login("xempk", "mat-khau-quay")
    assert no_right.status_code == 403 and "quyền phát áo" in no_right.json()["detail"]
    assert client.get(f"{staff_url}/stats").status_code == 401
    logged = staff_login(" QUAYPK ", "mat-khau-quay").json()
    assert logged["username"] == "quaypk"
    staff = {"X-Staff-Session": logged["session"]}

    # camera trên máy không tự đọc QR: gửi khung hình JPEG, máy chủ đọc bằng OpenCV
    frame = cv2.imencode(".jpg", cv2.copyMakeBorder(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR), 80, 80, 80, 80,
                                                    cv2.BORDER_CONSTANT, value=(90, 90, 90)))[1].tobytes()
    scanned = client.post(f"{staff_url}/scan", content=frame, headers={**staff, "Content-Type": "image/jpeg"})
    assert scanned.json()["text"] == link
    blank = cv2.imencode(".jpg", np.full((200, 200, 3), 128, np.uint8))[1].tobytes()
    assert client.post(f"{staff_url}/scan", content=blank, headers=staff).json()["text"] == ""
    assert client.post(f"{staff_url}/scan", content=frame).status_code == 401
    assert client.post(f"{staff_url}/scan", content=b"not an image", headers=staff).status_code == 400
    assert {k: v for k, v in client.get(f"{staff_url}/stats", headers=staff).json().items() if k in ("total", "received", "checked_in")} == {"total": 2, "received": 0, "checked_in": 0}
    found = client.get(f"{staff_url}/runner", params={"t": token}, headers=staff).json()
    assert (found["bib"], found["shirt_size"], found["terms_accepted"]) == ("501", "M", True)
    fake = token[:-3] + ("AAA" if not token.endswith("AAA") else "BBB")
    assert client.get(f"{staff_url}/runner", params={"t": fake}, headers=staff).status_code == 404
    other = client.get(f"{staff_url}/runner", params={"bib": "502"}, headers=staff).json()
    assert other["terms_accepted"] is False and other["token"] != token
    # quy tắc ngầm: VĐV chưa xác nhận mà đến nhận đồ thì được ghi nhận là đã xác nhận đơn miễn trừ
    took = client.post(f"{staff_url}/pickup", json={"token": other["token"]}, headers=staff).json()
    assert took["shirt_received_at"] and took["terms_accepted"] is True
    with database.SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AdminLog).where(
            AdminLog.action == "Ghi nhận xác nhận miễn trừ", AdminLog.detail.like("%BIB 502%"))) == 1
    client.post(f"{staff_url}/undo", json={"token": other["token"]}, headers=staff)
    png = client.get(f"{runner_url}/qr.png", headers=auth)
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert "QR-BIB-501.png" in png.headers["content-disposition"]

    # tìm tại quầy theo BIB, CCCD (khớp đủ số) hoặc tên
    search = lambda q: client.get(f"{staff_url}/search", params={"q": q}, headers=staff)  # noqa: E731
    assert [r["bib"] for r in search("502").json()["results"]] == ["502"]
    by_id = search("079201005555").json()["results"]
    assert [r["bib"] for r in by_id] == ["501"] and by_id[0]["token"] == token
    assert [r["bib"] for r in search("phạm").json()["results"]] == ["502"]
    assert search("079201009999").status_code == 404
    assert search("").status_code == 400
    assert client.get(f"{staff_url}/search", params={"q": "502"}).status_code == 401

    # chế độ quầy mặc định theo ngày: trước Raceday là Nhận đồ, từ Raceday là Check-in
    from datetime import date as _date

    from app import features
    assert client.get(f"{staff_url}/stats", headers=staff).json()["default_mode"] == "pickup"
    assert features.desk_mode("hcmiu-run-2026", _date(2026, 12, 3)) == "pickup"
    assert features.desk_mode("hcmiu-run-2026", _date(2026, 12, 4)) == "checkin"
    assert features.desk_mode("hcmiu-run-2026", _date(2026, 12, 5)) == "checkin"

    # nhận thay: VĐV phải khai báo trước người nhận thay, quầy chỉ phát cho đúng người đó
    not_declared = client.post(f"{staff_url}/pickup", json={"token": token, "proxy": True}, headers=staff)
    assert not_declared.status_code == 400 and "chưa khai báo" in not_declared.json()["detail"]
    assert client.get(f"{staff_url}/runner", params={"t": token}, headers=staff).json()["proxy_declared"] is None
    proxy_url = f"{runner_url}/proxy"
    ok_body = {"name": "Lê Mẹ", "phone": "0988777666", "id_last4": "4321"}
    assert client.put(proxy_url, json=ok_body).status_code == 401
    for bad in ({"phone": "123"}, {"name": " "}, {"id_last4": "12"}, {"id_last4": "12-4"}):
        assert client.put(proxy_url, headers=auth, json={**ok_body, **bad}).status_code == 400
    client.put(proxy_url, headers=auth, json={"name": "Người Khác", "phone": "0911000000", "id_last4": "0000"})
    declared = client.put(proxy_url, headers=auth,
                          json={"name": " Lê  Mẹ ", "phone": "0988 777 666", "id_last4": " 4321 "}).json()["proxy"]
    assert (declared["name"], declared["phone"], declared["id_last4"]) == ("Lê Mẹ", "0988777666", "4321")
    seen = client.get(f"{staff_url}/runner", params={"t": token}, headers=staff).json()["proxy_declared"]
    assert (seen["name"], seen["id_last4"]) == ("Lê Mẹ", "4321")
    given = client.post(f"{staff_url}/pickup", headers=staff, json={"token": token, "proxy": True}).json()
    assert given["shirt_received_at"] and (given["proxy_name"], given["proxy_phone"]) == ("Lê Mẹ", "0988777666")
    assert client.delete(proxy_url, headers=auth).status_code == 409   # đã nhận thì không đổi được
    again = client.post(f"{staff_url}/pickup", json={"token": token}, headers=staff)
    assert again.status_code == 409 and "đã nhận đồ" in again.json()["detail"]
    assert client.get(f"{staff_url}/stats", headers=staff).json()["received"] == 1
    me = client.get(f"{runner_url}/me", headers=auth).json()
    assert me["shirt_received_at"] and me["proxy_name"] == "Lê Mẹ"
    undone = client.post(f"{staff_url}/undo", json={"token": token}, headers=staff).json()
    assert undone["shirt_received_at"] is None and undone["proxy_name"] == ""

    # check-in chạy, tách riêng với nhận đồ
    assert client.post(f"{staff_url}/checkin", json={"token": token}).status_code == 401
    assert client.post(f"{staff_url}/checkin", json={"token": token}, headers=staff).json()["checked_in_at"]
    assert client.post(f"{staff_url}/checkin", json={"token": token}, headers=staff).status_code == 409
    assert {k: v for k, v in client.get(f"{staff_url}/stats", headers=staff).json().items() if k in ("total", "received", "checked_in")} == {"total": 2, "received": 0, "checked_in": 1}
    assert client.get(f"{runner_url}/me", headers=auth).json()["checked_in_at"]
    assert client.post(f"{staff_url}/checkin/undo", json={"token": token},
                       headers=staff).json()["checked_in_at"] is None
    with database.SessionLocal() as db:   # nhật ký ghi tên tài khoản nhân viên
        assert db.scalar(select(func.count()).select_from(AdminLog)
                         .where(AdminLog.username == "quaypk", AdminLog.action == "Check-in")) == 1

    # huy chương: theo Đối tượng "... · Có/Không huy chương"; mỗi BIB chỉ phát một lần
    from app.db import Runner
    from app.runners import has_medal, qr_caption
    assert has_medal("Sinh viên · Có huy chương") and not has_medal("Sinh viên · Không huy chương")
    assert not has_medal("") and qr_caption("501", "Không huy chương") == "BIB 501 - KHONG HUY CHUONG"
    from app.runners import medal_badge
    from app.vision import qr_png, qr_svg, read_qr
    assert (medal_badge("6 km", "SV · Có huy chương"), medal_badge("3 km", "SV · Không huy chương")) == ("HC", "")
    medal_png = qr_png(link, caption="BIB 501 - CO HUY CHUONG", badge="HC")   # hình huy chương giữa mã vẫn quét được
    small = cv2.resize(cv2.imdecode(np.frombuffer(medal_png, np.uint8), 1), (220, 236))
    assert read_qr(cv2.imencode(".jpg", small)[1].tobytes()) == link
    assert qr_svg(link, badge="HC").count("<path") == 4 and qr_svg(link).count("<path") == 1
    with database.SessionLocal.begin() as db:
        for p, bib in db.execute(select(RunnerProfile, Runner.bib).join(Runner, Runner.id == RunnerProfile.runner_id)):
            p.category = "Sinh viên · Có huy chương" if bib == "501" else "Sinh viên · Không huy chương"
    medal_of = lambda t: client.get(f"{staff_url}/runner", params={"t": t}, headers=staff).json()  # noqa: E731
    assert (medal_of(token)["medal"], medal_of(token)["medal_given_at"]) == (True, None)
    assert medal_of(other["token"])["medal"] is False
    no_medal = client.post(f"{staff_url}/medal", json={"token": other["token"]}, headers=staff)
    assert no_medal.status_code == 409 and "KHÔNG có huy chương" in no_medal.json()["detail"]
    assert client.post(f"{staff_url}/medal", json={"token": token}).status_code == 401
    assert client.post(f"{staff_url}/medal", json={"token": token}, headers=staff).json()["medal_given_at"]
    twice = client.post(f"{staff_url}/medal", json={"token": token}, headers=staff)
    assert twice.status_code == 409 and "đã nhận huy chương" in twice.json()["detail"]
    assert client.get(f"{staff_url}/stats", headers=staff).json()["medals"] == 1
    assert {r["bib"]: r["medal"] for r in search("079201005555").json()["results"]} == {"501": True}
    assert client.post(f"{staff_url}/medal/undo", json={"token": token}, headers=staff).json()["medal_given_at"] is None
    assert client.get(f"{staff_url}/stats", headers=staff).json()["medals"] == 0

    # đóng nhận racekit hoặc khoá tài khoản thì phiên ở quầy dừng ngay
    set_pickup("pickup", False)
    assert client.get(f"{staff_url}/stats", headers=staff).status_code == 401
    assert client.get(f"{runner_url}/qr", headers=auth).status_code == 404
    set_pickup("pickup", True)
    staff = {"X-Staff-Session": staff_login("quaypk", "mat-khau-quay").json()["session"]}
    with database.SessionLocal.begin() as db:
        db.scalar(select(AdminUser).where(AdminUser.username == "quaypk")).is_active = False
    assert client.get(f"{staff_url}/stats", headers=staff).status_code == 401
    assert staff_login("quaypk", "mat-khau-quay").status_code == 403

    # sửa điều khoản thì VĐV phải xác nhận lại
    set_terms("pickup", "Bản điều khoản mới.")
    assert client.get(f"{runner_url}/me", headers=auth).json()["terms_accepted"] is False
    for page in ("/staff?e=pickup", "/runner?e=pickup", "/static/staff.js"):
        assert client.get(page).status_code == 200
    with database.SessionLocal.begin() as db:      # mở lại tài khoản quầy đã khoá ở trên
        db.scalar(select(AdminUser).where(AdminUser.username == "quaypk")).is_active = True
    staff = {"X-Staff-Session": staff_login("quaypk", "mat-khau-quay").json()["session"]}
    # tên in trên BIB: không dấu, không phân biệt hoa thường, bỏ qua dấu cách; khớp trọn chữ xếp trước
    import_runners("pickup", ("Số BIB,Họ tên,Tên BIB,SĐT\n503,Nguyễn Văn Huy,ChiHuy,0933333333\n"
                              "504,Trần Minh,Huỳnh,0944444444\n505,Lý Tuấn,Tuấn Huy,0955555555\n").encode())
    assert [r["bib"] for r in search("chi huy").json()["results"]] == ["503"]
    assert [r["bib"] for r in search("TUAN HUY").json()["results"]] == ["505"]
    got = search("huy").json()
    assert [r["bib"] for r in got["results"]] == ["505", "504", "503"] and got["total"] == 3
    assert got["results"][0]["bib_name"] == "Tuấn Huy" and got["results"][0]["medal_given"] is False


def test_runner_emails(client, monkeypatch, tmp_path):
    from app import mailer
    from app.config import settings

    add_event("mail", TMP, kind="run")
    import_runners("mail", ("Số BIB,Họ tên,Tên BIB,Cự ly,SĐT,Email,Đối tượng\n"
                            "11,Võ G,GIA,3 km,0901000011,g@example.com,Giảng viên\n"
                            "12,Lý H,,6 km,0901000012,h@example.com,Cựu sinh viên\n"
                            "13,Mai I,,6 km,0901000013,,Khách lẻ\n").encode())
    with pytest.raises(RunnerDataError, match="PUBLIC_URL"):
        mailer.send("mail")
    monkeypatch.setattr(settings, "public_url", "https://run.example.com/")
    out = tmp_path / "mail.csv"
    assert mailer.export_csv("mail", out) == 2
    text = out.read_text("utf-8-sig")
    assert "https://run.example.com/runner?e=mail" in text and "Mai I" not in text

    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def quit(self): pass
        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "btc@example.com")
    stats = mailer.send("mail", delay=0, progress=lambda _: None)
    assert stats == {"sent": 2, "failed": []}
    assert sent[0]["To"] == "g@example.com" and "11" in sent[0]["Subject"]
    body = sent[0].get_body(("plain",)).get_content()
    assert "Võ G" in body and "GIA" in body and "https://run.example.com/runner?e=mail" in body
    # bản HTML: thẻ pass (tên, BIB, cự ly) + nút Không gian Runner, nội dung được escape
    page = sent[0].get_body(("html",)).get_content()
    assert "Runner pass" in page and "Võ G" in page and "https://run.example.com/runner?e=mail" in page
    assert "<script" not in page
    # mã QR: nhúng trong thẻ pass (cid) và đính kèm PNG để tải về; đọc lại ra đường dẫn trang quầy
    assert "cid:" in page
    files = {p.get_filename(): p.get_content() for p in sent[0].iter_attachments()}
    assert set(files) == {"QR-BIB-11.png"}
    qr_img = cv2.imdecode(np.frombuffer(files["QR-BIB-11.png"], np.uint8), cv2.IMREAD_COLOR)
    assert cv2.QRCodeDetector().detectAndDecode(qr_img)[0].startswith("https://run.example.com/staff?e=mail&t=")
    assert mailer.send("mail", delay=0)["sent"] == 0  # đã gửi rồi thì không gửi lại
    assert mailer.send("mail", resend=True, bibs=["12"], delay=0, progress=lambda _: None)["sent"] == 1

    bad = tmp_path / "mau.txt"
    bad.write_text("Tiêu đề: Chào {ten_sai}\n\nNội dung", "utf-8")
    with pytest.raises(RunnerDataError, match="ten_sai"):
        mailer.send("mail", template=bad, resend=True, delay=0)
    bad.write_text("Không có tiêu đề", "utf-8")
    with pytest.raises(RunnerDataError, match="Tiêu đề"):
        mailer.load_template(bad)

    # sơ đồ và giờ đóng đường theo đúng cự ly
    html_3 = sent[0].get_body(("html",)).get_content()
    assert "map-3km.jpg" in html_3 and "07:55" in html_3
    html_6 = sent[-1].get_body(("html",)).get_content()
    assert "map-6km.jpg" in html_6 and "08:25" in html_6

    # gửi nền từ trang quản trị: chỉ gửi cho người chưa nhận, xong thì cập nhật trạng thái
    import time as _time
    with database.SessionLocal.begin() as db:
        db.query(RunnerProfile).update({RunnerProfile.email_sent_at: None})
    sent.clear()
    assert mailer.email_counts("mail") == {"with_email": 2, "sent": 0, "unsent": 2}
    finished = []
    mailer.start_job("mail", "boss", delay=0, on_done=finished.append)
    for _ in range(100):
        if finished:
            break
        _time.sleep(0.05)
    assert finished and finished[0]["sent"] == 2 and finished[0]["error"] == ""
    assert mailer.email_counts("mail")["unsent"] == 0
    assert len(sent) == 2


def test_landing_page(client, monkeypatch):
    from app.config import settings

    assert client.get("/api/site").json()["landing_event"] is None
    assert "event-list" in client.get("/").text  # không cấu hình: trang tìm ảnh như cũ
    monkeypatch.setattr(settings, "landing_event", "hcmiu-run-2026")
    home = client.get("/")
    assert home.status_code == 200 and "HCMIU" in home.text and "landing.js" in home.text
    assert "event-list" in client.get("/?e=hcmiu-run-2026").text  # trang tìm ảnh vẫn mở được
    assert client.get("/api/site").json()["landing_event"] == "hcmiu-run-2026"
    for path in ("/static/hcmiu/landing.css", "/static/hcmiu/landing.js", "/static/hcmiu/img/cover.jpg",
                 "/static/hcmiu/img/map-6km.jpg", "/static/fonts/fonts.css"):
        assert client.get(path).status_code == 200, path
    assert "style=" not in home.text and "<script>" not in home.text  # CSP không cho style/script nội tuyến
    monkeypatch.setattr(settings, "landing_page", "../main.py")
    assert "event-list" in client.get("/").text  # không cho trỏ ra ngoài thư mục static


def test_admin_dashboard(client, monkeypatch):
    from app.config import settings
    from app.db import AdminUser

    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="boss", full_name="Trưởng ban", password_hash=hash_code("mat-khau-dai")))
    api = "/api/admin"
    assert client.get(f"{api}/overview").status_code == 401
    assert client.post(f"{api}/login", json={"username": "boss", "password": "sai-roi-nhe"}).status_code == 403
    assert client.post(f"{api}/login", json={"username": "khong-co", "password": "mat-khau-dai"}).status_code == 403
    login = client.post(f"{api}/login", json={"username": "BOSS ", "password": "mat-khau-dai"}).json()
    auth = {"X-Admin-Session": login["session"]}
    assert client.get(f"{api}/me", headers=auth).json()["full_name"] == "Trưởng ban"

    # tạo sự kiện, nhập VĐV bằng file tải lên, thống kê
    source = TMP / "admin-src"
    source.mkdir(exist_ok=True)
    bad = client.post(f"{api}/events", headers=auth, json={"slug": "Sai Slug", "name": "x", "source_dir": str(source)})
    assert bad.status_code == 400
    assert client.post(f"{api}/events", headers=auth, json={"slug": "adm", "name": "Giải admin", "kind": "run",
                                                             "source_dir": str(TMP / "khong-co")}).status_code == 400
    assert client.post(f"{api}/events", headers=auth, json={"slug": "adm", "name": "Giải admin", "kind": "run",
                                                             "source_dir": str(source), "bib_enabled": True}).status_code == 200
    csv_data = "Số BIB,Họ tên,SĐT,Size áo,Cự ly\n701,Ngô E,0933333333,L,6 km\n702,Đỗ F,0944444444,M,3 km\n"
    bad_csv = client.post(f"{api}/events/adm/runners/import", headers=auth, files={"file": ("a.csv", b"BIB\n1\n")})
    assert bad_csv.status_code == 400 and "Thiếu cột" in bad_csv.json()["detail"]
    stats = client.post(f"{api}/events/adm/runners/import", headers=auth,
                        files={"file": ("ds.csv", csv_data.encode())}).json()
    assert (stats["new"], stats["updated"]) == (2, 0)
    ev = {e["slug"]: e for e in client.get(f"{api}/overview", headers=auth).json()["events"]}["adm"]
    assert (ev["runners"], ev["shirts_received"], ev["is_active"]) == (2, 0, True)

    # tìm, sửa VĐV, phát áo thủ công, xuất CSV
    found = client.get(f"{api}/events/adm/runners", params={"q": "ngo"}, headers=auth).json()
    assert found["total"] in (0, 1)  # SQLite LIKE không bỏ dấu; tìm theo BIB và số điện thoại chắc chắn được
    assert client.get(f"{api}/events/adm/runners", params={"q": "701"}, headers=auth).json()["total"] == 1
    assert client.get(f"{api}/events/adm/runners", params={"q": "4444"}, headers=auth).json()["results"][0]["bib"] == "702"
    edited = client.patch(f"{api}/events/adm/runners/701", headers=auth, json={"shirt_size": "XL", "phone": "+84933333399"})
    assert (edited.json()["shirt_size"], edited.json()["phone"]) == ("XL", "0933333399")
    assert client.patch(f"{api}/events/adm/runners/701", headers=auth, json={"phone": "123"}).status_code == 400
    assert client.post(f"{api}/events/adm/runners/701/pickup", headers=auth).json()["shirt_received_at"]
    assert client.post(f"{api}/events/adm/runners/701/pickup", headers=auth).status_code == 409
    received = client.get(f"{api}/events/adm/runners", params={"status": "received"}, headers=auth).json()
    assert [r["bib"] for r in received["results"]] == ["701"]
    sizes = {s["key"]: s for s in client.get(f"{api}/events/adm/breakdown", headers=auth).json()["sizes"]}
    assert (sizes["XL"]["total"], sizes["XL"]["received"]) == (1, 1)
    exported = client.get(f"{api}/events/adm/runners.csv", headers=auth)
    assert exported.status_code == 200 and "Ngô E" in exported.content.decode("utf-8-sig")
    assert client.post(f"{api}/events/adm/runners/701/pickup", params={"received": False},
                       headers=auth).json()["shirt_received_at"] is None
    assert client.get(f"{api}/events/adm/runners/701/photo", headers=auth).status_code == 404

    # thêm VĐV thủ công: chuẩn hoá như CSV, báo trùng BIB, đăng nhập Không gian Runner được, sửa thêm, xoá nhầm
    add = f"{api}/events/adm/runners"
    manual = {"bib": " u60100 ", "full_name": "Nguyễn Văn Tay", "bib_name": "Lab 701", "distance": "6 km",
              "shirt_size": "Nam - XL", "phone": "+84946700300", "birth_date": "1996-09-02",
              "email": "Tay@Example.com", "category": "Cựu SV · Có huy chương", "id_number": "095096000001"}
    made = client.post(add, headers=auth, json=manual)
    assert made.status_code == 200, made.text
    made = made.json()
    assert (made["bib"], made["phone"], made["email"], made["birth_date"], made["has_id_number"], made["warnings"]) == \
        ("U60100", "0946700300", "tay@example.com", "02/09/1996", True, [])
    assert client.post(add, headers=auth, json=manual).status_code == 409
    assert client.post(add, headers=auth, json={**manual, "bib": "x-1", "phone": "123"}).status_code == 400
    assert client.post(add, headers=auth, json={**manual, "bib": "x-1", "birth_date": "31/02/2000"}).status_code == 400
    assert client.post(add, headers=auth, json={**manual, "bib": "x-1", "email": "sai"}).status_code == 400
    assert client.post(add, headers=auth, json={**manual, "bib": "!!", }).status_code == 400
    bare = client.post(add, headers=auth, json={"bib": "799", "full_name": "Chỉ Có Tên"}).json()
    assert bare["warnings"] and bare["phone"] == ""
    opts = client.get(f"{add}/options", headers=auth).json()
    assert "Nam - XL" in opts["sizes"] and "Cựu SV · Có huy chương" in opts["categories"]
    assert client.get(f"{add}", params={"q": "U60100"}, headers=auth).json()["total"] == 1
    from sqlalchemy import select as select_
    with database.SessionLocal() as db:
        from app import runners as runners_mod
        from app.db import Event as _Event
        ev_id = db.scalar(select_(_Event.id).where(_Event.slug == "adm"))
        assert [r.bib for r in runners_mod.find_for_login(db, ev_id, id_number="095096000001")] == ["U60100"]
        assert [r.bib for r in runners_mod.find_for_login(db, ev_id, phone="0946700300",
                                                          birth=__import__("datetime").date(1996, 9, 2))] == ["U60100"]
    fixed = client.patch(f"{add}/799", headers=auth, json={"birth_date": "01/01/2001", "phone": "0911222333",
                                                           "category": "Sinh viên", "id_number": ""}).json()
    assert (fixed["birth_date"], fixed["phone"], fixed["category"], fixed["warnings"]) == \
        ("01/01/2001", "0911222333", "Sinh viên", [])
    assert client.patch(f"{add}/U60100", headers=auth, json={"clear_id_number": True}).json()["has_id_number"] is False
    assert client.post(f"{add}/799/pickup", headers=auth).status_code == 200
    assert client.delete(f"{add}/799", headers=auth).status_code == 409   # đã nhận đồ thì không xoá
    client.post(f"{add}/799/pickup", params={"received": False}, headers=auth)
    assert client.delete(f"{add}/799", headers=auth).status_code == 200
    assert client.delete(f"{add}/U60100", headers=auth).status_code == 200
    assert client.get(f"{add}", params={"q": "799"}, headers=auth).json()["total"] == 0
    actions = [r["action"] for r in client.get(f"{api}/logs", headers=auth).json()["results"]]
    assert "Thêm VĐV" in actions and "Xoá VĐV" in actions

    # người nhận thay: hiện trong danh sách, lọc được, phát áo trên dashboard chỉ cho người đã khai báo
    from datetime import datetime as _dt

    from sqlalchemy import select

    from app.db import Runner, RunnerProxy
    pickup_701 = f"{api}/events/adm/runners/701/pickup"
    assert client.post(pickup_701, params={"proxy": True}, headers=auth).status_code == 400
    with database.SessionLocal.begin() as db:
        r701 = db.scalar(select(Runner).where(Runner.bib == "701"))
        db.add(RunnerProxy(runner_id=r701.id, event_id=r701.event_id, name="Ngô Mẹ", phone="0977000111",
                           id_last4="9876", declared_at=_dt.now()))
    listed = client.get(f"{api}/events/adm/runners", params={"status": "proxy"}, headers=auth).json()["results"]
    assert [(r["bib"], r["proxy_declared"]["id_last4"]) for r in listed] == [("701", "9876")]
    given = client.post(pickup_701, params={"proxy": True}, headers=auth).json()
    assert (given["proxy_name"], given["proxy_phone"]) == ("Ngô Mẹ", "0977000111")
    by_proxy = client.get(f"{api}/events/adm/runners", params={"status": "proxy_received"}, headers=auth).json()
    assert [r["bib"] for r in by_proxy["results"]] == ["701"]
    assert "Ngô Mẹ" in client.get(f"{api}/events/adm/runners.csv", headers=auth).content.decode("utf-8-sig")
    client.post(pickup_701, params={"received": False}, headers=auth)

    # điều khoản, mã nhân viên, đóng sự kiện
    assert client.put(f"{api}/events/adm/terms", headers=auth, json={"text": "  "}).status_code == 400
    assert client.put(f"{api}/events/adm/terms", headers=auth, json={"text": "Cam kết."}).json()["text"] == "Cam kết."
    opened = client.put(f"{api}/events/adm/pickup", headers=auth, json={"open": True}).json()
    assert opened["pickup_open"] is True
    listed = {e["slug"]: e for e in client.get(f"{api}/overview", headers=auth).json()["events"]}
    assert listed["adm"]["pickup_enabled"] is True
    pending = client.get(f"{api}/events/adm/runners", params={"status": "terms_pending"}, headers=auth).json()
    assert pending["total"] == 2
    assert client.patch(f"{api}/events/adm", headers=auth, json={"is_active": False}).status_code == 200
    assert "adm" not in {e["slug"] for e in client.get("/api/events").json()}
    assert client.get(f"{api}/events/adm/terms", headers=auth).status_code == 200  # admin vẫn xem được

    # tài khoản: tạo, khoá thì phiên bị huỷ, không tự khoá mình
    other = client.post(f"{api}/admins", headers=auth, json={"username": "phu.ta", "password": "12345678"}).json()
    assert client.post(f"{api}/admins", headers=auth, json={"username": "phu.ta", "password": "12345678"}).status_code == 409
    assert client.post(f"{api}/admins", headers=auth, json={"username": "x", "password": "12345678"}).status_code == 400
    other_auth = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "phu.ta", "password": "12345678"})
                  .json()["session"]}
    assert client.get(f"{api}/me", headers=other_auth).status_code == 200
    assert client.patch(f"{api}/admins/{other['id']}", headers=auth, json={"is_active": False}).status_code == 200
    assert client.get(f"{api}/me", headers=other_auth).status_code == 401
    assert client.patch(f"{api}/admins/{login['admin']['id']}", headers=auth, json={"is_active": False}).status_code == 400
    actions = [r["action"] for r in client.get(f"{api}/logs", headers=auth).json()["results"]]
    assert "Tạo sự kiện" in actions and "Phát áo" in actions and "Sửa tài khoản admin" in actions
    assert client.post(f"{api}/logout", headers=auth).status_code == 200
    assert client.get(f"{api}/me", headers=auth).status_code == 401

    # link đặt mật khẩu dùng một lần
    from app.admin import new_setup_link, setup_hash
    token, stored = new_setup_link()
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="moi", password_hash=stored))
        db.add(AdminUser(username="het-han", password_hash=setup_hash("ma-cu-het-han-roi", 1)))
    assert client.post(f"{api}/login", json={"username": "moi", "password": stored}).status_code == 403
    assert client.post(f"{api}/setup", json={"token": "ma-cu-het-han-roi", "password": "12345678"}).status_code == 403
    assert client.post(f"{api}/setup", json={"token": token, "password": "ngan"}).status_code == 400
    done = client.post(f"{api}/setup", json={"token": token, "password": "mat-khau-moi-1"})
    assert done.status_code == 200 and done.json()["admin"]["username"] == "moi"
    assert client.get(f"{api}/me", headers={"X-Admin-Session": done.json()["session"]}).status_code == 200
    assert client.post(f"{api}/setup", json={"token": token, "password": "mat-khau-moi-2"}).status_code == 403
    assert client.post(f"{api}/login", json={"username": "moi", "password": "mat-khau-moi-1"}).status_code == 200

    # trang và tên miền quản trị
    page = client.get("/admin")
    assert page.status_code == 200 and "admin.js" in page.text and "style=" not in page.text and "<script>" not in page.text
    monkeypatch.setattr(settings, "admin_host", "run-dashboard.iuoss.com")
    assert client.get("/admin", headers={"host": "run.iuoss.com"}).status_code == 404
    assert client.post(f"{api}/login", headers={"host": "run.iuoss.com"}, json={"username": "a", "password": "b"}).status_code == 404
    assert client.get("/admin", headers={"host": "run-dashboard.iuoss.com"}).status_code == 200
    home = client.get("/", headers={"host": "run-dashboard.iuoss.com"}, follow_redirects=False)
    assert home.status_code == 302 and home.headers["location"] == "/admin"
    assert client.get("/admin", headers={"host": "localhost:8100"}).status_code == 200
    # qua Cloudflare thì không được giả là localhost
    assert client.get("/admin", headers={"host": "localhost", "cf-connecting-ip": "1.2.3.4"}).status_code == 404
    assert client.get("/", headers={"host": "run.iuoss.com"}).status_code == 200


@pytest.mark.skipif(not (FACES / "two_people.jpg").exists(), reason="cần TEST_FACES_DIR")
def test_face_search_end_to_end(client):
    source = TMP / "grad"
    (source / "sub").mkdir(parents=True)
    for name in ("obama.jpg", "biden.jpg", "two_people.jpg"):
        shutil.copy(FACES / name, source / "sub" / name)
    add_event("grad", source, allow_original=True)
    assert index_event("grad", jobs=2)["new"] == 3
    with database.SessionLocal() as db:
        names = {p.token: Path(p.rel_path).name for p in db.query(Photo)}

    def detect(path):
        r = client.post("/api/events/grad/detect", data={"consent": "true"},
                        files={"file": ("x.jpg", Path(path).read_bytes())})
        assert r.status_code == 200, r.text
        return r.json()

    def find(session, faces, mode="any"):
        r = client.post("/api/events/grad/search", json={"session": session, "faces": faces, "mode": mode})
        assert r.status_code == 200, r.text
        return r.json()["results"]

    one = detect(FACES / "obama2.jpg")  # ảnh khác của cùng người
    assert len(one["faces"]) == 1
    results = find(one["session"], [0])
    assert {names[p["id"]] for p in results} == {"obama.jpg", "two_people.jpg"}
    assert client.get(results[0]["download"]).status_code == 200

    two = detect(FACES / "two_people.jpg")
    assert len(two["faces"]) == 2
    assert {names[p["id"]] for p in find(two["session"], [0, 1])} == {"obama.jpg", "biden.jpg", "two_people.jpg"}
    assert [names[p["id"]] for p in find(two["session"], [0, 1], "all")] == ["two_people.jpg"]
    assert len(find(two["session"], [0])) == 2

    index = FaceIndex(database.SessionLocal, refresh_seconds=0)
    with database.SessionLocal() as db:
        event_id = db.query(Event).filter_by(slug="grad").one().id
    assert len(index.get(event_id)[0]) == 4
    (source / "sub" / "biden.jpg").unlink()
    index_event("grad")
    assert len(index.get(event_id)[0]) == 3  # bộ nhớ tự cập nhật khi ảnh bị xoá


def test_feature_toggles_and_permissions(client):
    """Tắt tìm ảnh / chứng nhận thì máy chủ chặn; tài khoản chỉ làm được việc vai trò cho phép."""
    from app.db import AdminUser

    add_event("flags", TMP, kind="run")
    import_runners("flags", "Số BIB,Họ tên,SĐT,CCCD\n901,Hà K,0901000901,001203000901\n".encode())
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="chu", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
    api = "/api/admin"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "chu", "password": "mat-khau-chu"})
            .json()["session"]}
    me = client.get(f"{api}/me", headers=boss).json()
    assert me["role"] == "Quản trị viên" and "admins" in me["permissions"]  # chưa gán vai trò: toàn quyền

    # tắt tìm ảnh và chứng nhận
    put = client.put(f"{api}/events/flags/features", headers=boss, json={"photos": False, "certificate": False})
    assert put.status_code == 200 and put.json()["values"]["photos"] is False
    assert client.put(f"{api}/events/flags/features", headers=boss, json={"khong-co": True}).status_code == 400
    listed = {e["slug"]: e for e in client.get("/api/events").json()}["flags"]
    assert listed["features"] == {"photos": False, "certificate": False, "upload": True, "racekit": True, "intro": True, "facts": True,
                                  "schedule": True, "course": True, "after": True}
    assert client.get("/api/events/flags/bib/901").status_code == 403
    runner = {"X-Runner-Session": client.post("/api/events/flags/runner/login",
                                              json={"id_number": "001203000901"}).json()["session"]}
    assert client.get("/api/events/flags/runner/me", headers=runner).json()["features"]["certificate"] is False
    # bộ đếm: đăng nhập + gọi API bằng phiên = 1 VĐV, 1 lượt đăng nhập; mở trang chủ được đếm
    client.get("/", headers={"User-Agent": "Mozilla/5.0 (iPhone)"})
    client.get("/", headers={"User-Agent": "Mozilla/5.0 (iPhone)"})
    seen = client.get(f"{api}/visits", headers=boss).json()
    assert seen["runners_ever"]["flags"] == 1 and seen["days"][0]["logins"] >= 1
    assert seen["days"][0]["pages"]["home"] >= 2 and seen["days"][0]["visitors"] >= 1
    upload = client.post("/api/events/flags/runner/photo", headers=runner,
                         files={"file": ("x.jpg", vision.to_jpeg(bib_image()))})
    assert upload.status_code == 403 and "tạm đóng" in upload.json()["detail"]
    client.put(f"{api}/events/flags/features", headers=boss, json={"photos": True})
    assert client.get("/api/events/flags/bib/901").status_code != 403  # mở lại (404: sự kiện thử không bật BIB)

    # vai trò: Nhân viên quầy chỉ phát đồ và xem VĐV
    data = client.get(f"{api}/roles", headers=boss).json()
    by_name = {r["name"]: r for r in data["roles"]}
    assert set(by_name) >= {"Quản trị viên", "Điều hành", "Nhân viên quầy", "Chỉ xem"}
    assert {p["key"] for p in data["permissions"]} >= {"pickup", "admins", "landing", "logs"}
    desk = by_name["Nhân viên quầy"]
    made = client.post(f"{api}/admins", headers=boss, json={"username": "quay1", "password": "12345678",
                                                            "role_id": desk["id"]}).json()
    assert made["role"] == "Nhân viên quầy"
    staff = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "quay1", "password": "12345678"})
             .json()["session"]}
    assert client.get(f"{api}/events/flags/runners", headers=staff).status_code == 200
    assert client.post(f"{api}/events/flags/runners/901/pickup", headers=staff).status_code == 200
    denied = client.get(f"{api}/events/flags/runners.csv", headers=staff)
    assert denied.status_code == 403 and "không có quyền" in denied.json()["detail"]
    for method, path in (("put", "/events/flags/features"), ("get", "/admins"), ("get", "/logs"),
                         ("get", "/roles"), ("patch", "/events/flags")):
        assert client.request(method.upper(), f"{api}{path}", headers=staff, json={}).status_code == 403, path
    # tự đổi mật khẩu thì được, tự nâng vai trò thì không
    assert client.patch(f"{api}/admins/{made['id']}", headers=staff, json={"password": "87654321"}).status_code == 200
    assert client.patch(f"{api}/admins/{made['id']}", headers=staff,
                        json={"role_id": by_name["Quản trị viên"]["id"]}).status_code == 403

    # ma trận quyền: cấp thêm xuất CSV cho Nhân viên quầy, có hiệu lực ngay
    edited = client.put(f"{api}/roles/{desk['id']}", headers=boss, json={
        "name": desk["name"], "description": desk["description"],
        "permissions": desk["permissions"] + ["runners.export"]})
    assert edited.status_code == 200 and "runners.export" in edited.json()["permissions"]
    assert client.get(f"{api}/events/flags/runners.csv", headers=staff).status_code == 200
    assert client.put(f"{api}/roles/{by_name['Quản trị viên']['id']}", headers=boss,
                      json={"name": "x", "permissions": []}).status_code == 400
    assert client.delete(f"{api}/roles/{desk['id']}", headers=boss).status_code == 409  # còn người dùng
    extra = client.post(f"{api}/roles", headers=boss, json={"name": "Tạm", "permissions": ["logs"]}).json()
    assert client.delete(f"{api}/roles/{extra['id']}", headers=boss).status_code == 200

    # không để hệ thống mất hết người quản lý tài khoản
    me = client.get(f"{api}/me", headers=boss).json()
    viewer = by_name["Chỉ xem"]["id"]
    others = [a for a in client.get(f"{api}/admins", headers=boss).json()
              if a["id"] != me["id"] and a["is_active"] and "admins" in a["permissions"]]
    for a in others:
        client.patch(f"{api}/admins/{a['id']}", headers=boss, json={"is_active": False})
    lost = client.patch(f"{api}/admins/{me['id']}", headers=boss, json={"role_id": viewer})
    assert lost.status_code == 400 and "ít nhất một" in lost.json()["detail"]
    for a in others:
        client.patch(f"{api}/admins/{a['id']}", headers=boss, json={"is_active": True})

    # nhật ký: lọc, có cả thao tác của quầy
    logs = client.get(f"{api}/logs", headers=boss, params={"q": "Bật/tắt"}).json()
    assert logs["total"] >= 2 and all("Bật/tắt" in r["action"] for r in logs["results"])
    assert client.get(f"{api}/logs", headers=boss, params={"username": "quay1"}).json()["total"] >= 1
    assert client.get(f"{api}/logs", headers=boss, params={"since": "hom-qua"}).status_code == 400
    csv_logs = client.get(f"{api}/logs.csv", headers=boss)
    assert csv_logs.status_code == 200 and "Thời gian" in csv_logs.content.decode("utf-8-sig")


def test_event_hub(client, monkeypatch):
    """Dashboard tổng (HUB_HOST): "/" là trang chọn sự kiện; /admin và dashboard Yearbook mở thẳng ở tên miền này;
    tên miền cũ vẫn chạy như trước."""
    from app.config import settings
    from app.db import AdminUser

    add_event("hubrun", TMP, kind="run")
    add_event("hubgrad", TMP, kind="graduation")
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="hubboss", full_name="Chủ Hub", password_hash=hash_code("mat-khau-chu")))
    monkeypatch.setattr(settings, "admin_host", "run-dashboard.example.com")
    monkeypatch.setattr(settings, "hub_host", "event-dashboard.example.com")
    hub, public = {"host": "event-dashboard.example.com"}, {"host": "run.example.com"}

    page = client.get("/", headers=hub)
    assert page.status_code == 200 and "hub.js" in page.text and "<script>" not in page.text
    assert "hub.js" not in client.get("/", headers=public).text   # trang người dùng không đổi
    old = client.get("/", headers={"host": "run-dashboard.example.com"}, follow_redirects=False)
    assert old.status_code == 302 and old.headers["location"] == "/admin"   # tên miền cũ vẫn như trước

    login = client.post("/api/admin/login", headers=hub, json={"username": "hubboss", "password": "mat-khau-chu"})
    auth = {**hub, "X-Admin-Session": login.json()["session"]}
    data = client.get("/api/admin/hub", headers=auth).json()
    cards = {e["slug"]: e for e in data["events"]}
    assert {"hubrun", "hubgrad"} <= set(cards) and cards["hubrun"]["kind"] == "run" and "medals" in cards["hubrun"]
    assert data["yearbook"]["url"] == "/yb-admin" and "ok" in data["yearbook"]   # Quản trị viên thấy thẻ Yearbook
    assert data["hosts"]["hub"] == "event-dashboard.example.com"
    assert client.get("/api/admin/hub", headers=hub).status_code == 401
    assert client.get("/api/admin/hub", headers={**public, "X-Admin-Session": auth["X-Admin-Session"]}).status_code == 404

    # /admin và dashboard Yearbook (không cần header proxy) mở được ở dashboard tổng, không mở ở tên miền công khai
    assert client.get("/admin", headers=hub).status_code == 200
    assert client.get("/yb-admin", headers=hub).status_code == 200
    assert client.get("/admin/assets/yb.js", headers=hub).status_code == 200
    assert client.get("/admin/fonts/fonts.css", headers=hub).status_code == 200
    assert client.get("/yb-admin", headers=public).status_code == 404
    assert client.get("/admin/assets/yb.js", headers=public).status_code == 404
    assert client.get("/api/yb/me", headers={**public, "X-Admin-Session": auth["X-Admin-Session"]}).status_code == 404
    assert client.get("/api/admin/overview", headers=auth).json()["system"]["hub_host"] == "event-dashboard.example.com"


def test_staff_page_on_admin_host(client, monkeypatch):
    """Có ADMIN_HOST: QR nhận đồ trỏ về tên miền quản trị, /staff ở tên miền khác tự chuyển sang đó."""
    from app.config import settings

    monkeypatch.setattr(settings, "admin_host", "dash.example.com")
    moved = client.get("/staff?e=pickup&t=abc.def", follow_redirects=False)
    assert moved.status_code == 302 and moved.headers["location"] == "https://dash.example.com/staff?e=pickup&t=abc.def"
    assert client.get("/staff?e=pickup", headers={"host": "dash.example.com"}).status_code == 200
    auth = {"X-Runner-Session": client.post("/api/events/pickup/runner/login",
                                            json={"phone": "0911111111", "birth_date": "05/06/2001"}).json()["session"]}
    client.post("/api/events/pickup/runner/terms/accept", headers=auth)
    svg = client.get("/api/events/pickup/runner/qr", headers=auth).text
    size = int(svg.split('width="')[1].split('"')[0])
    img = np.full((size, size), 255, np.uint8)
    for x, y in re.findall(r"M(\d+),(\d+)h", svg):
        img[int(y):int(y) + 8, int(x):int(x) + 8] = 0
    link = cv2.QRCodeDetector().detectAndDecode(cv2.cvtColor(img, cv2.COLOR_GRAY2BGR))[0]
    assert link.startswith("https://dash.example.com/staff?e=pickup&t=")


def test_waiver_and_smtp_admin_only(client, monkeypatch):
    """Đơn miễn trừ và SMTP: chỉ vai trò Quản trị viên; mật khẩu SMTP mã hoá, không trả về trình duyệt."""
    from app import mailer
    from app.db import AdminUser, AppSetting

    add_event("wv", TMP, kind="run")
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="qtv", password_hash=hash_code("mat-khau-qtv")))
    api = "/api/admin"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "qtv", "password": "mat-khau-qtv"})
            .json()["session"]}
    assert client.get(f"{api}/me", headers=boss).json()["is_admin"] is True
    roles = {r["name"]: r["id"] for r in client.get(f"{api}/roles", headers=boss).json()["roles"]}
    client.post(f"{api}/admins", headers=boss, json={"username": "dieuhanh", "password": "12345678",
                                                     "role_id": roles["Điều hành"]})
    ops = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "dieuhanh", "password": "12345678"})
           .json()["session"]}
    assert client.get(f"{api}/me", headers=ops).json()["is_admin"] is False

    # Điều hành có quyền "terms" (mã phát áo) nhưng không sửa được đơn miễn trừ
    assert client.put(f"{api}/events/wv/pickup", headers=ops, json={"open": True}).status_code == 200
    denied = client.put(f"{api}/events/wv/terms", headers=ops, json={"text": "Bản của điều hành"})
    assert denied.status_code == 403 and "Quản trị viên" in denied.json()["detail"]
    assert client.put(f"{api}/events/wv/terms", headers=boss, json={"text": "Tôi tự chịu trách nhiệm."}).status_code == 200
    assert client.get(f"{api}/events/wv/terms", headers=boss).json()["text"] == "Tôi tự chịu trách nhiệm."

    # SMTP
    for method, path in (("GET", "/smtp"), ("PUT", "/smtp"), ("POST", "/smtp/test")):
        assert client.request(method, f"{api}{path}", headers=ops, json={"to": "a@b.cd"}).status_code == 403
    body = {"host": "smtp.example.com", "port": 587, "ssl": False, "user": "btc@example.com",
            "password": "app-password-bi-mat", "keep_password": False, "from": "btc@example.com",
            "from_name": "HCMIU Run", "reply_to": ""}
    saved = client.put(f"{api}/smtp", headers=boss, json=body).json()
    assert saved["has_password"] and saved["source"] == "web" and "password" not in saved
    assert "app-password-bi-mat" not in client.get(f"{api}/smtp", headers=boss).text
    with database.SessionLocal() as db:
        stored = db.get(AppSetting, "smtp.password").value
    assert stored.startswith("v1:") and "app-password" not in stored
    assert mailer.smtp_config()["password"] == "app-password-bi-mat"
    # để trống mật khẩu khi lưu lại thì giữ mật khẩu cũ
    client.put(f"{api}/smtp", headers=boss, json={**body, "password": "", "keep_password": True, "port": 465, "ssl": True})
    assert mailer.smtp_config()["password"] == "app-password-bi-mat" and mailer.smtp_config()["port"] == 465
    assert client.put(f"{api}/smtp", headers=boss, json={**body, "from": "khong-phai-email"}).status_code == 400

    sent = []

    class FakeSSL:
        def __init__(self, host, port, **k): sent.append((host, port))
        def login(self, user, password): sent.append((user, password))
        def send_message(self, msg): sent.append(msg["To"])
        def quit(self): pass

    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSSL)
    assert client.post(f"{api}/smtp/test", headers=boss, json={"to": "nhan@example.com"}).status_code == 200
    assert sent == [("smtp.example.com", 465), ("btc@example.com", "app-password-bi-mat"), "nhan@example.com"]
    assert client.post(f"{api}/smtp/test", headers=boss, json={"to": "sai"}).status_code == 400

    # mẫu email báo BIB: soạn trên dashboard, chỉ Quản trị viên
    tpl = client.get(f"{api}/mail-template", headers=boss).json()
    assert tpl["custom"] is False and "{bib}" in tpl["subject"] and {"ho_ten", "link"} <= {f["key"] for f in tpl["fields"]}
    assert client.get(f"{api}/mail-template", headers=ops).status_code == 403
    mine = {"subject": "BIB {bib} – {su_kien}", "body": "Chào {ho_ten},\nSố BIB: {bib}\nDấu {{ngoặc}}\n{link}"}
    assert client.put(f"{api}/mail-template", headers=ops, json=mine).status_code == 403
    preview = client.post(f"{api}/mail-template/preview", headers=boss, json=mine).json()
    assert preview["subject"].startswith("BIB 3001") and "Dấu {ngoặc}" in preview["body"]
    for bad in ({"body": "Chào {ten_la}"}, {"body": "Thiếu ngoặc {bib"}, {"subject": "  "}):
        assert client.put(f"{api}/mail-template", headers=boss, json={**mine, **bad}).status_code == 400
    assert client.put(f"{api}/mail-template", headers=boss, json=mine).json()["custom"] is True
    assert mailer.load_template(None) == ("BIB {bib} – {su_kien}", mine["body"] + "\n")
    sent.clear()
    assert client.post(f"{api}/mail-template/test", headers=boss, json={**mine, "to": "nhan@example.com"}).status_code == 200
    assert sent[-1] == "nhan@example.com"
    assert client.delete(f"{api}/mail-template", headers=boss).json()["custom"] is False
    assert mailer.load_template(None) == mailer.parse_template(mailer.DEFAULT_TEMPLATE)
    # dọn để test khác (dùng cấu hình .env) không bị ảnh hưởng
    with database.SessionLocal.begin() as db:
        db.query(AppSetting).delete()


def test_rush_cache_and_lanes():
    """Giờ cao điểm: cấu hình giữ trong RAM vài giây; VĐV xếp hàng theo luồng riêng, quầy và quản trị không chờ."""
    import asyncio

    from app.limits import Lanes, TTLCache
    calls = []
    cache = TTLCache(60)
    assert cache.get("k", lambda: calls.append(1) or "v") == "v" and cache.get("k", lambda: calls.append(1)) == "v"
    assert calls == [1]
    cache.clear()
    assert cache.get("k", lambda: "moi") == "moi"
    assert TTLCache(0).get("k", lambda: 1) == 1 and TTLCache(0).get("k", lambda: 2) == 2

    gated = Lanes.gated
    assert gated("/api/site") and gated("/api/events") and gated("/api/events/x/runner/me")
    assert not gated("/api/events/x/staff/runner") and not gated("/api/admin/events") and not gated("/static/a.css")

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()

        async def app(scope, receive, send):
            started.set()
            await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        lanes = Lanes(app, limit=1, max_queue=0, wait=1, cache=cache)
        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request"}

        first = asyncio.create_task(lanes({"type": "http", "path": "/api/site", "method": "GET"}, receive, send))
        await started.wait()
        busy = []
        await lanes({"type": "http", "path": "/api/events", "method": "GET"}, receive, lambda m: busy.append(m) or asyncio.sleep(0))
        assert busy[0]["status"] == 503   # luồng VĐV đầy, hàng đợi 0: báo bận
        # quầy nhân viên không qua hàng đợi
        staff = asyncio.create_task(lanes({"type": "http", "path": "/api/events/x/staff/stats", "method": "GET"}, receive, send))
        release.set()
        await asyncio.gather(first, staff)
        assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200, 200]

    asyncio.run(scenario())


def test_watch_data_export():
    """Xuất dữ liệu chạy ngầm: nhật ký, tình trạng từng VĐV (có huy chương) và bảng tổng hợp theo cự ly."""
    import csv

    from app import datawatch
    add_event("xuatdl", TMP, kind="run")
    import_runners("xuatdl", ("Số BIB,Họ tên,SĐT,Cự ly,Đối tượng,Email\n"
                              "3001,Lê A,0911000001,3 km,Sinh viên · Có huy chương,a@x.vn\n"
                              "6001,Lê B,0911000002,6 km,Sinh viên · Không huy chương,\n").encode())
    out = TMP / "xuat-du-lieu"
    r = datawatch.export_once("xuatdl", out)
    assert r["runners"] == 2 and all(r["written"].values())
    rows = list(csv.reader((out / "tinh-trang-vdv.csv").open(encoding="utf-8-sig")))
    assert rows[0] == datawatch.RUNNER_HEADER
    col = rows[0].index("Huy chương")
    assert {row[0]: row[col] for row in rows[1:]} == {"3001": "Có", "6001": "Không"}
    assert rows[1][rows[0].index("Số điện thoại")] == "'0911000001"
    summary = {row[0]: row[1:] for row in csv.reader((out / "tong-hop.csv").open(encoding="utf-8-sig")) if row}
    assert summary["Chỉ số"] == ["Tất cả", "3 km", "6 km"] and summary["VĐV"] == ["2", "1", "1"]
    assert summary["Có email"] == ["1", "1", "0"] and summary["Đăng ký huy chương"] == ["1", "1", "0"]
    assert (out / "nhat-ky.csv").read_text("utf-8-sig").startswith("Thời gian,Tài khoản")


def test_name_like_ignores_extra_spaces():
    from app import runners
    assert runners.name_like("  Đỗ Quang   Long ") == "%Đỗ%Quang%Long%"
    assert runners.name_like("50%_a") == "%50\%\_a%"


def test_visits_counter(tmp_path):
    from app.visits import Visits
    v = Visits(tmp_path / "v.json", "khoa")
    ua = "Mozilla/5.0 (Android)"
    for _ in range(3):
        v.page("/", "1.1.1.1", ua)
    v.page("/runner", "2.2.2.2", ua)
    v.page("/staff", "3.3.3.3", ua)                 # trang quầy: có lượt xem, không tính người truy cập
    v.page("/", "4.4.4.4", "Googlebot/2.1")         # bot: bỏ qua
    v.page("/khac", "5.5.5.5", ua)                  # trang không theo dõi
    v.runner(7, 100, login=True)
    v.runner(7, 100)
    v.runner(7, 101)
    day = v.report(1)["days"][0]
    assert day["pages"] == {"home": 3, "runner": 1, "staff": 1}
    assert day["visitors"] == 2 and day["runners"] == 2 and day["logins"] == 1
    v.save()
    text = (tmp_path / "v.json").read_text(encoding="utf-8")
    assert "1.1.1.1" not in text and "Android" not in text   # không lưu IP / User-Agent
    again = Visits(tmp_path / "v.json", "khoa")             # khởi động lại: không đếm trùng trong ngày
    again.page("/", "1.1.1.1", ua)
    again.runner(7, 101)
    day = again.report(1)["days"][0]
    assert day["visitors"] == 2 and day["runners"] == 2 and day["pages"]["home"] == 4
    assert again.report(1)["runners_ever"] == {7: 2}


def test_staff_geo_fence(client):
    """Bật giới hạn vị trí: máy quầy phải gửi vị trí trong bán kính mới gọi được API quầy (428 nếu không)."""
    from app.db import AdminUser

    add_event("geo", TMP, kind="run")
    import_runners("geo", "Số BIB,Họ tên,SĐT,CCCD\n951,Lê G,0901000951,001203000951\n".encode())
    set_pickup("geo", True)
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="geochu", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
    api = "/api/admin"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "geochu", "password": "mat-khau-chu"})
            .json()["session"]}
    staff_url = "/api/events/geo/staff"
    login = client.post(f"{staff_url}/login", json={"username": "geochu", "password": "mat-khau-chu"}).json()
    assert login["geo"] == {"on": False, "radius_m": 3000}
    staff = {"X-Staff-Session": login["session"]}
    assert client.get(f"{staff_url}/stats", headers=staff).status_code == 200   # tắt: không cần vị trí

    assert client.get(f"{api}/events/geo/geo", headers=boss).json()["on"] is False
    assert client.put(f"{api}/events/geo/geo", headers=boss, json={"on": True, "radius_m": 3000}).status_code == 400
    assert client.put(f"{api}/events/geo/geo", headers=boss,
                      json={"on": True, "lat": 10.8777, "lng": 106.8016, "radius_m": 50}).status_code == 422
    fence = client.put(f"{api}/events/geo/geo", headers=boss,
                       json={"on": True, "lat": 10.8777, "lng": 106.8016, "radius_m": 3000}).json()
    assert fence == {"on": True, "lat": 10.8777, "lng": 106.8016, "radius_m": 3000}

    need = client.get(f"{staff_url}/stats", headers=staff)
    assert need.status_code == 428 and need.headers["X-Geo"] == "need"
    assert client.get(f"{staff_url}/stats", headers={**staff, "X-Staff-Geo": "abc"}).status_code == 428
    near = {**staff, "X-Staff-Geo": "10.8900,106.8016,20"}        # cách ~1,4 km
    assert client.get(f"{staff_url}/stats", headers=near).status_code == 200
    assert client.get(f"{staff_url}/search", params={"q": "951"}, headers=near).status_code == 200
    far = client.get(f"{staff_url}/stats", headers={**staff, "X-Staff-Geo": "10.7769,106.7009,20"})  # Q1, ~16 km
    assert far.status_code == 428 and far.headers["X-Geo"] == "far" and "km" in far.json()["detail"]
    # sai số GPS lớn được tính có lợi tối đa 500 m: cách 3,3 km, sai số 400 m thì qua
    edge = f"{10.8777 + 3300 / 111195:.6f},106.8016,400"
    assert client.get(f"{staff_url}/stats", headers={**staff, "X-Staff-Geo": edge}).status_code == 200
    assert client.post(f"{staff_url}/login", json={"username": "geochu", "password": "mat-khau-chu"}) \
        .json()["geo"]["on"] is True
    # dashboard không bị giới hạn vị trí
    assert client.post(f"{api}/events/geo/runners/951/pickup", headers=boss).status_code == 200
    client.put(f"{api}/events/geo/geo", headers=boss, json={"on": False, "lat": 10.8777, "lng": 106.8016})
    assert client.get(f"{staff_url}/stats", headers=staff).status_code == 200


def test_sessions_survive_restart(tmp_path, monkeypatch):
    """Phiên admin / quầy: tự gia hạn khi dùng, lưu ra file (chỉ mã đã băm) và nạp lại sau khi khởi động lại."""
    import time as _time

    from app.limits import SessionStore, load_sessions, save_sessions
    path = tmp_path / "sessions.json"
    admin_store = SessionStore(100, 10, sliding=True, hashed=True)
    key = admin_store.put({"admin_id": 7})
    gone = admin_store.put({"admin_id": 8})
    admin_store.pop(gone)
    save_sessions(path, {"admin": admin_store})
    assert key not in path.read_text(encoding="utf-8")   # file không chứa mã phiên dùng được
    again = SessionStore(100, 10, sliding=True, hashed=True)
    load_sessions(path, {"admin": again})
    assert again.get(key) == {"admin_id": 7} and again.get(gone) is None
    # tự gia hạn: dùng trước khi hết hạn thì còn tiếp
    now = [_time.monotonic()]
    monkeypatch.setattr("app.limits.time.monotonic", lambda: now[0])
    short = SessionStore(10, 10, sliding=True)
    k = short.put(1)
    now[0] += 8
    assert short.get(k) == 1
    now[0] += 8
    assert short.get(k) == 1        # đã gia hạn ở lần dùng trước
    now[0] += 11
    assert short.get(k) is None     # bỏ không quá ttl thì hết
    load_sessions(tmp_path / "khong-co.json", {"admin": again})   # chưa có file: bỏ qua
    (tmp_path / "hong.json").write_text("{", encoding="utf-8")
    load_sessions(tmp_path / "hong.json", {"admin": again})


def test_certificate_template(client):
    """E-certificate theo mẫu (chỉ ghi họ tên): tải mẫu PNG, chỉnh vị trí/font, xem trước, tạo hàng loạt chạy nền, sửa tên thì tạo lại,
    xoá VĐV có chứng nhận tự tạo, gỡ bản tự tạo; bản gán tay được giữ."""
    import io
    import time as _time

    from PIL import Image

    from app import certgen
    from app.db import AdminUser, Runner

    add_event("cert", TMP, kind="run")
    import_runners("cert", "Số BIB,Họ tên,SĐT,Cự ly\n3001,Nguyễn Văn An,0901003001,3km\n"
                           "6002,Trần Thị Bình,0901006002,6km\n6003,Lê Văn Cường,0901006003,6km\n".encode())
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="certboss", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
    api = "/api/admin"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "certboss", "password": "mat-khau-chu"})
            .json()["session"]}
    base = f"{api}/events/cert/certificates"

    state = client.get(f"{base}/template", headers=boss).json()
    assert state["config"] is None and state["stats"] == {"runners": 3, "auto": 0, "manual": 0, "missing": 3}
    assert client.post(f"{base}/template", headers=boss,
                       files={"file": ("mau.gif", b"GIF89a", "image/gif")}).status_code == 400
    buf = io.BytesIO()
    Image.new("RGBA", (1200, 850), (250, 245, 230, 255)).save(buf, "PNG")
    state = client.post(f"{base}/template", headers=boss, files={"file": ("mau.png", buf.getvalue(), "image/png")}).json()
    conf = state["config"]
    assert conf["kind"] == "image" and (conf["width"], conf["height"]) == (1200, 850) and len(conf["fields"]) == 1
    font = state["fonts"][0]["key"]
    groups = {f["key"]: f["group"] for f in state["fonts"]}
    assert groups["greatvibes"] == "script" and groups["playfair"] == "serif"     # font sang trọng đi kèm
    sample_png = client.get(f"{api}/certificates/fonts/greatvibes/sample", headers=boss)
    assert sample_png.status_code == 200 and sample_png.content[1:4] == b"PNG"
    assert client.get(f"{api}/certificates/fonts/khong-co/sample", headers=boss).status_code == 404
    script = {"fields": [{"x": 0.5, "y": 0.5, "size": 0.08, "font": "greatvibes", "color": "#B8902B",
                          "align": "center", "transform": "none", "max_width": 0.7}], "output": "pdf"}
    assert client.post(f"{base}/preview", headers=boss, json=script).status_code == 200

    layout = {"fields": [{"text": "{ho_ten}", "x": 0.5, "y": 0.45, "size": 0.08, "font": font, "color": "#112233",
                          "align": "center", "transform": "upper", "max_width": 0.7}],
              "output": "png", "dpi": 200}
    bad = {**layout, "fields": [{**layout["fields"][0], "color": "red"}]}
    assert client.put(f"{base}/template", headers=boss, json=bad).status_code == 422
    two = {**layout, "fields": layout["fields"] * 2}          # mỗi loại thông tin chỉ một dòng
    assert client.put(f"{base}/template", headers=boss, json=two).status_code == 400
    no_name = {**layout, "fields": [{**layout["fields"][0], "key": "bib"}]}   # luôn phải có họ tên
    assert client.put(f"{base}/template", headers=boss, json=no_name).status_code == 400
    four = {**layout, "fields": [{**layout["fields"][0], "key": k} for k in ("ho_ten", "bib", "cu_ly", "bib")]}
    assert client.put(f"{base}/template", headers=boss, json=four).status_code == 422
    three = {**layout, "fields": [layout["fields"][0], {**layout["fields"][0], "key": "bib", "prefix": "BIB {", "y": 0.6},
                                  {**layout["fields"][0], "key": "cu_ly", "suffix": " finisher", "y": 0.7}]}
    saved3 = client.put(f"{base}/template", headers=boss, json=three).json()["config"]["fields"]
    assert [f["text"] for f in saved3] == ["{ho_ten}", "BIB {bib}", "{cu_ly} finisher"]
    preview = client.post(f"{base}/preview", headers=boss, json={**layout, "bib": "3001"})
    assert preview.status_code == 200 and preview.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(preview.content)).convert("RGB")
    assert img.size == (1200, 850)
    # chữ màu #112233 nằm quanh giữa trang, nền giữ nguyên ở góc
    assert img.getpixel((5, 5)) == (250, 245, 230)
    assert any(img.getpixel((x, 382)) != (250, 245, 230) for x in range(300, 900, 3))
    assert client.post(f"{base}/preview", headers=boss, json={**layout, "bib": "9999"}).status_code == 404
    longest = client.post(f"{base}/preview", headers=boss, json={**layout, "longest": True})
    assert longest.headers["X-Sample-Bib"] == "3001"          # "Nguyễn Văn An" (13 ký tự, thêm trước "Trần Thị Bình")
    sample = client.post(f"{base}/preview", headers=boss, json={**layout, "download": True})
    assert sample.headers["content-type"] == "image/png" and "chung-nhan-mau.png" in sample.headers["content-disposition"]
    saved = client.put(f"{base}/template", headers=boss, json=layout).json()["config"]
    assert saved["output"] == "png" and saved["fields"][0]["text"] == "{ho_ten}"

    # bản gán tay của 6003 được giữ khi tạo "VĐV chưa có"
    manual = TMP / "certs-manual"
    manual.mkdir(exist_ok=True)
    (manual / "6003.pdf").write_bytes(b"%PDF-1.4 tay")
    assign_certificates("cert", manual)

    def wait():
        for _ in range(200):
            job = client.get(f"{base}/template", headers=boss).json()["job"]
            if job and not job["running"]:
                return job
            _time.sleep(0.05)
        raise AssertionError("tạo chứng nhận không xong")

    started = client.post(f"{base}/generate", headers=boss, json={"scope": "missing"})
    assert started.status_code == 200
    job = wait()
    assert (job["done"], job["failed"], job["total"]) == (2, 0, 2)
    assert client.get(f"{base}/template", headers=boss).json()["stats"] == {"runners": 3, "auto": 2, "manual": 1, "missing": 0}
    with database.SessionLocal() as db:
        runners = {r.bib: r for r in db.query(Runner).join(Event).filter(Event.slug == "cert")}
        token, old_file = runners["3001"].certificate_token, runners["3001"].certificate_file
    assert certgen.is_auto(old_file) and not certgen.is_auto(runners["6003"].certificate_file)
    got = client.get(f"/api/events/cert/certificates/{token}")
    assert got.status_code == 200 and got.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(got.content)).size == (3840, 2720)   # mẫu 1200×850 được xuất 4K
    assert client.post(f"{base}/generate", headers=boss, json={"scope": "missing"}).status_code == 400   # không còn ai

    # sửa họ tên: chứng nhận tự tạo được tạo lại (token mới, file cũ bị xoá)
    edited = client.patch(f"{api}/events/cert/runners/3001", headers=boss, json={"full_name": "Nguyễn Văn Anh"}).json()
    assert any("tạo lại chứng nhận" in w for w in edited["warnings"]) and edited["certificate_auto"] is True
    with database.SessionLocal() as db:
        new_file = db.query(Runner).join(Event).filter(Event.slug == "cert", Runner.bib == "3001").one().certificate_file
    assert new_file != old_file and not (TMP / "certs" / str(runners["3001"].event_id) / old_file).exists()

    # "auto" theo cự ly chỉ tạo lại bản tự tạo, giữ bản gán tay
    client.post(f"{base}/generate", headers=boss, json={"scope": "auto", "distance": "6km"})
    assert wait()["total"] == 1
    # tạo lẻ một VĐV, rồi xoá được VĐV chỉ có chứng nhận tự tạo
    assert client.post(f"{api}/events/cert/runners/6002/certificate/generate", headers=boss).status_code == 200
    # xem lại chứng nhận đã tạo: ảnh JPEG dựng từ chính file (lưu đệm), xoá theo bản chứng nhận
    view = client.get(f"{api}/events/cert/runners/6002/certificate/view?size=s", headers=boss)
    assert view.status_code == 200 and view.content[:2] == b"\xff\xd8"
    assert client.get(f"{api}/events/cert/runners/6002/certificate/view?size=l", headers=boss).status_code == 200
    assert client.get(f"{api}/events/cert/runners/6002/certificate/view?size=x", headers=boss).status_code == 422
    thumbs = TMP / "certs" / str(runners["3001"].event_id) / "_thumbs"
    assert len(list(thumbs.glob("*.jpg"))) == 2
    rows = client.get(f"{base}/runners?status=cert&q=6002", headers=boss).json()["items"]
    assert rows[0]["cert_at"]
    client.post(f"{api}/events/cert/runners/6002/certificate/generate", headers=boss)      # tạo lại: đệm cũ bị xoá
    assert not list(thumbs.glob("*.jpg"))
    assert client.delete(f"{api}/events/cert/runners/6003", headers=boss).status_code == 409   # bản gán tay
    assert client.delete(f"{api}/events/cert/runners/6002", headers=boss).status_code == 200
    removed = client.delete(f"{base}/auto", headers=boss).json()
    assert removed["removed"] == 1 and removed["stats"]["manual"] == 1
    assert client.delete(f"{base}/template", headers=boss).json()["config"] is None
    assert client.post(f"{base}/generate", headers=boss, json={"scope": "missing"}).status_code == 409

    # font tải lên: chỉ .ttf hợp lệ
    assert client.post(f"{api}/certificates/fonts", headers=boss,
                       files={"file": ("x.ttf", b"khong-phai-font", "font/ttf")}).status_code == 400


def test_certificate_pdf_template():
    """Mẫu PDF (cần pypdfium2): xuất PDF chèn chữ vector giữ trang gốc; xuất PNG dựng ảnh theo DPI."""
    pytest.importorskip("pypdfium2")
    import io

    import pypdfium2 as pdfium
    from PIL import Image

    from app import certgen

    buf = io.BytesIO()
    Image.new("RGB", (842, 595), (240, 236, 220)).save(buf, "PDF", resolution=72)   # A4 ngang, 842×595 pt
    conf = certgen.set_template(999, buf.getvalue(), "mau.pdf")
    assert conf["kind"] == "pdf" and round(conf["width"]) == 842 and round(conf["height"]) == 595
    data = certgen.template_bytes(999, conf)
    conf["fields"] = [dict(certgen.DEFAULT_FIELD, font=certgen.list_fonts()[0]["key"], y=0.5, size=0.07)]
    out = certgen.render({**conf, "output": "pdf"}, data, certgen.SAMPLE)
    pdf = pdfium.PdfDocument(out)
    text = pdf[0].get_textpage().get_text_range().replace(" ", " ")
    assert "Nguyễn Thị Thanh Hương" in text and len(pdf) == 1
    # thêm số BIB và cự ly: mỗi loại một dòng, có chữ đứng trước/sau
    font = certgen.list_fonts()[0]["key"]
    conf["fields"] = [certgen.field_from(**{**certgen.DEFAULT_FIELD, "font": font}),
                      certgen.field_from(**{**certgen.DEFAULT_FIELD, "key": "bib", "prefix": "BIB {x} ", "font": font, "y": 0.65, "size": 0.03}),
                      certgen.field_from(**{**certgen.DEFAULT_FIELD, "key": "cu_ly", "prefix": "Cự ly ", "suffix": " hoàn thành",
                                            "font": font, "y": 0.75, "size": 0.03})]
    text = pdfium.PdfDocument(certgen.render({**conf, "output": "pdf"}, data, certgen.SAMPLE))[0]         .get_textpage().get_text_range().replace(" ", " ")
    assert "BIB x 6001" in text and "Cự ly 6km hoàn thành" in text and "Nguyễn Thị Thanh Hương" in text
    png = Image.open(io.BytesIO(certgen.render({**conf, "output": "png"}, data, certgen.SAMPLE)))
    assert max(png.size) >= 3840 and abs(png.size[0] / png.size[1] - 842 / 595) < 0.01   # tối thiểu 4K
    assert certgen.preview({**conf, "output": "pdf"}, data, certgen.SAMPLE)[:4] == b"\x89PNG"
    # hiệu ứng chữ: "Nổi" = bóng + viền ngoài + viền trong + chữ (4 lớp vector), "Viền" = 2 lớp
    assert [len(certgen.effect_layers({"effect": e})) for e in ("none", "outline", "shadow", "sticker")] == [1, 2, 2, 4]
    conf["fields"][0].update(effect="sticker", effect_color="#1800AD", effect_color2="#FFFFFF")
    page = pdfium.PdfDocument(certgen.render({**conf, "output": "pdf"}, data, certgen.SAMPLE))[0]
    assert sum(1 for o in page.get_objects() if o.type == 1) == 4 + 2
    # giãn chữ: mỗi ký tự một đối tượng chữ, dòng rộng hơn (dấu tách rời đi cùng chữ cái)
    assert certgen._clusters("Vỹ A") == ["V", "ỹ", " ", "A"]
    path = certgen.font_path(conf["fields"][0]["font"])
    runs = certgen.glyph_runs({"spacing": 0.1}, "ABC", path, 100)
    assert [p for p, _ in runs] == ["A", "B", "C"] and runs[2][1] > runs[1][1] > 0
    conf["fields"][0].update(effect="none", spacing=0.05)
    page = pdfium.PdfDocument(certgen.render({**conf, "output": "pdf"}, data, certgen.SAMPLE))[0]
    assert sum(1 for o in page.get_objects() if o.type == 1) == len(certgen._clusters("Nguyễn Thị Thanh Hương")) + 2
    assert certgen.render({**conf, "output": "png"}, data, certgen.SAMPLE)[:4] == b"\x89PNG"
    certgen.delete_template(999)


def test_certificate_email(client, monkeypatch):
    """Gửi e-certificate qua email: mẫu theo sự kiện, gửi thử, gửi từng VĐV, gửi hàng loạt chạy nền,
    trạng thái đã gửi / đã gửi bản cũ, danh sách VĐV có lọc."""
    import io
    import time as _time

    from PIL import Image

    from sqlalchemy import select

    from app import certmail, mailer
    from app.config import settings
    from app.db import AdminUser

    add_event("cmail", TMP, kind="run")
    import_runners("cmail", ("Số BIB,Họ tên,SĐT,Cự ly,Email\n4001,Phạm Minh Châu,0901004001,3km,chau@example.com\n"
                             "4002,Đỗ Hà,0901004002,6km,ha@example.com\n4003,Ngô Khang,0901004003,6km,\n").encode())
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="mailboss", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
    api = "/api/admin"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "mailboss", "password": "mat-khau-chu"})
            .json()["session"]}
    base = f"{api}/events/cmail/certificates"
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def quit(self): pass
        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(settings, "public_url", "https://run.example.com")

    state = client.get(f"{base}/mail", headers=boss).json()
    assert state["smtp"]["ready"] is False and state["smtp"]["can_edit"] is True
    assert state["template"]["custom"] is False and "{ho_ten}" in state["template"]["subject"]
    assert state["counts"]["with_cert"] == 0
    # mẫu: trường lạ bị từ chối, xem trước điền dữ liệu mẫu
    bad = {"subject": "Chào {ten_la}", "body": "x", "attach": True}
    assert client.put(f"{base}/mail", headers=boss, json=bad).status_code == 400
    prev = client.post(f"{base}/mail/preview", headers=boss, json={"subject": "CN {ho_ten}", "body": "BIB {bib} {link}",
                                                                     "attach": True}).json()
    assert prev["subject"] == "CN Nguyễn Thị Thanh Hương" and "https://run.example.com/runner?e=cmail" in prev["text"]
    tpl = {"subject": "[{su_kien}] Chứng nhận {ho_ten}", "body": "Chào {ho_ten}, BIB {bib}.\nTải lại: {link}", "attach": True}
    assert client.put(f"{base}/mail", headers=boss, json=tpl).json()["template"]["custom"] is True

    # chưa cấu hình SMTP: không gửi hàng loạt được
    assert client.post(f"{base}/mail/send", headers=boss, json={}).status_code == 400
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "btc@example.com")

    # tạo chứng nhận cho cả 3 VĐV
    buf = io.BytesIO()
    Image.new("RGB", (1200, 850), (250, 245, 230)).save(buf, "PNG")
    client.post(f"{base}/template", headers=boss, files={"file": ("mau.png", buf.getvalue(), "image/png")})
    client.post(f"{base}/generate", headers=boss, json={"scope": "missing"})
    for _ in range(200):
        if not certgen_running():
            break
        _time.sleep(0.05)
    counts = client.get(f"{base}/mail", headers=boss).json()["counts"]
    assert counts == {"with_cert": 3, "with_email": 2, "sent": 0, "old": 0, "unsent": 2, "no_email": 1, "locked": 0}

    # gửi thử: dữ liệu mẫu + chứng nhận dựng từ mẫu
    assert client.post(f"{base}/mail/test", headers=boss, json={**tpl, "to": "sai"}).status_code == 400
    assert client.post(f"{base}/mail/test", headers=boss, json={**tpl, "to": "test@example.com"}).status_code == 200
    assert sent[-1]["Subject"].startswith("[Thử]") and sent[-1]["To"] == "test@example.com"
    assert [p.get_filename() for p in sent[-1].iter_attachments()] == ["Chung-nhan-MAU.pdf"]

    # gửi từng VĐV: thiếu email thì báo lỗi; có email thì đính kèm file 4K
    r = client.post(f"{api}/events/cmail/runners/4003/certificate/send", headers=boss)
    assert r.status_code == 400 and "email" in r.json()["detail"]
    r = client.post(f"{api}/events/cmail/runners/4001/certificate/send", headers=boss)
    assert r.json() == {"ok": True, "to": "chau@example.com"}
    msg = sent[-1]
    assert msg["Subject"] == "[cmail] Chứng nhận Phạm Minh Châu" and msg["To"] == "chau@example.com"
    assert "BIB 4001" in msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    assert 'href="https://run.example.com/runner?e=cmail"' in html and "<script" not in html
    # mặc định không nhận phản hồi: Trả lời → no-reply trên tên miền gửi, header email tự động, dòng nhắc cuối thư
    assert "no-reply@example.com" in msg["Reply-To"] and msg["Auto-Submitted"] == "auto-generated"
    assert certmail.NO_REPLY_NOTE in msg.get_body(("plain",)).get_content()
    att = {p.get_filename(): p.get_content() for p in msg.iter_attachments()}
    assert list(att) == ["Chung-nhan-4001.pdf"] and att["Chung-nhan-4001.pdf"].startswith(b"%PDF")

    rows = client.get(f"{base}/runners", headers=boss, params={"status": "sent"}).json()
    assert [r["bib"] for r in rows["items"]] == ["4001"] and rows["items"][0]["mail"] == "sent"
    rows = client.get(f"{base}/runners", headers=boss, params={"status": "no_email"}).json()
    assert [r["bib"] for r in rows["items"]] == ["4003"]
    rows = client.get(f"{base}/runners", headers=boss, params={"q": "Đỗ Hà"}).json()
    assert [r["bib"] for r in rows["items"]] == ["4002"] and rows["items"][0]["cert"] == "auto"

    # tự đặt địa chỉ no-reply; tắt thì không có Reply-To no-reply và không có dòng nhắc
    assert client.put(f"{base}/mail", headers=boss, json={**tpl, "no_reply_to": "khong-hop-le"}).status_code == 400
    client.put(f"{base}/mail", headers=boss, json={**tpl, "no_reply_to": "khongtraloi@example.com"})
    client.post(f"{api}/events/cmail/runners/4001/certificate/send", headers=boss)
    assert "khongtraloi@example.com" in sent[-1]["Reply-To"]
    client.put(f"{base}/mail", headers=boss, json={**tpl, "no_reply": False})
    client.post(f"{api}/events/cmail/runners/4001/certificate/send", headers=boss)
    assert sent[-1]["Reply-To"] is None and certmail.NO_REPLY_NOTE not in sent[-1].get_body(("plain",)).get_content()

    # gửi hàng loạt "chưa gửi": chỉ còn 4002
    n_before = len(sent)
    assert client.post(f"{base}/mail/send", headers=boss, json={"scope": "unsent"}).status_code == 200
    for _ in range(200):
        if not certmail.job_status().get("running"):
            break
        _time.sleep(0.05)
    job = certmail.job_status()
    assert (job["total"], job["sent"], job["failed"]) == (1, 1, 0), job
    assert [m["To"] for m in sent[n_before:]] == ["ha@example.com"]
    assert client.post(f"{base}/mail/send", headers=boss, json={"scope": "unsent"}).status_code == 400   # không còn ai

    # sửa tên -> chứng nhận được tạo lại -> trạng thái "đã gửi bản cũ", lần gửi "chưa gửi" sau sẽ gửi lại người đó
    client.patch(f"{api}/events/cmail/runners/4002", headers=boss, json={"full_name": "Đỗ Thu Hà"})
    counts = client.get(f"{base}/mail", headers=boss).json()["counts"]
    assert (counts["sent"], counts["old"], counts["unsent"]) == (1, 1, 0)
    assert certmail.pick(certmail_event_id("cmail"), "unsent") == [runner_id("cmail", "4002")]

    # quyền: không có quyền certs thì không xem được
    from app.db import AdminRole, AdminUserRole
    with database.SessionLocal.begin() as db:
        account = AdminUser(username="mailnobody", full_name="X", password_hash=hash_code("mat-khau-x1"))
        db.add(account)
        db.flush()
        db.add(AdminUserRole(admin_id=account.id, role_id=db.scalar(select(AdminRole.id).where(AdminRole.name == "Nhân viên quầy"))))
    nobody = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "mailnobody", "password": "mat-khau-x1"})
              .json()["session"]}
    assert client.get(f"{base}/mail", headers=nobody).status_code == 403


def certgen_running() -> bool:
    from app import certgen
    return bool(certgen.job_status().get("running"))


def certmail_event_id(slug: str) -> int:
    from sqlalchemy import select
    with database.SessionLocal() as db:
        return db.scalar(select(Event.id).where(Event.slug == slug))


def runner_id(slug: str, bib: str) -> int:
    from sqlalchemy import select

    from app.db import Runner
    with database.SessionLocal() as db:
        return db.scalar(select(Runner.id).join(Event, Event.id == Runner.event_id)
                         .where(Event.slug == slug, Runner.bib == bib))


def test_certificate_editor_endpoints(client):
    """Trang chỉnh vẽ chữ trên trình duyệt: lấy file font + số đo, ảnh nền mẫu (chưa có chữ), dữ liệu xem thử."""
    import io

    from PIL import Image

    from app.db import AdminUser

    add_event("certed", TMP, kind="run")
    import_runners("certed", "Số BIB,Họ tên,SĐT,Cự ly\n7001,Hồ Thị Ngọc Bích,0901007001,10km\n".encode())
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="edboss", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
    api = "/api/admin"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "edboss", "password": "mat-khau-chu"})
            .json()["session"]}
    base = f"{api}/events/certed/certificates"
    font = client.get(f"{api}/certificates/fonts/greatvibes/file", headers=boss)
    assert font.status_code == 200 and len(font.content) > 10000
    assert int(font.headers["X-Font-Ascent"]) > 0 and int(font.headers["X-Font-Descent"]) >= 0
    assert client.get(f"{api}/certificates/fonts/khong-co/file", headers=boss).status_code == 404
    assert client.get(f"{base}/background", headers=boss).status_code == 404       # chưa có mẫu
    buf = io.BytesIO()
    Image.new("RGB", (1200, 850), (250, 245, 230)).save(buf, "PNG")
    client.post(f"{base}/template", headers=boss, files={"file": ("mau.png", buf.getvalue(), "image/png")})
    bg = Image.open(io.BytesIO(client.get(f"{base}/background", headers=boss).content)).convert("RGB")
    assert bg.size == (1200, 850) and bg.getpixel((600, 425)) == (250, 245, 230)    # nền trơn, không có chữ
    sample = client.get(f"{base}/sample", headers=boss, params={"bib": "7001"}).json()
    assert sample == {"values": {"ho_ten": "Hồ Thị Ngọc Bích", "bib": "7001", "cu_ly": "10km"}, "bib": "7001"}
    assert client.get(f"{base}/sample", headers=boss).json()["bib"] == "mau"
    assert client.get(f"{base}/sample", headers=boss, params={"longest": "true"}).json()["bib"] == "7001"


def test_certificate_proofs(client, monkeypatch):
    """Minh chứng hoàn thành: bật theo sự kiện thì VĐV phải gửi 1–3 ảnh, admin duyệt (tạo chứng nhận + email kèm file)
    hoặc từ chối (ghi lý do, email báo, VĐV gửi lại); chưa duyệt thì không tải / không gửi được chứng nhận."""
    import io
    import time as _time

    from PIL import Image

    from sqlalchemy import select

    from app import mailer
    from app.config import settings
    from app.db import AdminUser

    add_event("proof", TMP, kind="run")
    import_runners("proof", ("Số BIB,Họ tên,SĐT,Cự ly,Email,CCCD\n"
                             "8001,Lâm Gia Huy,0901008001,10km,huy@example.com,001203008001\n"
                             "8002,Tạ Mỹ Linh,0901008002,5km,linh@example.com,001203008002\n").encode())
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="proofboss", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
    api = "/api/admin"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "proofboss", "password": "mat-khau-chu"})
            .json()["session"]}
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def quit(self): pass
        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "btc@example.com")
    monkeypatch.setattr(settings, "public_url", "https://run.example.com")
    buf = io.BytesIO()
    Image.new("RGB", (1200, 850), (250, 245, 230)).save(buf, "PNG")
    client.post(f"{api}/events/proof/certificates/template", headers=boss, files={"file": ("mau.png", buf.getvalue(), "image/png")})

    def login(cccd):
        return {"X-Runner-Session": client.post("/api/events/proof/runner/login", json={"id_number": cccd}).json()["session"]}
    huy, linh = login("001203008001"), login("001203008002")
    jpg = vision.to_jpeg(bib_image("8001"))

    # chưa bật: không yêu cầu minh chứng, không gửi được
    me = client.get("/api/events/proof/runner/me", headers=huy).json()
    assert me["proof"]["required"] is False and me["proof"]["status"] == "none"
    assert client.post("/api/events/proof/runner/proof", headers=huy, files=[("files", ("a.jpg", jpg))]).status_code == 409
    assert client.put(f"{api}/events/proof/proofs/settings", headers=boss, json={"required": True}).json()["required"] is True

    # chứng nhận gán sẵn cho 8002 (tạo theo mẫu) nhưng bị khoá cho tới khi được duyệt
    client.post(f"{api}/events/proof/runners/8002/certificate/generate", headers=boss)
    me = client.get("/api/events/proof/runner/me", headers=linh).json()
    assert me["certificate"] is None and me["proof"]["required"] is True
    with database.SessionLocal() as db:
        from app.db import Runner
        token = db.scalar(select(Runner.certificate_token).where(Runner.bib == "8002"))
    assert client.get(f"/api/events/proof/certificates/{token}").status_code == 403
    assert client.post(f"{api}/events/proof/runners/8002/certificate/send", headers=boss).status_code == 400
    assert client.get(f"{api}/events/proof/certificates/mail", headers=boss).json()["counts"]["locked"] == 1

    # VĐV gửi minh chứng: tối đa 3 ảnh, gửi lại thay bộ cũ
    four = [("files", (f"{i}.jpg", jpg)) for i in range(4)]
    assert client.post("/api/events/proof/runner/proof", headers=huy, files=four).status_code == 400
    me = client.post("/api/events/proof/runner/proof", headers=huy,
                     files=[("files", ("a.jpg", jpg)), ("files", ("b.jpg", jpg))]).json()
    assert me["proof"]["status"] == "pending" and me["proof"]["count"] == 2
    assert client.get("/api/events/proof/runner/proof/1", headers=huy).headers["content-type"] == "image/jpeg"
    assert client.get("/api/events/proof/runner/proof/1", headers=linh).status_code == 404   # ảnh của người khác
    client.post("/api/events/proof/runner/proof", headers=linh, files=[("files", ("c.jpg", jpg))])

    listed = client.get(f"{api}/events/proof/proofs", headers=boss).json()
    assert listed["counts"] == {"pending": 2, "approved": 0, "rejected": 0, "medal": 0, "none": 0, "total": 2}
    assert [i["bib"] for i in listed["items"]] == ["8001", "8002"] and listed["reasons"]
    assert client.get(f"{api}/events/proof/proofs/8001/0", headers=boss).headers["content-type"] == "image/jpeg"

    def wait_mail(count):
        for _ in range(100):
            if len(sent) >= count:
                return
            _time.sleep(0.05)

    # từ chối phải có lý do; VĐV thấy lý do, được email báo và gửi lại được
    assert client.post(f"{api}/events/proof/proofs/8001", headers=boss, json={"action": "reject"}).status_code == 400
    r = client.post(f"{api}/events/proof/proofs/8001", headers=boss,
                    json={"action": "reject", "reason": "Ảnh mờ, không nhìn rõ"}).json()
    assert r["counts"]["rejected"] == 1 and "đang gửi email" in r["notes"]
    wait_mail(1)
    assert sent[-1]["To"] == "huy@example.com" and "Ảnh mờ" in sent[-1].get_body(("plain",)).get_content()
    me = client.get("/api/events/proof/runner/me", headers=huy).json()
    assert me["proof"]["status"] == "rejected" and me["proof"]["reason"] == "Ảnh mờ, không nhìn rõ"
    me = client.post("/api/events/proof/runner/proof", headers=huy, files=[("files", ("d.jpg", jpg))]).json()
    assert me["proof"]["status"] == "pending" and me["proof"]["reason"] == ""

    # duyệt: tạo chứng nhận theo mẫu (8001 chưa có) và email kèm file; VĐV tải được
    r = client.post(f"{api}/events/proof/proofs/8001", headers=boss, json={"action": "approve"}).json()
    assert "đã tạo chứng nhận" in r["notes"] and "đang gửi email" in r["notes"]
    wait_mail(2)
    assert sent[-1]["To"] == "huy@example.com"
    assert [p.get_filename() for p in sent[-1].iter_attachments()] == ["Chung-nhan-8001.pdf"]
    me = client.get("/api/events/proof/runner/me", headers=huy).json()
    assert me["proof"]["status"] == "approved" and me["certificate"]
    got = client.get(me["certificate"])
    assert got.status_code == 200 and "attachment" in got.headers["content-disposition"]   # Tải: file về máy
    view = client.get(me["certificate"] + "/view")                                     # Xem: ảnh hiện trên trang
    assert view.status_code == 200 and view.headers["content-type"] == "image/jpeg" and view.content[:2] == b"\xff\xd8"
    assert client.get("/api/events/proof/certificates/khong-co/view").status_code == 404
    assert client.post("/api/events/proof/runner/proof", headers=huy, files=[("files", ("e.jpg", jpg))]).status_code == 409

    # duyệt nhiều: bỏ qua người không chờ duyệt; không gửi email khi notify = False
    r = client.post(f"{api}/events/proof/proofs-approve", headers=boss, json={"bibs": ["8001", "8002"], "notify": False}).json()
    assert r["approved"] == ["8002"] and r["skipped"] == ["8001"] and r["counts"]["approved"] == 2
    assert client.get("/api/events/proof/runner/me", headers=linh).json()["certificate"]

    # tắt yêu cầu: mọi người tải được như trước; VĐV đã gửi minh chứng thì không xoá nhầm được
    client.put(f"{api}/events/proof/proofs/settings", headers=boss, json={"required": False})
    assert client.delete(f"{api}/events/proof/runners/8002", headers=boss).status_code == 409
    rows = client.get(f"{api}/events/proof/certificates/runners", headers=boss).json()["items"]
    assert {r["bib"]: r["proof"] for r in rows} == {"8001": "", "8002": ""}


def test_medal_unlocks_certificate(client):
    """Giải bắt buộc minh chứng: VĐV đã nhận huy chương ở vạch đích được mở chứng nhận ngay (tự tạo theo mẫu nếu
    chưa có), không cần / không gửi được minh chứng; VĐV chưa nhận huy chương vẫn phải gửi ảnh để được duyệt."""
    import io
    import time as _time

    from PIL import Image
    from sqlalchemy import select

    from app.db import AdminUser, Runner

    add_event("hcmo", TMP, kind="run")
    import_runners("hcmo", ("Số BIB,Họ tên,SĐT,Cự ly,CCCD\n"
                            "8101,Phan Minh Khoa,0901008101,10km,001203008101\n"
                            "8102,Đào Thu Hà,0901008102,5km,001203008102\n").encode())
    set_pickup("hcmo", True)
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="hcmoboss", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
        for p in db.scalars(select(RunnerProfile).where(RunnerProfile.event_id == db.scalar(
                select(Event.id).where(Event.slug == "hcmo")))):
            p.category = "Sinh viên · Có huy chương"
    api, staff_url = "/api/admin", "/api/events/hcmo/staff"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "hcmoboss", "password": "mat-khau-chu"})
            .json()["session"]}
    staff = {"X-Staff-Session": client.post(f"{staff_url}/login", json={"username": "hcmoboss", "password": "mat-khau-chu"})
             .json()["session"]}
    buf = io.BytesIO()
    Image.new("RGB", (1200, 850), (250, 245, 230)).save(buf, "PNG")
    client.post(f"{api}/events/hcmo/certificates/template", headers=boss, files={"file": ("mau.png", buf.getvalue(), "image/png")})
    client.put(f"{api}/events/hcmo/proofs/settings", headers=boss, json={"required": True})

    def login(cccd):
        return {"X-Runner-Session": client.post("/api/events/hcmo/runner/login", json={"id_number": cccd}).json()["session"]}
    khoa, ha = login("001203008101"), login("001203008102")
    me = client.get("/api/events/hcmo/runner/me", headers=khoa).json()
    assert me["certificate"] is None and me["proof"]["medal"] is False

    # phát huy chương ở vạch đích: chứng nhận tự tạo trong luồng nền rồi mở ngay cho VĐV
    token = client.get(f"{staff_url}/runner", params={"bib": "8101"}, headers=staff).json()["token"]
    assert client.post(f"{staff_url}/medal", json={"token": token}, headers=staff).json()["medal_given_at"]
    for _ in range(200):
        me = client.get("/api/events/hcmo/runner/me", headers=khoa).json()
        if me["certificate"]:
            break
        _time.sleep(0.05)
    assert me["proof"]["medal"] is True and me["proof"]["status"] == "none" and me["certificate"]
    assert client.get(me["certificate"]).status_code == 200
    jpg = vision.to_jpeg(bib_image("8101"))
    no_need = client.post("/api/events/hcmo/runner/proof", headers=khoa, files=[("files", ("a.jpg", jpg))])
    assert no_need.status_code == 409 and "huy chương" in no_need.json()["detail"]

    # dashboard: đếm riêng, không khoá khi gửi email; người chưa nhận huy chương vẫn bị khoá
    counts = client.get(f"{api}/events/hcmo/proofs", headers=boss).json()["counts"]
    assert (counts["medal"], counts["none"]) == (1, 1)
    rows = client.get(f"{api}/events/hcmo/certificates/runners", headers=boss).json()["items"]
    assert {r["bib"]: r["proof"] for r in rows} == {"8101": "medal", "8102": "none"}
    me_ha = client.get("/api/events/hcmo/runner/me", headers=ha).json()
    assert me_ha["certificate"] is None and me_ha["proof"]["medal"] is False
    assert client.post("/api/events/hcmo/runner/proof", headers=ha,
                       files=[("files", ("b.jpg", jpg))]).json()["proof"]["status"] == "pending"

    # trang Huy chương trên dashboard: thống kê theo cự ly, lọc đã nhận / chưa nhận, tìm tên không dấu, xuất CSV
    medals = client.get(f"{api}/events/hcmo/medals", headers=boss, params={"status": "given"}).json()
    assert (medals["eligible"], medals["given"], medals["pending"]) == (2, 1, 1)
    assert [(d["distance"], d["eligible"], d["given"]) for d in medals["by_distance"]] == [("10km", 1, 1), ("5km", 1, 0)]
    assert [(r["bib"], r["given_by"], r["certificate"]) for r in medals["results"]] == [("8101", "hcmoboss", True)]
    pending = client.get(f"{api}/events/hcmo/medals", headers=boss, params={"status": "pending", "q": "dao thu ha"}).json()
    assert [r["bib"] for r in pending["results"]] == ["8102"] and pending["results"][0]["given_at"] is None
    assert client.get(f"{api}/events/hcmo/medals", headers=boss, params={"status": "all", "distance": "5km"}).json()["total"] == 1
    csv_text = client.get(f"{api}/events/hcmo/medals.csv", headers=boss, params={"status": "all"}).content.decode("utf-8-sig")
    assert csv_text.splitlines()[0].startswith("Số BIB") and "8101" in csv_text and "Đã nhận" in csv_text

    # huỷ phát huy chương: chứng nhận lại bị khoá cho tới khi có minh chứng được duyệt
    client.post(f"{staff_url}/medal/undo", json={"token": token}, headers=staff)
    me = client.get("/api/events/hcmo/runner/me", headers=khoa).json()
    assert me["certificate"] is None and me["proof"]["medal"] is False
    with database.SessionLocal() as db:
        cert_token = db.scalar(select(Runner.certificate_token).where(Runner.bib == "8101"))
    assert client.get(f"/api/events/hcmo/certificates/{cert_token}").status_code == 403

    # giải đã xong: tắt "Nhận racekit" thì Không gian Runner không còn mã QR / uỷ quyền, chứng nhận vẫn như cũ
    assert client.put(f"{api}/events/hcmo/features", headers=boss, json={"racekit": False}).json()["values"]["racekit"] is False
    me_ha = client.get("/api/events/hcmo/runner/me", headers=ha).json()
    assert me_ha["pickup_enabled"] is False and me_ha["features"]["racekit"] is False
    assert client.get("/api/events/hcmo/runner/qr", headers=ha).status_code == 403
    assert client.get("/api/events/hcmo/runner/qr.png", headers=ha).status_code == 403
    proxy = {"name": "Đào Văn Bảo", "phone": "0901234567", "id_last4": "1234"}
    assert client.put("/api/events/hcmo/runner/proxy", headers=ha, json=proxy).status_code == 403
    assert client.get("/api/site").json() is not None

    # tắt "Gửi ảnh nhận chứng nhận": máy chủ chặn VĐV gửi ảnh, chứng nhận vẫn tải được
    assert client.put(f"{api}/events/hcmo/features", headers=boss, json={"upload": False}).json()["values"]["upload"] is False
    assert client.get("/api/events/hcmo/runner/me", headers=ha).json()["features"]["upload"] is False
    blocked = client.post("/api/events/hcmo/runner/photo", headers=ha, files={"file": ("a.jpg", b"x", "image/jpeg")})
    assert blocked.status_code == 403 and "Gửi ảnh" in blocked.json()["detail"]


def test_emergency_contact(client):
    """Người liên hệ khẩn cấp: nhập từ file, VĐV tự sửa; chỉ người có quyền "emergency" bấm xem mới thấy, có nhật ký."""
    from sqlalchemy import select

    from app.db import AdminLog, AdminRole, AdminUser, AdminUserRole

    add_event("emg", TMP, kind="run")
    stats = import_runners("emg", ("Số BIB,Họ tên,SĐT,Ngày sinh,Người liên hệ khẩn cấp,SĐT người liên hệ,Mối quan hệ\n"
                                   "961,Lê E,0901000961,01/02/2003,Lê Văn Bố,+84 912 345 678,Bố\n"
                                   "962,Trần F,0901000962,02/02/2003,,,\n"
                                   "963,Vũ G,0901000963,03/02/2003,Vũ Mẹ,12345,Mẹ\n").encode())
    assert any("963" in w for w in stats["warnings"])     # SĐT sai dạng: cảnh báo, vẫn lưu
    set_pickup("emg", True)
    with database.SessionLocal.begin() as db:
        roles = {r.name: r.id for r in db.scalars(select(AdminRole))}
        db.add(AdminUser(username="emgchu", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))   # Quản trị viên
        quay = AdminUser(username="emgquay", full_name="Quầy", password_hash=hash_code("mat-khau-quay"))
        db.add(quay)
        db.flush()
        db.add(AdminUserRole(admin_id=quay.id, role_id=roles["Nhân viên quầy"]))

    staff_url, api = "/api/events/emg/staff", "/api/admin"

    def staff_session(user, password):
        return {"X-Staff-Session": client.post(f"{staff_url}/login", json={"username": user, "password": password})
                .json()["session"]}

    boss, quay = staff_session("emgchu", "mat-khau-chu"), staff_session("emgquay", "mat-khau-quay")
    assert client.get(f"{staff_url}/stats", headers=boss).json()["can_emergency"] is True
    assert client.get(f"{staff_url}/stats", headers=quay).json()["can_emergency"] is False

    # chi tiết VĐV ở quầy chỉ báo có / không, không kèm nội dung
    found = client.get(f"{staff_url}/runner", params={"bib": "961"}, headers=boss).json()
    assert found["has_emergency"] is True and "Lê Văn Bố" not in str(found) and "0912345678" not in str(found)
    assert client.get(f"{staff_url}/runner", params={"bib": "962"}, headers=boss).json()["has_emergency"] is False

    # bấm xem: cần quyền, có nhật ký
    assert client.get(f"{staff_url}/emergency", params={"bib": "961"}, headers=quay).status_code == 403
    seen = client.get(f"{staff_url}/emergency", params={"t": found["token"]}, headers=boss)
    assert seen.headers["cache-control"] == "no-store"
    assert seen.json()["contact"] | {"updated_at": None} == {"name": "Lê Văn Bố", "phone": "0912345678",
                                                            "relation": "Bố", "updated_at": None, "source": "import"}
    assert client.get(f"{staff_url}/emergency", params={"bib": "963"}, headers=boss).json()["contact"]["phone"] == "12345"

    # dashboard: danh sách / chi tiết VĐV không lộ, chỉ endpoint xem riêng
    admin_h = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "emgchu", "password": "mat-khau-chu"})
               .json()["session"]}
    quay_h = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "emgquay", "password": "mat-khau-quay"})
              .json()["session"]}
    assert "Lê Văn Bố" not in client.get(f"{api}/events/emg/runners", headers=admin_h).text
    assert client.get(f"{api}/events/emg/runners/961/emergency", headers=quay_h).status_code == 403
    assert client.get(f"{api}/events/emg/runners/961/emergency", headers=admin_h).json()["contact"]["name"] == "Lê Văn Bố"
    assert client.get(f"{api}/events/emg/runners/962/emergency", headers=admin_h).json()["contact"] is None
    with database.SessionLocal() as db:
        logs = [(l.username, l.detail) for l in db.scalars(select(AdminLog).where(AdminLog.action == "Xem liên hệ khẩn cấp"))]
    assert ("emgchu", "emg BIB 961: Lê E (trang quầy)") in logs and ("emgchu", "emg BIB 961: Lê E (dashboard)") in logs
    assert not any(u == "emgquay" for u, _ in logs)

    # VĐV tự xem và sửa; nhập lại file không ghi đè bản VĐV tự sửa, ô trống không xoá
    runner_url = "/api/events/emg/runner"
    auth = {"X-Runner-Session": client.post(f"{runner_url}/login", json={"phone": "0901000962", "birth_date": "2/2/2003"})
            .json()["session"]}
    assert client.get(f"{runner_url}/me", headers=auth).json()["emergency"] is None
    assert client.put(f"{runner_url}/emergency", headers=auth, json={"name": "A", "phone": "0912"}).status_code == 400
    me = client.put(f"{runner_url}/emergency", headers=auth,
                    json={"name": " Trần  Mẹ ", "phone": "0987 654 321", "relation": "Mẹ"}).json()
    assert me["emergency"] | {"updated_at": None} == {"name": "Trần Mẹ", "phone": "0987654321", "relation": "Mẹ",
                                                      "updated_at": None, "source": "runner"}
    import_runners("emg", ("Số BIB,Họ tên,SĐT,Người liên hệ khẩn cấp,SĐT người liên hệ\n"
                           "961,Lê E,0901000961,,\n962,Trần F,0901000962,Người Khác,0911000000\n").encode())
    get = lambda bib: client.get(f"{api}/events/emg/runners/{bib}/emergency", headers=admin_h).json()["contact"]  # noqa: E731
    assert get("961")["name"] == "Lê Văn Bố" and get("962")["name"] == "Trần Mẹ"


def test_certificate_survey(client):
    """Khảo sát trước khi nhận chứng nhận: bật theo sự kiện thì VĐV chưa gửi khảo sát không xem / tải / nhận email chứng
    nhận; gửi một lần (kiểm tra đủ câu bắt buộc), xong là mở ngay; dashboard xem thống kê, sửa bộ câu hỏi, xuất CSV."""
    import io

    from PIL import Image

    from app.db import AdminUser

    add_event("survey", TMP, kind="run")
    import_runners("survey", ("Số BIB,Họ tên,SĐT,Cự ly,Email,CCCD\n"
                              "9001,Đoàn Minh Khoa,0901009001,6km,khoa@example.com,001203009001\n"
                              "9002,Vũ Thu Hà,0901009002,3km,ha@example.com,001203009002\n").encode())
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="svboss", full_name="Chủ", password_hash=hash_code("mat-khau-chu")))
    api, ev = "/api/admin", "/api/admin/events/survey"
    boss = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "svboss", "password": "mat-khau-chu"})
            .json()["session"]}
    buf = io.BytesIO()
    Image.new("RGB", (1200, 850), (250, 245, 230)).save(buf, "PNG")
    client.post(f"{ev}/certificates/template", headers=boss, files={"file": ("mau.png", buf.getvalue(), "image/png")})
    for bib in ("9001", "9002"):
        client.post(f"{ev}/runners/{bib}/certificate/generate", headers=boss)

    def login(cccd):
        return {"X-Runner-Session": client.post("/api/events/survey/runner/login", json={"id_number": cccd}).json()["session"]}
    khoa, ha = login("001203009001"), login("001203009002")
    me = client.get("/api/events/survey/runner/me", headers=khoa).json()
    assert me["survey"] == {"required": False, "done": False, "submitted_at": None} and me["certificate"]
    assert client.get("/api/events/survey/runner/survey", headers=khoa).status_code == 404
    assert client.post("/api/events/survey/runner/survey", headers=khoa, json={"answers": {}}).status_code == 409

    # chưa soạn: bộ câu hỏi mặc định (HCMIU Run 2026); bật lên thì chứng nhận bị khoá tới khi gửi khảo sát
    state = client.get(f"{ev}/survey", headers=boss).json()
    assert state["saved"] is False and state["required"] is False
    assert [q["type"] for q in state["config"]["questions"]] == ["grid", "single", "multi", "single", "text"]
    assert client.put(f"{ev}/survey/settings", headers=boss, json={"required": True}).json()["required"] is True
    me = client.get("/api/events/survey/runner/me", headers=khoa).json()
    assert me["certificate"] is None and me["survey"]["required"] is True and me["survey"]["done"] is False
    from sqlalchemy import select

    from app.db import Runner
    with database.SessionLocal() as db:
        token = db.scalar(select(Runner.certificate_token).where(Runner.bib == "9001"))
    assert client.get(f"/api/events/survey/certificates/{token}").status_code == 403
    assert client.get(f"/api/events/survey/certificates/{token}/view").status_code == 403
    assert client.post(f"{ev}/runners/9001/certificate/send", headers=boss).status_code == 400
    assert client.get(f"{ev}/certificates/mail", headers=boss).json()["counts"]["locked"] == 2

    form = client.get("/api/events/survey/runner/survey", headers=khoa).json()
    q1, q2, q3, q4, q5 = form["questions"]
    assert form["done"] is False and form["title"] and len(q1["rows"]) == 8 and q1["points"] == 5 and q3["other"]

    def send(answers, who=khoa):
        return client.post("/api/events/survey/runner/survey", headers=who, json={"answers": answers})
    full = {q1["id"]: {"rows": {row: 5 for row in q1["rows"]}}, q2["id"]: {"choice": "Hài lòng"},
            q3["id"]: {"choices": ["Kết nối bạn bè và cộng đồng IU", "Khác"], "other": "=HYPERLINK(1)"},
            q4["id"]: {"choice": "Chắc chắn có"}, q5["id"]: {"text": "  Thêm trạm nước ở km 2  "}}
    missing = {**full, q1["id"]: {"rows": {q1["rows"][0]: 4}}}
    r = send(missing)
    assert r.status_code == 400 and "Câu 1" in r.json()["detail"] and "7 tiêu chí" in r.json()["detail"]
    assert "Câu 2" in send({**full, q2["id"]: {}}).json()["detail"]
    assert "Câu 2" in send({**full, q2["id"]: {"choice": "Không có lựa chọn này"}}).json()["detail"]
    assert "Khác" in send({**full, q3["id"]: {"choices": ["Khác"], "other": "  "}}).json()["detail"]
    assert "Câu 1" in send({**full, q1["id"]: {"rows": {row: 6 for row in q1["rows"]}}}).json()["detail"]   # ngoài thang
    assert client.get("/api/events/survey/runner/me", headers=khoa).json()["survey"]["done"] is False

    # câu tự luận không bắt buộc; gửi đủ thì chứng nhận mở ngay, không gửi lại được
    me = send({**full, q1["id"]: {"rows": {**full[q1["id"]]["rows"], q1["rows"][0]: 3}}}).json()
    assert me["survey"]["done"] is True and me["certificate"]
    assert client.get(me["certificate"]).status_code == 200 and client.get(me["certificate"] + "/view").status_code == 200
    assert send(full).status_code == 409
    assert client.get(f"{ev}/certificates/mail", headers=boss).json()["counts"]["locked"] == 1
    me = send({q1["id"]: {"rows": {row: 2 for row in q1["rows"]}}, q2["id"]: {"choice": "Hài lòng"},
               q3["id"]: {"choices": ["Có những trải nghiệm vui vẻ và đáng nhớ"]}, q4["id"]: {"choice": "Không"}}, ha).json()
    assert me["survey"]["done"] is True and me["certificate"]

    # dashboard: thống kê từng câu, ý kiến "Khác", câu tự luận; CSV an toàn với Excel
    res = client.get(f"{ev}/survey", headers=boss).json()["results"]
    assert res["done"] == 2 and res["total"] == 2
    grid, single, multi, _, text = res["questions"]
    assert grid["rows"][0] == {"text": q1["rows"][0], "n": 2, "avg": 2.5, "counts": [0, 1, 1, 0, 0]}
    assert {o["text"]: o["count"] for o in single["options"]}["Hài lòng"] == 2
    assert {o["text"]: o["count"] for o in multi["options"]}["Khác"] == 1
    assert multi["others"][0]["bib"] == "9001" and multi["others"][0]["text"] == "=HYPERLINK(1)"
    assert text["n"] == 1 and text["answers"][0]["text"] == "Thêm trạm nước ở km 2"
    csv_text = client.get(f"{ev}/survey.csv", headers=boss).content.decode("utf-8-sig")
    assert f"Câu 1 · {q1['rows'][0]}" in csv_text and "'=HYPERLINK(1)" in csv_text and "9002,Vũ Thu Hà" in csv_text

    # sửa bộ câu hỏi: câu trả lời cũ giữ nguyên, lựa chọn đã đổi chữ thành "lựa chọn cũ"; kiểm tra dữ liệu sai
    conf = state["config"]
    conf["questions"][1]["options"] = ["Rất hài lòng", "Khá hài lòng", "Bình thường", "Không hài lòng"]
    conf["questions"][2]["options"].append("Khác.")   # mục "Khác" đã tự có: bỏ dòng trùng
    saved = client.put(f"{ev}/survey", headers=boss, json={"config": conf}).json()
    assert saved["saved"] is True and "Khác." not in saved["config"]["questions"][2]["options"]
    single = saved["results"]["questions"][1]
    assert {o["text"]: (o["count"], o.get("old", False)) for o in single["options"]}["Hài lòng"] == (2, True)
    bad = client.put(f"{ev}/survey", headers=boss, json={"config": {**conf, "questions": []}})
    assert bad.status_code == 400 and "ít nhất một câu" in bad.json()["detail"]
    bad = client.put(f"{ev}/survey", headers=boss, json={"config": {**conf, "questions": [{"type": "single", "text": "A",
                                                                                          "options": ["Một"]}]}})
    assert bad.status_code == 400 and "lựa chọn" in bad.json()["detail"]

    # VĐV đã làm khảo sát thì không xoá nhầm được; bảng chứng nhận có trạng thái khảo sát; tắt thì không còn yêu cầu
    assert client.delete(f"{ev}/runners/9001", headers=boss).status_code == 409
    rows = client.get(f"{ev}/certificates/runners", headers=boss).json()["items"]
    assert {r["bib"]: r["survey"] for r in rows} == {"9001": "done", "9002": "done"}
    client.put(f"{ev}/survey/settings", headers=boss, json={"required": False})
    assert client.get("/api/events/survey/runner/me", headers=ha).json()["survey"]["required"] is False
    assert {r["bib"]: r["survey"] for r in client.get(f"{ev}/certificates/runners", headers=boss).json()["items"]} == \
        {"9001": "", "9002": ""}


def test_survey_section(client):
    """Mục Khảo sát riêng trên dashboard: quyền survey.view / survey.manage (cấp sẵn một lần cho vai trò có "certs"),
    lọc theo cự ly, danh sách từng VĐV, phiếu trả lời từng người (VĐV cũng xem lại được), cho VĐV làm lại."""
    from sqlalchemy import select

    from app import permissions
    from app.db import AdminRole, AdminUser, AdminUserRole, AppSetting

    add_event("svsec", TMP, kind="run")
    import_runners("svsec", ("Số BIB,Họ tên,SĐT,Cự ly,Email,CCCD\n"
                             "7001,Đặng Quốc Anh,0901007001,6km,a@example.com,001203007001\n"
                             "7002,Ngô Bảo Châu,0901007002,3km,c@example.com,001203007002\n"
                             "7003,Phạm Thu Trang,0901007003,6km,t@example.com,001203007003\n").encode())
    # vai trò cũ chỉ có "certs": lần khởi động đầu sau khi tách quyền thì được thêm quyền Khảo sát, chỉ một lần
    with database.SessionLocal.begin() as db:
        seeded = db.get(AppSetting, permissions.SURVEY_SEEDED)
        if seeded:
            db.delete(seeded)
        db.add(AdminRole(name="Ảnh & chứng nhận", description="", permissions="certs"))
        db.add(AdminRole(name="Chỉ xem khảo sát", description="", permissions="survey.view"))
    permissions.ensure_defaults()
    with database.SessionLocal.begin() as db:
        roles = {r.name: r for r in db.scalars(select(AdminRole))}
        assert roles["Ảnh & chứng nhận"].permissions == "certs,survey.view,survey.manage"
        assert "survey.manage" in roles["Điều hành"].permissions
        roles["Ảnh & chứng nhận"].permissions = "certs"   # admin bỏ quyền đi thì không tự cấp lại
        for name, role in (("svxem", "Chỉ xem khảo sát"), ("svanh", "Ảnh & chứng nhận"), ("svboss2", None)):
            account = AdminUser(username=name, full_name=name, password_hash=hash_code("mat-khau-sv"))
            db.add(account)
            db.flush()
            if role:
                db.add(AdminUserRole(admin_id=account.id, role_id=roles[role].id))
    permissions.ensure_defaults()
    with database.SessionLocal() as db:
        assert db.scalar(select(AdminRole.permissions).where(AdminRole.name == "Ảnh & chứng nhận")) == "certs"

    api, ev = "/api/admin", "/api/admin/events/svsec"

    def admin(name):
        return {"X-Admin-Session": client.post(f"{api}/login", json={"username": name, "password": "mat-khau-sv"})
                .json()["session"]}
    boss, viewer, photos = admin("svboss2"), admin("svxem"), admin("svanh")
    assert client.get(f"{ev}/survey", headers=photos).status_code == 403
    assert client.get(f"{ev}/survey", headers=viewer).status_code == 200
    assert client.put(f"{ev}/survey/settings", headers=viewer, json={"required": True}).status_code == 403
    assert client.put(f"{ev}/survey/settings", headers=boss, json={"required": True}).json()["required"] is True
    assert client.get(f"{ev}/certificates/mail", headers=boss).json()["survey_required"] is True

    def login(cccd):
        return {"X-Runner-Session": client.post("/api/events/svsec/runner/login", json={"id_number": cccd}).json()["session"]}
    anh, chau = login("001203007001"), login("001203007002")
    form = client.get("/api/events/svsec/runner/survey", headers=anh).json()
    assert form["mine"] is None
    q1, q2, q3, q4, q5 = form["questions"]

    def answers(score, choice):
        return {q1["id"]: {"rows": {row: score for row in q1["rows"]}}, q2["id"]: {"choice": choice},
                q3["id"]: {"choices": ["Khác"], "other": "Gặp bạn cũ"}, q4["id"]: {"choice": "Chắc chắn có"},
                q5["id"]: {"text": "Rất vui"}}
    for who, score, choice in ((anh, 5, "Rất hài lòng"), (chau, 3, "Bình thường")):
        assert client.post("/api/events/svsec/runner/survey", headers=who,
                           json={"answers": answers(score, choice)}).status_code == 200

    # VĐV xem lại câu trả lời của mình
    mine = client.get("/api/events/svsec/runner/survey", headers=anh).json()["mine"]
    assert mine["questions"][0]["rows"][0] == {"text": q1["rows"][0], "score": 5}
    assert mine["questions"][2]["choices"] == [{"text": "Khác"}] and mine["questions"][2]["other"] == "Gặp bạn cũ"
    assert mine["questions"][4]["answer"] == "Rất vui" and mine["removed"] == 0

    # thống kê theo cự ly, lọc kết quả và CSV theo cự ly
    state = client.get(f"{ev}/survey", headers=viewer).json()
    assert state["distances"] == [{"distance": "3km", "total": 1, "done": 1}, {"distance": "6km", "total": 2, "done": 1}]
    six = client.get(f"{ev}/survey?distance=6km", headers=viewer).json()["results"]
    assert (six["done"], six["total"], six["distance"]) == (1, 2, "6km")
    assert six["questions"][0]["rows"][0]["avg"] == 5.0
    csv_text = client.get(f"{ev}/survey.csv?distance=3km", headers=viewer).content.decode("utf-8-sig")
    assert "7002" in csv_text and "7001" not in csv_text

    # danh sách từng VĐV: lọc trạng thái, tìm tên không dấu, lọc cự ly; chứng nhận mở / khoá / chưa có
    def listed(**params):
        return client.get(f"{ev}/survey/runners", headers=viewer, params=params).json()
    data = listed()
    assert data["total"] == 3 and data["required"] is True
    assert [r["bib"] for r in data["results"]][-1] == "7003" and data["results"][-1]["submitted_at"] is None
    assert [r["bib"] for r in listed(status="none")["results"]] == ["7003"]
    assert {r["bib"] for r in listed(status="done")["results"]} == {"7001", "7002"}
    assert [r["bib"] for r in listed(q="ngo bao")["results"]] == ["7002"]
    assert [r["bib"] for r in listed(q="7003")["results"]] == ["7003"]
    assert {r["bib"] for r in listed(distance="6km")["results"]} == {"7001", "7003"}
    assert {r["certificate"] for r in data["results"]} == {"none"}

    # phiếu trả lời từng người trên dashboard
    sheet = client.get(f"{ev}/survey/runners/7002", headers=viewer).json()
    assert sheet["full_name"] == "Ngô Bảo Châu" and sheet["questions"][1]["choices"] == [{"text": "Bình thường"}]
    assert client.get(f"{ev}/survey/runners/7003", headers=viewer).status_code == 404
    assert client.get(f"{ev}/survey/runners/9999", headers=viewer).status_code == 404

    # cho làm lại: cần survey.manage, ghi nhật ký, VĐV gửi lại được
    assert client.delete(f"{ev}/survey/runners/7002", headers=viewer).status_code == 403
    assert client.delete(f"{ev}/survey/runners/7002", headers=boss).json()["ok"] is True
    assert client.delete(f"{ev}/survey/runners/7002", headers=boss).status_code == 409
    me = client.get("/api/events/svsec/runner/me", headers=chau).json()
    assert me["survey"]["done"] is False
    with database.SessionLocal() as db:
        from app.db import AdminLog
        assert db.scalar(select(AdminLog.detail).where(AdminLog.action == "Cho VĐV làm lại khảo sát")) == \
            "svsec: BIB 7002 - Ngô Bảo Châu"
    assert client.post("/api/events/svsec/runner/survey", headers=chau,
                       json={"answers": answers(4, "Hài lòng")}).status_code == 200
    assert client.get(f"{ev}/survey/runners/7002", headers=viewer).json()["questions"][1]["choices"] == [{"text": "Hài lòng"}]


def test_ipv6_loopback_forwarder():
    """[::1]:cổng chuyển nguyên vẹn sang 127.0.0.1:cổng (Cloudflare Tunnel đặt "localhost" trên Windows)."""
    import asyncio
    import socket

    from app import loopback6

    async def main():
        async def echo(r, w):
            data = await r.read(100)
            w.write(b"OK:" + data)
            await w.drain()
            w.close()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        upstream = await asyncio.start_server(echo, "127.0.0.1", port)
        try:
            proxy = await loopback6.start(port)
        except OSError:
            proxy = None
        if proxy is None:   # máy không có IPv6
            upstream.close()
            return None
        r, w = await asyncio.open_connection("::1", port)
        w.write(b"ping")
        await w.drain()
        got = await asyncio.wait_for(r.read(100), 5)
        w.close()
        proxy.close()
        upstream.close()
        assert await loopback6.start(0) is None
        return got

    got = asyncio.run(main())
    assert got in (None, b"OK:ping")


def test_drive_import(client, monkeypatch):
    """Nhập ảnh từ Drive: giữ thư mục con, không ghi đè ảnh đã có, chạy lại thì bỏ qua ảnh đã tải."""
    import json as _json
    import time as _time

    from app import photo_drive
    from app.config import settings
    from app.db import AdminUser

    source = TMP / "drive-src"
    source.mkdir()
    add_event("drive-run", source)
    with database.SessionLocal.begin() as db:
        db.add(AdminUser(username="drive.boss", full_name="Drive", password_hash=hash_code("mat-khau-dai")))
    api = "/api/admin"
    auth = {"X-Admin-Session": client.post(f"{api}/login", json={"username": "drive.boss", "password": "mat-khau-dai"})
            .json()["session"]}
    link = "https://drive.google.com/drive/u/1/folders/ROOTfolder1234"

    monkeypatch.setattr(settings, "yb_google_api_key", "")
    r = client.post(f"{api}/events/drive-run/drive-import", json={"link": link}, headers=auth)
    assert r.status_code == 400 and "YB_GOOGLE_API_KEY" in r.json()["detail"]
    monkeypatch.setattr(settings, "yb_google_api_key", "k")
    assert client.post(f"{api}/events/drive-run/drive-import", json={"link": "https://example.com/khong-phai"},
                       headers=auth).status_code == 400

    listing = {
        "ROOTfolder1234": [{"id": "sub1folder99", "name": "Đích", "mimeType": photo_drive.FOLDER},
                           {"id": "fileA000001", "name": "a.jpg", "mimeType": "image/jpeg", "size": "3"},
                           {"id": "fileDoc0001", "name": "ghi-chu.txt", "mimeType": "text/plain", "size": "1"}],
        "sub1folder99": [{"id": "fileB000001", "name": "b:x.JPG", "mimeType": "image/jpeg", "size": "4"}],
    }
    content = {"fileA000001": b"AAA", "fileB000001": b"BBBB"}

    def fake_get(url, timeout=60):
        m = re.search(r"/files/([A-Za-z0-9]+)\?alt=media", url)
        if m:
            return content[m.group(1)]
        parent = re.search(r"%27([A-Za-z0-9]+)%27", url).group(1)
        return _json.dumps({"files": listing[parent]}).encode()

    blocked = {"fileB000001": 1}   # lần đầu tải ảnh b bị Google tạm chặn, chờ rồi thử lại được

    def flaky_get(url, timeout=60):
        m = re.search(r"/files/([A-Za-z0-9]+)\?alt=media", url)
        if m and blocked.get(m.group(1), 0) > 0:
            blocked[m.group(1)] -= 1
            import io
            import urllib.error
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b"<title>Sorry...</title>"))
        return fake_get(url, timeout)

    monkeypatch.setattr(photo_drive, "_get", flaky_get)
    monkeypatch.setattr(photo_drive, "BLOCK_WAITS", (0, 0))
    monkeypatch.setattr(photo_drive, "PAUSE", 0)

    def run_once():
        job = client.post(f"{api}/events/drive-run/drive-import", json={"link": link}, headers=auth)
        assert job.status_code == 200, job.text
        for _ in range(200):
            job = client.get(f"{api}/events/drive-run/drive-import", headers=auth).json()
            if job["state"] != "running":
                return job
            _time.sleep(0.02)
        raise AssertionError("việc nhập ảnh không xong")

    dest = source / "drive-ROOTfolder1234"
    (dest).mkdir()
    (dest / "a.jpg").write_bytes(b"cu-khac-dung-luong")   # ảnh có sẵn trùng tên: không bị ghi đè
    job = run_once()
    assert job["state"] == "done" and job["total"] == 2 and job["new"] == 2 and job["failed"] == 0
    assert (dest / "a.jpg").read_bytes() == b"cu-khac-dung-luong"
    assert (dest / "a__fileA00000.jpg").read_bytes() == b"AAA"
    assert (dest / "Đích" / "b_x.JPG").read_bytes() == b"BBBB"
    assert not list(dest.rglob(".*.part"))
    job = run_once()
    assert job["new"] == 0 and job["skipped"] == 2

    (dest / "Đích" / "b_x.JPG").unlink()
    blocked["fileB000001"] = 99   # bị chặn mãi: hết lượt chờ thì dừng cả việc, không đánh lỗi từng ảnh
    job = run_once()
    assert job["state"] == "done" and job["failed"] == 0 and job["note"].startswith("Dừng: Google vẫn chặn")
    assert not (dest / "Đích" / "b_x.JPG").exists()


def test_photo_gallery(client):
    from app.db import AdminUser, Bib

    source = TMP / "gallery-src"
    source.mkdir()
    add_event("gallery-run", source)
    with database.SessionLocal.begin() as db:
        from sqlalchemy import select
        ev = db.scalar(select(Event).where(Event.slug == "gallery-run"))
        db.add(AdminUser(username="gallery.boss", full_name="G", password_hash=hash_code("mat-khau-dai")))
        a = Photo(event_id=ev.id, rel_path="drive-x/Đích/a_100%.jpg", path_hash="a" * 64, file_size=1, mtime_ns=1,
                  token="g" * 31 + "a", status="done")
        b = Photo(event_id=ev.id, rel_path="drive-x/b.jpg", path_hash="b" * 64, file_size=1, mtime_ns=1,
                  token="g" * 31 + "b", status="done")
        bad = Photo(event_id=ev.id, rel_path="hong.jpg", path_hash="c" * 64, file_size=1, mtime_ns=1,
                    token="g" * 31 + "c", status="error")
        db.add_all([a, b, bad])
        db.flush()
        db.add_all([Face(event_id=ev.id, photo_id=a.id, encoding=b"\0" * 1024),
                    Face(event_id=ev.id, photo_id=a.id, encoding=b"\0" * 1024),
                    Bib(event_id=ev.id, photo_id=a.id, number="1234", confidence=0.9)])
        event_id = ev.id
    api = "/api/admin/events/gallery-run/photos"
    assert client.get(api).status_code == 401
    auth = {"X-Admin-Session": client.post("/api/admin/login", json={"username": "gallery.boss", "password": "mat-khau-dai"})
            .json()["session"]}
    data = client.get(api, headers=auth).json()
    assert data["total"] == 2 and [x["path"] for x in data["items"]] == ["drive-x/b.jpg", "drive-x/Đích/a_100%.jpg"]
    first = data["items"][1]
    assert first["faces"] == 2 and first["bibs"] == ["1234"]
    assert first["runners"] == [{"bib": "1234", "name": "", "bib_name": "", "distance": ""}]   # BIB chưa đăng ký
    assert first["thumb"] == f"/media/{event_id}/{'g' * 31}a_t.jpg"
    assert client.get(api, params={"faces": "yes"}, headers=auth).json()["total"] == 1
    assert client.get(api, params={"faces": "no"}, headers=auth).json()["items"][0]["path"] == "drive-x/b.jpg"
    assert client.get(api, params={"q": "100%"}, headers=auth).json()["total"] == 1
    assert client.get(api, params={"q": "_"}, headers=auth).json()["total"] == 1   # "_" không phải ký tự đại diện
    assert client.get(api, params={"q": "1234"}, headers=auth).json()["items"][0]["bibs"] == ["1234"]   # lọc theo BIB
    assert client.get(api, params={"limit": 1, "offset": 1}, headers=auth).json()["items"][0]["faces"] == 2


def test_snap_bib():
    from app.vision import snap_bib, snap_bibs

    known = {"I30120", "I60116", "I30432", "I30121"}
    assert snap_bib("130120", known) == "I30120"    # chữ I đọc thành số 1
    assert snap_bib("U60116", known) == "I60116"    # đọc nhầm chữ cái đầu
    assert snap_bib("30432", known) == "I30432"     # mất chữ I
    assert snap_bib("I30121", known) == "I30121"
    assert snap_bib("2026", known) == "2026"        # không khớp BIB nào: giữ nguyên
    assert snap_bib("130120", set()) == "130120"
    assert snap_bib("130120", {"I30120", "L30120"}) == "130120"   # hai BIB cùng khớp: không đoán
    assert snap_bibs([("130120", 0.7), ("I30120", 0.9), ("2026", 0.8)], known) == [("I30120", 0.9)]   # bỏ số lạ
    assert snap_bibs([("2026", 0.8)], set()) == [("2026", 0.8)]   # chưa có danh sách VĐV: giữ nguyên

    # BIB bị che phần đầu, chỉ thấy đuôi; sai một ký tự; hai dạng BIB I và U
    known = {"I30120", "I30121", "I60231", "I30150", "I30250", "U30250", "U30016", "U30026"}
    assert snap_bib("0231", known) == "I60231"
    assert snap_bib("0250", known) == "0250"        # đuôi khớp cả I30250 và U30250: không đoán
    assert snap_bib("231", known) == "231"          # đuôi dưới 4 chữ số: không đoán
    assert snap_bib("150150", known) == "I30150"    # "I30150" đọc thành "150150"
    assert snap_bib("I30122", known) == "I30122"    # sai một ký tự nhưng gần cả I30120 lẫn I30121: không đoán
    assert snap_bib("U3006", known) == "U3006"      # gần nhiều BIB: không đoán
    assert snap_bib("130250", known) == "130250"    # I hay U đều có: không đoán


def test_fix_photo_bibs_and_search(client):
    from sqlalchemy import select

    from app.db import Bib, Runner
    from app.runners import fix_photo_bibs

    source = TMP / "snap-src"
    source.mkdir()
    add_event("snap-run", source, bib_enabled=True)
    with database.SessionLocal.begin() as db:
        ev = db.scalar(select(Event).where(Event.slug == "snap-run"))
        db.add(Runner(event_id=ev.id, bib="I30120", full_name="A", bib_name="Nhật", phone="0900000000"))
        p = Photo(event_id=ev.id, rel_path="a.jpg", path_hash="s" * 64, file_size=1, mtime_ns=1,
                  token="s" * 32, status="done")
        db.add(p)
        db.flush()
        db.add_all([Bib(event_id=ev.id, photo_id=p.id, number="130120", confidence=0.7),
                    Bib(event_id=ev.id, photo_id=p.id, number="I30120", confidence=0.9),
                    Bib(event_id=ev.id, photo_id=p.id, number="2026", confidence=0.8)])
        event_id = ev.id
    assert client.get("/api/events/snap-run/bib/130120").json()["total"] == 1   # gõ nhầm vẫn tìm đúng
    assert fix_photo_bibs(event_id) == {"checked": 3, "changed": 0, "merged": 1, "dropped": 1}
    with database.SessionLocal() as db:
        assert sorted(db.scalars(select(Bib.number).where(Bib.event_id == event_id))) == ["I30120"]
    found = client.get("/api/events/snap-run/bib/I30120").json()
    assert found["total"] == 1 and found["results"][0]["bibs"] == [{"bib": "I30120", "name": "Nhật"}]   # hiện khi xem ảnh
    assert client.get("/api/events/snap-run/bib/130120").json()["total"] == 1


def test_reread_bibs(monkeypatch):
    """Đọc lại số BIB của ảnh đã xử lý: thay dòng bibs theo cách đối chiếu hiện tại, không đụng ảnh/khuôn mặt."""
    from sqlalchemy import select

    from app import indexer
    from app.db import Bib, Runner

    source = TMP / "reread-src"
    source.mkdir()
    (source / "a.jpg").write_bytes(jpeg(bib_image("0231")))
    add_event("reread-run", source, bib_enabled=True)
    with database.SessionLocal.begin() as db:
        ev = db.scalar(select(Event).where(Event.slug == "reread-run"))
        db.add(Runner(event_id=ev.id, bib="I60231", full_name="Huy Lê", phone="0900000001"))
        p = Photo(event_id=ev.id, rel_path="a.jpg", path_hash="r" * 64, file_size=1, mtime_ns=1,
                  token="r" * 32, status="done")
        gone = Photo(event_id=ev.id, rel_path="mat.jpg", path_hash="q" * 64, file_size=1, mtime_ns=1,
                     token="q" * 32, status="done")
        db.add_all([p, gone])
        db.flush()
        db.add(Bib(event_id=ev.id, photo_id=p.id, number="2026", confidence=0.9))
        db.add(Face(event_id=ev.id, photo_id=p.id, encoding=b"\0" * 1024))
        event_id, photo_id = ev.id, p.id
    stats = indexer.reread_bibs("reread-run")
    assert stats == {"photos": 1, "bibs": 1, "missing": 1}
    with database.SessionLocal() as db:
        assert db.scalars(select(Bib.number).where(Bib.photo_id == photo_id)).all() == ["I60231"]
        assert db.scalar(select(database.func.count()).select_from(Face).where(Face.event_id == event_id)) == 1
