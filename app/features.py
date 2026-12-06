"""Bật/tắt chức năng và ẩn/hiện nội dung theo từng sự kiện (bảng event_options).

"photos", "certificate", "upload" (VĐV gửi ảnh) và "racekit" (mã QR, uỷ quyền nhận thay của VĐV) được máy chủ chặn thật khi tắt; các khối còn lại chỉ là ẩn/hiện trên landing page.
"""
from sqlalchemy import select

from . import db as database
from .config import settings
from .db import EventOption
from .limits import TTLCache

# mã -> (tên, mô tả, nhóm). Mặc định mọi thứ đều bật.
FEATURES = {
    "photos": ("Tìm ảnh sự kiện", "Tìm ảnh bằng selfie hoặc số BIB (landing, trang VĐV, trang tìm ảnh).", "function"),
    "certificate": ("E-certificate", "VĐV xem và tải chứng nhận hoàn thành (tắt thì ẩn cả mục gửi ảnh).", "function"),
    "upload": ("Gửi ảnh nhận chứng nhận",
               "VĐV gửi ảnh sau khi chạy ở Không gian Runner. Tắt khi chứng nhận đã mở cho mọi VĐV: chỉ còn xem / tải "
               "chứng nhận (không ảnh hưởng minh chứng hoàn thành).", "function"),
    "racekit": ("Nhận racekit (Không gian Runner)",
                "Thẻ VĐV có mã QR nhận racekit / check-in, đơn miễn trừ trách nhiệm, uỷ quyền nhận thay, người liên hệ "
                "khẩn cấp. Tắt sau khi giải kết thúc: VĐV chỉ còn thấy chứng nhận, gửi ảnh (nếu bật) và tìm ảnh.", "function"),
    "intro": ("Giới thiệu", "Khối giới thiệu giải và dải chữ chạy (đồng hồ đếm ngược luôn ở màn hình đầu).", "landing"),
    "facts": ("Thông tin nhanh", "Các ô Raceday, cự ly, hotline.", "landing"),
    "schedule": ("Lịch trình", "Lịch trình nhận racekit và ngày Raceday.", "landing"),
    "course": ("Cự ly & bản đồ", "Cự ly 3 km / 6 km và bản đồ đường chạy.", "landing"),
    "after": ("Sau vạch đích", "Mục Tìm ảnh & Chứng nhận trên landing và các nút dẫn tới mục đó (tìm ảnh, chứng nhận vẫn "
              "dùng được ở Không gian Runner và trang tìm ảnh nếu chức năng còn bật).", "landing"),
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


# ---------- Giới hạn vị trí trang quầy: máy nhân viên phải ở trong bán kính quanh điểm phát ----------
GEO_KEY = "staff.geo"
GEO_DEFAULT = {"on": False, "lat": None, "lng": None, "radius_m": 3000}
GEO_MAX_ACCURACY = 500   # mét: sai số GPS tối đa được tính có lợi cho máy quầy (trong nhà GPS kém)


def geo_fence(event_id: int) -> dict:
    """{"on", "lat", "lng", "radius_m"}; lưu JSON ở event_options khoá staff.geo."""
    import json

    def read():
        with database.SessionLocal() as db:
            row = db.get(EventOption, (event_id, GEO_KEY))
        try:
            return {**GEO_DEFAULT, **json.loads(row.value)} if row else dict(GEO_DEFAULT)
        except ValueError:
            return dict(GEO_DEFAULT)
    return dict(CACHE.get(("geo", event_id), read))


def set_geo_fence(event_id: int, on: bool, lat: float | None, lng: float | None, radius_m: int) -> dict:
    import json
    if on and (lat is None or lng is None):
        raise ValueError("Cần toạ độ điểm phát trước khi bật giới hạn vị trí.")
    value = json.dumps({"on": on, "lat": lat, "lng": lng, "radius_m": radius_m})
    with database.SessionLocal.begin() as db:
        db.merge(EventOption(event_id=event_id, key=GEO_KEY, value=value))
    CACHE.clear()
    return geo_fence(event_id)


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Khoảng cách trên mặt đất (haversine), mét."""
    from math import asin, cos, radians, sin, sqrt
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lng2 - lng1) / 2) ** 2
    return 2 * 6371000 * asin(sqrt(a))


def parse_geo(header: str) -> tuple[float, float, float] | None:
    """Header X-Staff-Geo "lat,lng,sai_so_m" do trang quầy gửi; sai thì None."""
    try:
        lat, lng, acc = (float(x) for x in header.split(","))
    except ValueError:
        return None
    from math import isfinite
    if not all(isfinite(v) for v in (lat, lng, acc)) or not (-90 <= lat <= 90 and -180 <= lng <= 180) or acc < 0:
        return None
    return lat, lng, acc
