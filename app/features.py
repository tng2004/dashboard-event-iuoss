"""Bật/tắt chức năng và ẩn/hiện nội dung theo từng sự kiện (bảng event_options).

"photos" và "certificate" được máy chủ chặn thật khi tắt; các khối còn lại chỉ là ẩn/hiện trên landing page.
"""
from sqlalchemy import select

from . import db as database
from .config import settings
from .db import EventOption
from .limits import TTLCache

# mã -> (tên, mô tả, nhóm). Mặc định mọi thứ đều bật.
FEATURES = {
    "photos": ("Tìm ảnh sự kiện", "Tìm ảnh bằng selfie hoặc số BIB (landing, trang VĐV, trang tìm ảnh).", "function"),
    "certificate": ("E-certificate", "VĐV gửi ảnh sau khi chạy và tải chứng nhận hoàn thành.", "function"),
    "intro": ("Giới thiệu", "Khối giới thiệu giải và dải chữ chạy (đồng hồ đếm ngược luôn ở màn hình đầu).", "landing"),
    "facts": ("Thông tin nhanh", "Các ô Raceday, cự ly, hotline.", "landing"),
    "schedule": ("Lịch trình", "Lịch trình nhận racekit và ngày Raceday.", "landing"),
    "course": ("Cự ly & bản đồ", "Cự ly 3 km / 6 km và bản đồ đường chạy.", "landing"),
}
PREFIX = "feature."


# Bộ nhớ đệm cấu hình dùng chung (sự kiện, điều khoản, công tắc); trang quản trị ghi thì xoá (limits.Lanes).
CACHE = TTLCache(settings.config_cache_ttl)


def load(event_id: int) -> dict[str, bool]:
    return dict(CACHE.get(("features", event_id), lambda: _load(event_id)))


def _load(event_id: int) -> dict[str, bool]:
    with database.SessionLocal() as db:
        rows = db.scalars(select(EventOption).where(EventOption.event_id == event_id,
                                                    EventOption.key.like(PREFIX + "%"))).all()
    values = {key: True for key in FEATURES}
    for row in rows:
        key = row.key[len(PREFIX):]
        if key in values:
            values[key] = row.value != "0"
    return values


def save(event_id: int, changes: dict[str, bool]) -> dict[str, bool]:
    unknown = set(changes) - set(FEATURES)
    if unknown:
        raise ValueError(f"Không có chức năng: {', '.join(sorted(unknown))}")
    with database.SessionLocal.begin() as db:
        for key, on in changes.items():
            db.merge(EventOption(event_id=event_id, key=PREFIX + key, value="1" if on else "0"))
    return load(event_id)


def describe() -> list[dict]:
    return [{"key": k, "name": name, "description": text, "group": group}
            for k, (name, text, group) in FEATURES.items()]


# ---------- Ngày Raceday theo sự kiện: quầy tự chọn chế độ Check-in từ ngày này, trước đó là Nhận đồ ----------
RACEDAY = {"hcmiu-run-2026": "2026-12-04"}


def desk_mode(slug: str, today=None) -> str:
    from datetime import date
    day = RACEDAY.get(slug)
    today = today or date.today()
    return "checkin" if day and today >= date.fromisoformat(day) else "pickup"


# ---------- Mở nhận racekit: VĐV thấy mã QR, nhân viên đăng nhập được trang quầy ----------
PICKUP_KEY = "pickup.open"


def pickup_open(event_id: int, legacy: bool = False) -> bool:
    """Công tắc trên trang quản trị. Chưa bật/tắt lần nào thì theo cách cũ (đã đặt mã nhân viên = mở)."""
    def read():
        with database.SessionLocal() as db:
            row = db.get(EventOption, (event_id, PICKUP_KEY))
        return None if row is None else row.value == "1"
    value = CACHE.get(("pickup", event_id), read)
    return legacy if value is None else value


def pickup_ready(event_id: int, conf=None) -> bool:
    """Mở nhận racekit và có SECRET_KEY để ký mã QR."""
    return bool(settings.secret_key) and pickup_open(event_id, bool(conf and conf.staff_code_hash))


def set_pickup_open(event_id: int, on: bool) -> None:
    with database.SessionLocal.begin() as db:
        db.merge(EventOption(event_id=event_id, key=PICKUP_KEY, value="1" if on else "0"))
    CACHE.clear()
