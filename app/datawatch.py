"""Xuất dữ liệu ra thư mục để tổng hợp bằng Excel, chạy ngầm và cập nhật định kỳ (manage.py watch-data).

Mỗi lượt ghi 3 file CSV (UTF-8 có BOM để Excel đọc đúng tiếng Việt):
- nhat-ky.csv       toàn bộ nhật ký thao tác (cũ đến mới): đăng nhập, phát đồ, check-in, phát huy chương, gửi email...
- tinh-trang-vdv.csv  mỗi VĐV một dòng: thông tin đăng ký, email, miễn trừ, uỷ quyền, nhận đồ, check-in, huy chương
- tong-hop.csv      các con số tổng hợp theo cự ly
Ghi ra file tạm rồi đổi tên, nên Excel không bao giờ đọc phải file ghi dở. File đang mở trong Excel (bị khoá)
thì bỏ qua lượt đó, lượt sau ghi lại.
"""
import csv
import os
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from . import db as database
from .db import AdminLog, Event, EventSettings, Runner, RunnerMedal, RunnerProfile, RunnerProxy
from .runners import has_medal

RUNNER_HEADER = ["Số BIB", "Tên BIB", "Họ tên", "Cự ly", "Size áo", "Số điện thoại", "Đối tượng", "Email",
                 "Ngày sinh", "Gửi email lúc", "Xác nhận miễn trừ", "Xác nhận miễn trừ lúc",
                 "Uỷ quyền nhận thay cho", "SĐT người được uỷ quyền", "4 số cuối CCCD người được uỷ quyền",
                 "Nhận đồ lúc", "Người nhận thay", "SĐT người nhận thay", "Check-in lúc",
                 "Huy chương", "Phát huy chương lúc", "Người phát huy chương", "Gửi ảnh lúc", "Có chứng nhận"]


def _t(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


def _text(value: str) -> str:
    """Thêm dấu ' trước dãy số (SĐT, 4 số CCCD) để Excel không bỏ số 0 ở đầu."""
    return "'" + value if value else ""


def runner_rows(event: Event) -> list[list]:
    with database.SessionLocal() as db:
        conf = db.get(EventSettings, event.id)
        runners = db.scalars(select(Runner).where(Runner.event_id == event.id).order_by(Runner.bib)).all()
        profiles = {p.runner_id: p for p in db.scalars(select(RunnerProfile).where(RunnerProfile.event_id == event.id))}
        proxies = {p.runner_id: p for p in db.scalars(select(RunnerProxy).where(RunnerProxy.event_id == event.id))}
        medals = {m.runner_id: m for m in db.scalars(select(RunnerMedal).where(RunnerMedal.event_id == event.id))}
    rows = []
    for r in runners:
        p = profiles.get(r.id) or RunnerProfile()
        x, m = proxies.get(r.id), medals.get(r.id)
        accepted = (not (conf and conf.terms)) or bool(r.terms_accepted_at and r.terms_accepted_at >= conf.terms_updated_at)
        rows.append([r.bib, r.bib_name, r.full_name, r.distance, r.shirt_size, _text(r.phone), p.category or "",
                     p.email or "", p.birth_date.strftime("%d/%m/%Y") if p.birth_date else "", _t(p.email_sent_at),
                     "Đã xác nhận" if accepted else "Chưa", _t(r.terms_accepted_at),
                     x.name if x else "", _text(x.phone) if x else "", _text(x.id_last4) if x else "",
                     _t(r.shirt_received_at), p.proxy_name or "", _text(p.proxy_phone or ""), _t(p.checked_in_at),
                     "Có" if has_medal(p.category) else "Không", _t(m.given_at) if m else "", m.given_by if m else "",
                     _t(r.photo_at), "Có" if r.certificate_file else "Chưa"])
    return rows


def summary_rows(rows: list[list]) -> list[list]:
    """Tổng hợp theo cự ly từ bảng tình trạng VĐV."""
    col = {name: i for i, name in enumerate(RUNNER_HEADER)}
    groups: dict[str, Counter] = {}
    for row in rows:
        for key in ("Tất cả", row[col["Cự ly"]] or "—"):
            c = groups.setdefault(key, Counter())
            c["VĐV"] += 1
            c["Có email"] += bool(row[col["Email"]])
            c["Đã gửi email"] += bool(row[col["Gửi email lúc"]])
            c["Đã xác nhận miễn trừ"] += row[col["Xác nhận miễn trừ"]] == "Đã xác nhận"
            c["Đã khai báo uỷ quyền"] += bool(row[col["Uỷ quyền nhận thay cho"]])
            c["Đã nhận đồ"] += bool(row[col["Nhận đồ lúc"]])
            c["Nhận thay"] += bool(row[col["Người nhận thay"]])
            c["Đã check-in"] += bool(row[col["Check-in lúc"]])
            c["Đăng ký huy chương"] += row[col["Huy chương"]] == "Có"
            c["Đã phát huy chương"] += bool(row[col["Phát huy chương lúc"]])
    names = ["VĐV", "Có email", "Đã gửi email", "Đã xác nhận miễn trừ", "Đã khai báo uỷ quyền", "Đã nhận đồ",
             "Nhận thay", "Đã check-in", "Đăng ký huy chương", "Đã phát huy chương"]
    order = ["Tất cả"] + sorted(k for k in groups if k != "Tất cả")
    return [["Chỉ số"] + order] + [[n] + [groups[k][n] for k in order] for n in names]


def log_rows() -> list[list]:
    with database.SessionLocal() as db:
        logs = db.scalars(select(AdminLog).order_by(AdminLog.id)).all()
    return [[_t(r.created_at), r.username, r.action, r.detail] for r in logs]


def _write(path: Path, header: list | None, rows: list[list]) -> bool:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        if header:
            writer.writerow(header)
        writer.writerows(rows)
    try:
        os.replace(tmp, path)
        return True
    except PermissionError:   # đang mở trong Excel: để lượt sau
        tmp.unlink(missing_ok=True)
        return False


def export_once(slug: str, out: Path) -> dict:
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == slug))
    if not event:
        raise SystemExit(f"Không có sự kiện '{slug}'")
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    runners = runner_rows(event)
    logs = log_rows()
    summary = summary_rows(runners) + [[], ["Cập nhật lúc", stamp]]
    done = {"nhat-ky.csv": _write(out / "nhat-ky.csv", ["Thời gian", "Tài khoản", "Thao tác", "Chi tiết"], logs),
            "tinh-trang-vdv.csv": _write(out / "tinh-trang-vdv.csv", RUNNER_HEADER, runners),
            "tong-hop.csv": _write(out / "tong-hop.csv", None, summary)}
    return {"at": stamp, "logs": len(logs), "runners": len(runners), "written": done}


def watch(slug: str, out: Path, every: float = 60) -> None:
    while True:
        try:
            r = export_once(slug, out)
            skipped = [k for k, ok in r["written"].items() if not ok]
            print(f"{r['at']}  nhật ký {r['logs']} dòng, VĐV {r['runners']} dòng"
                  + (f"  (bỏ qua vì đang mở: {', '.join(skipped)})" if skipped else ""), flush=True)
        except Exception as exc:   # mất kết nối DB tạm thời...: thử lại lượt sau, không dừng
            print(f"{datetime.now():%Y-%m-%d %H:%M:%S}  lỗi: {exc}", flush=True)
        time.sleep(every)
