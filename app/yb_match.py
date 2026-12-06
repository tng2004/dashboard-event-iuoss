"""Khớp ảnh kỷ yếu với ảnh buổi lễ bằng nhận diện khuôn mặt (dashboard Yearbook > Ảnh buổi lễ).

Mỗi MSSV: lấy khuôn mặt lớn nhất trong từng ảnh kỷ yếu (YB_DIR/data/photos/<MSSV>/), tìm trong chỉ mục khuôn mặt
của sự kiện YB_EVENT bằng đúng mô hình và ngưỡng của tìm ảnh bằng selfie (cả SFace và dlib cùng đạt), rồi ghi
kết quả vào bảng yb_ceremony_matches (thay toàn bộ dòng cũ của MSSV đó).

Chạy nền bằng một luồng trong tiến trình web, mỗi lúc một đợt, trạng thái trong RAM. Việc nặng (giải mã ảnh,
tìm và mã hoá khuôn mặt) gửi sang process pool như request tìm ảnh, không chạy trên event loop.
Không lưu mã khuôn mặt của ảnh kỷ yếu: chỉ giữ trong RAM lúc quét.
"""
import json
import logging
import threading
import time
from collections import defaultdict
from datetime import datetime
from functools import partial

from sqlalchemy import delete, func, select

from . import db as database
from . import vision
from . import yearbook as yb
from .config import settings
from .db import AppSetting, Event, Photo, YbCeremonyMatch

log = logging.getLogger(__name__)

MAX_PIXELS = 120_000_000   # ảnh kỷ yếu chụp máy ảnh có thể rất lớn; chỉ giải mã trong tiến trình con
JOB_TIMEOUT = 180          # giây cho mỗi ảnh (chờ cả hàng đợi của pool)
LAST_KEY = "yb.match.last"

_lock = threading.Lock()
_job: dict | None = None
_cancel = threading.Event()


class MatchError(ValueError):
    """Lỗi hiển thị thẳng cho người dùng."""


def ceremony_event() -> Event | None:
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == settings.yb_event))
        if event is not None:
            db.expunge(event)
    return event


def status() -> dict:
    with _lock:
        if not _job:
            return {"state": "idle", "last": last_run()}
        return dict(_job, errors=list(_job["errors"][-100:]), last=last_run())


def last_run() -> dict | None:
    with database.SessionLocal() as db:
        row = db.get(AppSetting, LAST_KEY)
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def cancel() -> bool:
    with _lock:
        running = bool(_job and _job["state"] == "running")
    if running:
        _cancel.set()
    return running


def _yearbook_photos(only: set[str] | None) -> dict[str, list[str]]:
    """MSSV -> [tên file] của ảnh kỷ yếu."""
    with yb.engine().connect() as conn:
        rows = conn.execute(select(yb.photos.c.mssv, yb.photos.c.file_name).order_by(yb.photos.c.mssv, yb.photos.c.id)).all()
    out: dict[str, list[str]] = defaultdict(list)
    for mssv, name in rows:
        if only is None or mssv in only:
            out[mssv].append(name)
    return dict(out)


def start(pool, index, username: str, mssv: list[str] | None = None) -> dict:
    """Bắt đầu quét (toàn bộ, hoặc chỉ các MSSV đã chọn)."""
    global _job
    event = ceremony_event()
    if event is None:
        raise MatchError(f"Chưa có sự kiện ảnh buổi lễ {settings.yb_event} trong Album.")
    only = {yb.norm_mssv(m) for m in mssv if m.strip()} if mssv else None
    groups = _yearbook_photos(only)
    if not groups:
        raise MatchError("Không có ảnh kỷ yếu nào để quét.")
    with _lock:
        if _job and _job["state"] == "running":
            raise MatchError("Đang có một đợt quét chạy, hãy chờ xong hoặc dừng đợt đó.")
        _cancel.clear()
        _job = {"state": "running", "scope": "chọn" if only else "toàn bộ", "by": username,
                "started": time.time(), "finished": None, "total": len(groups), "done": 0,
                "matched": 0, "no_match": 0, "no_face": 0, "failed": 0, "photos": 0, "errors": []}
    threading.Thread(target=_run, args=(pool, index, event.id, event.slug, groups, username),
                     daemon=True, name="yb-match").start()
    return status()


def _encode(pool, mssv: str, name: str) -> bytes | None:
    """Mã khuôn mặt lớn nhất trong ảnh kỷ yếu (None nếu không thấy mặt)."""
    data = yb.original_path(mssv, name).read_bytes()
    job = partial(vision.analyze_upload, data, max_pixels=MAX_PIXELS, max_side=settings.index_max_side,
                  max_faces=1, bib_pattern=None)
    faces = pool.submit(job).result(timeout=JOB_TIMEOUT)["faces"]
    return faces[0]["encoding"] if faces else None


def _save(mssv: str, event_id: int, found: list[tuple[int, float, list]]) -> None:
    now = datetime.now().replace(microsecond=0)
    with database.SessionLocal.begin() as db:
        db.execute(delete(YbCeremonyMatch).where(YbCeremonyMatch.mssv == mssv))
        ok = set(db.scalars(select(Photo.id).where(Photo.id.in_([f[0] for f in found]), Photo.status == "done")))
        db.add_all(YbCeremonyMatch(mssv=mssv, photo_id=pid, event_id=event_id, score=round(score, 4), matched_at=now)
                   for pid, score, _people in found if pid in ok)


def _bump(**kw) -> None:
    with _lock:
        for k, v in kw.items():
            _job[k] += v


def _error(text: str) -> None:
    with _lock:
        _job["errors"].append(text)


def _run(pool, index, event_id: int, slug: str, groups: dict[str, list[str]], username: str) -> None:
    from .admin import log_action   # tránh import vòng
    state = "done"
    try:
        for mssv, names in groups.items():
            if _cancel.is_set():
                state = "cancelled"
                break
            queries, read_any = [], False
            for name in names:
                try:
                    encoding = _encode(pool, mssv, name)
                    read_any = True
                    if encoding is not None:
                        queries.append(encoding)
                except vision.BadImage as exc:
                    _error(f"{mssv}/{name}: {exc}")
                except FileNotFoundError:
                    _error(f"{mssv}/{name}: không thấy file trên ổ đĩa")
                except Exception as exc:
                    _error(f"{mssv}/{name}: lỗi {exc.__class__.__name__}")
            if not read_any:   # không đọc được ảnh nào: giữ kết quả cũ
                _bump(done=1, failed=1)
                continue
            found = index.search(event_id, queries, settings.match_threshold, settings.dlib_tolerance, "any") if queries else []
            _save(mssv, event_id, found)
            if not queries:
                _bump(done=1, no_face=1)
            elif found:
                _bump(done=1, matched=1, photos=len(found))
            else:
                _bump(done=1, no_match=1)
    except Exception as exc:   # không để luồng nền chết im lặng
        log.exception("Lỗi khi khớp ảnh kỷ yếu với ảnh buổi lễ")
        state = "error"
        _error(f"Dừng giữa chừng: {exc}")
    with _lock:
        _job["state"], _job["finished"] = state, time.time()
        j = {k: _job[k] for k in ("scope", "total", "done", "matched", "no_match", "no_face", "failed", "photos")}
    j.update(state=state, by=username, at=datetime.now().isoformat(timespec="seconds"))
    if j["scope"] == "toàn bộ":
        with database.SessionLocal.begin() as db:
            db.merge(AppSetting(key=LAST_KEY, value=json.dumps(j, ensure_ascii=False)))
    log_action(username, "Yearbook: khớp ảnh kỷ yếu với ảnh buổi lễ",
               f"{slug} ({j['scope']}): {j['done']}/{j['total']} sinh viên, {j['matched']} có ảnh "
               f"({j['photos']} lượt ảnh), {j['no_match']} không thấy, {j['no_face']} không nhận ra mặt, "
               f"{j['failed']} lỗi" + ("" if state == "done" else f" – {state}"))


# ---------- Đọc kết quả ----------

def counts() -> dict[str, dict]:
    """MSSV -> {matches, matched_at}."""
    with database.SessionLocal() as db:
        rows = db.execute(select(YbCeremonyMatch.mssv, func.count(), func.max(YbCeremonyMatch.matched_at))
                          .group_by(YbCeremonyMatch.mssv)).all()
    return {m: {"matches": c, "matched_at": at.isoformat(timespec="seconds") if at else None} for m, c, at in rows}


def photos_of(mssv: str) -> list[dict]:
    with database.SessionLocal() as db:
        rows = db.execute(select(YbCeremonyMatch.photo_id, YbCeremonyMatch.score, Photo.rel_path)
                          .join(Photo, Photo.id == YbCeremonyMatch.photo_id)
                          .where(YbCeremonyMatch.mssv == mssv, Photo.status == "done")
                          .order_by(YbCeremonyMatch.score.desc())).all()
    return [{"id": pid, "score": round(score, 3), "name": rel.replace("\\", "/").rsplit("/", 1)[-1]}
            for pid, score, rel in rows]


def media_file(photo_id: int, size: str):
    """Đường dẫn ảnh thu nhỏ (t) hoặc xem trước (p) của một ảnh buổi lễ đã khớp."""
    with database.SessionLocal() as db:
        row = db.execute(select(Photo.event_id, Photo.token).join(YbCeremonyMatch, YbCeremonyMatch.photo_id == Photo.id)
                         .where(Photo.id == photo_id, Photo.status == "done").limit(1)).first()
    if not row:
        return None
    path = settings.media_dir / str(row.event_id) / f"{row.token}_{'p' if size == 'p' else 't'}.jpg"
    return path if path.exists() else None
