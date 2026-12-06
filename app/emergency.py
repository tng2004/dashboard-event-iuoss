"""Người liên hệ khẩn cấp của VĐV: chỉ mở khi người có quyền "emergency" bấm xem (trang quầy hoặc dashboard),
mỗi lần xem ghi nhật ký. VĐV tự xem và sửa thông tin của mình ở Không gian Runner.

- Lưu ở `event_options` khoá `emergency.<runner_id>` = JSON {"n": họ tên, "p": SĐT, "r": quan hệ,
  "at": lúc cập nhật, "src": "import" | "runner"}. Không đổi schema.
- Nhập từ file đăng ký (cột người liên hệ khẩn cấp, xem runners.COLUMNS): ô trống không xoá thông tin đã có,
  và không ghi đè thông tin chính VĐV đã tự sửa (src = "runner").
- Không trả về trong danh sách hay chi tiết VĐV thông thường; chỉ endpoint xem riêng (có ghi nhật ký) mới trả.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from sqlalchemy import select

from . import db as database
from .db import EventOption

PREFIX = "emergency."
PERMISSION = "emergency"
LIMITS = {"n": 100, "p": 20, "r": 50}


class EmergencyError(ValueError):
    """Lỗi hiển thị thẳng cho người dùng."""


def key(runner_id: int) -> str:
    return f"{PREFIX}{runner_id}"


def _parse(value: str | None) -> dict | None:
    try:
        data = json.loads(value) if value else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and (data.get("n") or data.get("p")) else None


def dump(name: str, phone: str, relation: str, source: str) -> str:
    data = {"n": name[:LIMITS["n"]], "p": phone[:LIMITS["p"]], "r": relation[:LIMITS["r"]],
            "at": datetime.now().isoformat(timespec="seconds"), "src": source}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def get(event_id: int, runner_id: int) -> dict | None:
    with database.SessionLocal() as db:
        row = db.get(EventOption, (event_id, key(runner_id)))
    return _parse(row.value if row else None)


def all_for_event(db, event_id: int) -> dict[int, dict]:
    out = {}
    for row in db.scalars(select(EventOption).where(EventOption.event_id == event_id,
                                                    EventOption.key.like(PREFIX + "%"))):
        suffix = row.key[len(PREFIX):]
        if suffix.isdigit() and (data := _parse(row.value)):
            out[int(suffix)] = data
    return out


def public(data: dict | None) -> dict | None:
    if not data:
        return None
    return {"name": data.get("n") or "", "phone": data.get("p") or "", "relation": data.get("r") or "",
            "updated_at": data.get("at"), "source": data.get("src") or ""}


def clean(name: str, phone: str, relation: str) -> tuple[str, str, str]:
    """Kiểm tra thông tin VĐV tự khai; trả (họ tên, SĐT đã chuẩn hoá, quan hệ)."""
    from .runners import normalize_phone
    name, relation = " ".join((name or "").split()), " ".join((relation or "").split())
    digits = normalize_phone(phone)
    if len(name) < 2:
        raise EmergencyError("Nhập họ tên người liên hệ khẩn cấp.")
    if not re.fullmatch(r"0\d{9,10}", digits):
        raise EmergencyError("Số điện thoại người liên hệ khẩn cấp không hợp lệ.")
    return name[:LIMITS["n"]], digits, relation[:LIMITS["r"]]


def save(event_id: int, runner_id: int, name: str, phone: str, relation: str, source: str) -> dict:
    with database.SessionLocal.begin() as db:
        db.merge(EventOption(event_id=event_id, key=key(runner_id), value=dump(name, phone, relation, source)))
    return get(event_id, runner_id)


def remove(db, event_id: int, runner_id: int) -> None:
    if row := db.get(EventOption, (event_id, key(runner_id))):
        db.delete(row)
