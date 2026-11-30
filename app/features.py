"""Bật/tắt chức năng và ẩn/hiện nội dung theo từng sự kiện (bảng event_options).

"photos" và "certificate" được máy chủ chặn thật khi tắt; các khối còn lại chỉ là ẩn/hiện trên landing page.
"""
from sqlalchemy import select

from . import db as database
from .db import EventOption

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


def load(event_id: int) -> dict[str, bool]:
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
