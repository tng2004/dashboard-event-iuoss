"""Quét thư mục ảnh của sự kiện: tạo ảnh xem trước, lưu mã khuôn mặt và số BIB vào DB.

Chạy ở tiến trình riêng, độ ưu tiên thấp, mỗi lần 1 ảnh, để không giành tài nguyên với web server.
"""
import ctypes
import hashlib
import logging
import os
import secrets
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from sqlalchemy import delete, select

from . import db as database
from . import face_models, runners, vision
from .config import settings
from .db import Bib, Event, Face, Photo

log = logging.getLogger("indexer")
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def lower_priority():
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass(ctypes.c_void_p(kernel32.GetCurrentProcess()), 0x4000)  # BELOW_NORMAL
    else:
        os.nice(10)


def process_file(path: str, out_dir: str, token: str, bib_pattern: str | None):
    """Xử lý 1 ảnh gốc (chạy được trong tiến trình con)."""
    img = vision.decode(Path(path).read_bytes())
    preview = vision.fit(img, settings.preview_max_side)
    work = vision.fit(img, settings.index_max_side)
    faces = [enc.tobytes() for _box, enc in vision.find_faces(work)]
    bibs = vision.find_bibs(preview, bib_pattern) if bib_pattern else []
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{token}_p.jpg").write_bytes(vision.to_jpeg(preview, 85))
    (out / f"{token}_t.jpg").write_bytes(vision.to_jpeg(vision.fit(img, settings.thumb_max_side), 78))
    return faces, bibs


def scan(root: Path):
    for folder, _dirs, files in os.walk(root):
        for name in files:
            path = Path(folder) / name
            if path.suffix.lower() in EXTENSIONS and not name.startswith("."):
                yield path


def remove_media(event_id: int, token: str):
    for suffix in ("p", "t"):
        (settings.media_dir / str(event_id) / f"{token}_{suffix}.jpg").unlink(missing_ok=True)


def index_event(slug: str, *, jobs: int = 1, retry_errors: bool = False, reindex: bool = False,
                settle_seconds: float = 0):
    """Đồng bộ DB với thư mục ảnh. Trả về thống kê. `reindex` xử lý lại cả ảnh không thay đổi."""
    face_models.require()
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == slug))
        if not event:
            raise SystemExit(f"Không có sự kiện '{slug}'")
        known = {p.path_hash: p for p in db.scalars(select(Photo).where(Photo.event_id == event.id))}
    root = Path(event.source_dir)
    if not root.is_dir():
        # thư mục tạm mất (rút ổ đĩa, mất mạng) thì không được xoá dữ liệu
        raise SystemExit(f"Không thấy thư mục ảnh: {root}")

    todo, seen = [], set()
    for path in scan(root):
        rel = path.relative_to(root).as_posix()
        key = hashlib.sha256(rel.encode("utf-8")).hexdigest()
        seen.add(key)
        stat = path.stat()
        old = known.get(key)
        if old and not reindex and old.file_size == stat.st_size and old.mtime_ns == stat.st_mtime_ns \
                and not (retry_errors and old.status == "error"):
            continue
        if time.time() - stat.st_mtime < settle_seconds:
            continue  # file có thể đang được chép dở
        todo.append((path, rel, key, stat, old))

    stats = {"new": 0, "faces": 0, "bibs": 0, "errors": 0, "removed": 0}
    gone = [p for key, p in known.items() if key not in seen]
    if gone:
        with database.SessionLocal.begin() as db:
            db.execute(delete(Photo).where(Photo.id.in_([p.id for p in gone])))
        for photo in gone:
            remove_media(event.id, photo.token)
        stats["removed"] = len(gone)

    if not todo:
        return stats
    log.info("%s: %d ảnh cần xử lý", slug, len(todo))
    out_dir = str(settings.media_dir / str(event.id))
    pattern = event.bib_pattern if event.bib_enabled else None
    known = runners.known_bibs(event.id) if pattern else set()   # sửa BIB đọc sai theo danh sách VĐV
    pool = ProcessPoolExecutor(max_workers=jobs, initializer=lower_priority) if jobs > 1 else None
    try:
        batch = max(1, jobs * 2)
        for start in range(0, len(todo), batch):
            if shutil.disk_usage(settings.media_dir).free < 2 * 1024**3:
                raise SystemExit("Ổ đĩa còn dưới 2 GB, dừng xử lý ảnh.")
            chunk = [(item, secrets.token_urlsafe(16)) for item in todo[start:start + batch]]
            calls = []
            for (path, *_), token in chunk:
                args = (str(path), out_dir, token, pattern)
                calls.append(pool.submit(process_file, *args).result if pool
                             else lambda a=args: process_file(*a))
            for ((path, rel, key, stat, old), token), call in zip(chunk, calls):
                try:
                    faces, bibs = call()
                    error = None
                except (vision.BadImage, OSError) as exc:
                    faces, bibs, error = [], [], str(exc)
                    log.warning("Lỗi %s: %s", rel, exc)
                bibs = vision.snap_bibs(bibs, known)
                _save(event.id, rel, key, stat, token, old, faces, bibs, error)
                stats["errors" if error else "new"] += 1
                stats["faces"] += len(faces)
                stats["bibs"] += len(bibs)
            done = min(start + batch, len(todo))
            if done % 20 < batch or done == len(todo):
                log.info("%s: %d/%d", slug, done, len(todo))
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
    return stats


def read_bibs_file(path: str, bib_pattern: str):
    """Chỉ đọc lại số BIB của 1 ảnh gốc, giống process_file (chạy được trong tiến trình con)."""
    img = vision.decode(Path(path).read_bytes())
    return vision.find_bibs(vision.fit(img, settings.preview_max_side), bib_pattern)


def reread_bibs(slug: str, *, jobs: int = 1, progress=None) -> dict:
    """Đọc lại số BIB của mọi ảnh đã xử lý (sau khi đổi cách đối chiếu BIB): thay các dòng bibs của từng ảnh,
    không đụng ảnh, khuôn mặt hay token. Ảnh gốc không còn thì bỏ qua."""
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == slug))
        if event is None:
            raise SystemExit(f"Không có sự kiện '{slug}'.")
        if not event.bib_enabled:
            raise SystemExit("Sự kiện này không bật đọc số BIB.")
        photos = db.execute(select(Photo.id, Photo.rel_path).where(Photo.event_id == event.id, Photo.status == "done")
                            .order_by(Photo.id)).all()
    known = runners.known_bibs(event.id)
    root = Path(event.source_dir).resolve()
    stats = {"photos": 0, "bibs": 0, "missing": 0}
    pool = ProcessPoolExecutor(max_workers=jobs, initializer=lower_priority) if jobs > 1 else None
    try:
        todo = []
        for pid, rel in photos:
            path = (root / rel).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                stats["missing"] += 1
                continue
            todo.append((pid, str(path)))
        calls = [(pid, pool.submit(read_bibs_file, path, event.bib_pattern).result if pool
                  else (lambda p=path: read_bibs_file(p, event.bib_pattern))) for pid, path in todo]
        for i, (pid, call) in enumerate(calls, 1):
            try:
                bibs = vision.snap_bibs(call(), known)
            except (vision.BadImage, OSError) as exc:
                log.warning("Lỗi đọc BIB ảnh %s: %s", pid, exc)
                continue
            with database.SessionLocal.begin() as db:
                db.execute(delete(Bib).where(Bib.photo_id == pid))
                db.add_all(Bib(event_id=event.id, photo_id=pid, number=n, confidence=c) for n, c in bibs)
            stats["photos"] += 1
            stats["bibs"] += len(bibs)
            if progress:
                progress(i, len(calls))
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
    return stats


def _save(event_id, rel, key, stat, token, old, faces, bibs, error):
    """Ghi 1 ảnh trong 1 transaction: hoặc đủ ảnh + mặt + BIB, hoặc không có gì."""
    with database.SessionLocal.begin() as db:
        if old:
            db.execute(delete(Photo).where(Photo.id == old.id))
        photo = Photo(event_id=event_id, rel_path=rel, path_hash=key, file_size=stat.st_size,
                      mtime_ns=stat.st_mtime_ns, token=token,
                      status="error" if error else "done", error=error)
        db.add(photo)
        db.flush()
        db.add_all(Face(event_id=event_id, photo_id=photo.id, encoding=enc) for enc in faces)
        db.add_all(Bib(event_id=event_id, photo_id=photo.id, number=n, confidence=c) for n, c in bibs)
    if old:
        remove_media(event_id, old.token)
