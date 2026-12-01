"""Bộ đếm lượt truy cập: lượt xem trang, số người truy cập (thiết bị khác nhau) mỗi ngày,
số VĐV vào Không gian Runner mỗi ngày và tổng số VĐV đã từng vào.

Đếm trong RAM (một tiến trình uvicorn), lưu định kỳ ra file JSON (VISITS_FILE) để khởi động lại không mất.
Không lưu IP hay User-Agent: mỗi thiết bị chỉ là HMAC(SECRET_KEY, ngày | IP | User-Agent) rút gọn,
chỉ giữ cho ngày hôm nay để đếm người không trùng; sang ngày mới là bỏ.
"""
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
from datetime import date, timedelta
from pathlib import Path

log = logging.getLogger("album")

# đường dẫn trang -> khoá đếm. Chỉ trang công khai mới tính vào số người truy cập.
PAGES = {"/": "home", "/runner": "runner", "/staff": "staff", "/admin": "admin"}
PUBLIC = {"home", "runner"}
LABELS = {"home": "Trang chủ", "runner": "Trang VĐV", "staff": "Trang quầy", "admin": "Dashboard"}
BOTS = re.compile(r"bot|crawl|spider|slurp|preview|monitor|curl|wget|python|httpx|go-http|headless|lighthouse",
                  re.I)
KEEP_DAYS = 400


class Visits:
    def __init__(self, path: Path, key: str = ""):
        self.path = Path(path)
        self.key = (key or secrets.token_hex(16)).encode()
        self.lock = threading.Lock()
        self.dirty = False
        self.since = date.today().isoformat()
        self.days: dict[str, dict] = {}
        self.today = date.today().isoformat()
        self.today_visitors: set[str] = set()
        self.today_runners: set[int] = set()
        self.runners_ever: dict[int, set[int]] = {}
        self.loaded = self._load()

    # ---------- lưu / nạp ----------
    def _load(self) -> bool:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, ValueError) as exc:
            log.warning("Không đọc được %s (%s): đếm lại từ đầu", self.path, exc)
            return False
        self.since = data.get("since") or self.since
        self.days = data.get("days") or {}
        self.runners_ever = {int(k): set(v) for k, v in (data.get("runners_ever") or {}).items()}
        if data.get("today") == self.today:
            self.today_visitors = set(data.get("today_visitors") or [])
            self.today_runners = set(data.get("today_runners") or [])
        return True

    def save(self) -> None:
        with self.lock:
            if not self.dirty:
                return
            cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
            self.days = {d: v for d, v in self.days.items() if d >= cutoff}
            text = json.dumps({"since": self.since, "days": self.days, "today": self.today,
                               "today_visitors": sorted(self.today_visitors),
                               "today_runners": sorted(self.today_runners),
                               "runners_ever": {str(k): sorted(v) for k, v in self.runners_ever.items()}},
                              ensure_ascii=False, separators=(",", ":"))
            self.dirty = False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("Không lưu được %s: %s", self.path, exc)
            self.dirty = True

    def seed_runners(self, event_id: int, runner_ids) -> None:
        """Lần đầu chạy: tính sẵn các VĐV chắc chắn đã từng đăng nhập (dữ liệu có từ trước khi có bộ đếm)."""
        with self.lock:
            self.runners_ever.setdefault(event_id, set()).update(runner_ids)
            self.dirty = True

    # ---------- ghi nhận ----------
    def _day(self) -> dict:
        """Bộ đếm của hôm nay; sang ngày mới thì bỏ danh sách thiết bị/VĐV của hôm trước. Gọi khi đang giữ lock."""
        today = date.today().isoformat()
        if today != self.today:
            self.today, self.today_visitors, self.today_runners = today, set(), set()
        return self.days.setdefault(today, {"views": {}, "visitors": 0, "runners": 0, "logins": 0})

    def page(self, path: str, ip: str, user_agent: str) -> None:
        """Một lượt mở trang (GET trả 200)."""
        name = PAGES.get(path.rstrip("/") or "/")
        if not name or not user_agent or BOTS.search(user_agent):
            return
        with self.lock:
            day = self._day()
            day["views"][name] = day["views"].get(name, 0) + 1
            if name in PUBLIC:
                mark = hmac.new(self.key, f"{self.today}|{ip}|{user_agent[:300]}".encode(),
                                hashlib.sha256).hexdigest()[:16]
                if mark not in self.today_visitors:
                    self.today_visitors.add(mark)
                    day["visitors"] += 1
            self.dirty = True

    def runner(self, event_id: int, runner_id: int, login: bool = False) -> None:
        """VĐV dùng Không gian Runner (đăng nhập hoặc gọi API bằng phiên đang có)."""
        with self.lock:
            day = self._day()
            if login:
                day["logins"] += 1
                self.dirty = True
            if runner_id not in self.today_runners:
                self.today_runners.add(runner_id)
                day["runners"] += 1
                self.dirty = True
            ever = self.runners_ever.setdefault(event_id, set())
            if runner_id not in ever:
                ever.add(runner_id)
                self.dirty = True

    # ---------- đọc ----------
    def report(self, days: int = 14) -> dict:
        with self.lock:
            self._day()
            start = date.today()
            rows = []
            for i in range(days):
                d = (start - timedelta(days=i)).isoformat()
                if d < self.since:
                    break
                v = self.days.get(d) or {"views": {}, "visitors": 0, "runners": 0, "logins": 0}
                rows.append({"date": d, "visitors": v["visitors"], "views": sum(v["views"].values()),
                             "pages": dict(v["views"]), "runners": v["runners"], "logins": v["logins"]})
            total_views = sum(sum(v["views"].values()) for v in self.days.values())
            total_visitors = sum(v["visitors"] for v in self.days.values())
            return {"since": self.since, "days": rows, "labels": LABELS,
                    "total": {"views": total_views, "visitors": total_visitors},
                    "runners_ever": {k: len(v) for k, v in self.runners_ever.items()}}


def read_file(path: Path) -> Visits:
    """Đọc file đếm (cho manage.py), không ghi lại."""
    return Visits(path)
