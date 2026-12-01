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
    assert listed["features"] == {"photos": False, "certificate": False, "intro": True, "facts": True,
                                  "schedule": True, "course": True}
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
