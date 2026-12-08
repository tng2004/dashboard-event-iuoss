"""Nhập ảnh giải chạy từ thư mục Google Drive công khai vào thư mục ảnh gốc của sự kiện (dashboard > Ảnh).

Ảnh được tải về <source_dir>/drive-<id thư mục>/... (giữ cấu trúc thư mục con trên Drive), rồi indexer (tiến trình
riêng, `manage.py index <slug> --watch`) xử lý như ảnh chép tay. Chỉ thêm file mới: không ghi đè, không sửa, không xoá
ảnh đã có (file trùng tên khác dung lượng được lưu thành tên khác). Tải dở thì ghi file ẩn ".<tên>.part" (indexer bỏ qua
file bắt đầu bằng dấu chấm) rồi mới đổi tên, nên indexer không bao giờ đọc ảnh chưa tải xong. Chạy lại cùng link thì
bỏ qua ảnh đã có cùng dung lượng, chỉ tải phần còn thiếu.

Mỗi lúc một việc, một luồng trong tiến trình web, trạng thái trong RAM (khởi động lại server là mất trạng thái, ảnh đã
tải vẫn còn). Dùng khoá API `YB_GOOGLE_API_KEY` (chung với nhập ảnh Yearbook).
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path

from .config import settings
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}   # giống indexer.EXTENSIONS
from .yb_jobs import DRIVE_API, FOLDER, _drive_error, _get, folder_id

MAX_DEPTH = 6
# Google tạm chặn (403 trang "Sorry…", 429, rateLimitExceeded) khi tải nhiều liên tục: chờ rồi thử lại đúng ảnh đó,
# hết lượt chờ vẫn bị chặn thì dừng cả việc (chạy lại cùng link sẽ tải tiếp phần còn thiếu).
BLOCK_WAITS = (60, 120, 240, 480, 900)
PAUSE = 1.0   # nghỉ giữa hai ảnh để đỡ bị chặn


class Blocked(Exception):
    pass


class DriveError(Exception):
    """Thông báo hiển thị thẳng cho người dùng."""


_lock = threading.Lock()
_job: dict | None = None
_cancel = threading.Event()


def status() -> dict:
    with _lock:
        return dict(_job, errors=list(_job["errors"][-200:])) if _job else {"state": "idle"}


def cancel() -> bool:
    with _lock:
        running = bool(_job and _job["state"] == "running")
    if running:
        _cancel.set()
    return running


def _update(**kw) -> None:
    with _lock:
        _job.update(kw)


def _safe(name: str) -> str:
    """Tên file/thư mục hợp lệ trên Windows, không thoát ra ngoài thư mục đích."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "")).strip().strip(".")
    return name[:150] or "_"


def start(event_id: int, slug: str, source_dir: str, link: str, username: str) -> dict:
    global _job
    if not settings.yb_google_api_key:
        raise DriveError("Chưa cấu hình YB_GOOGLE_API_KEY trong .env, chưa nhập ảnh từ Drive được.")
    try:
        fid = folder_id(link)
    except Exception:
        raise DriveError("Link thư mục Google Drive không hợp lệ.") from None
    root = Path(source_dir)
    if not root.is_dir():
        raise DriveError(f"Không thấy thư mục ảnh gốc của sự kiện trên máy chủ: {root}")
    with _lock:
        if _job and _job["state"] == "running":
            raise DriveError("Đang có một việc nhập ảnh từ Drive chạy, hãy chờ xong hoặc dừng việc đó.")
        _cancel.clear()
        _job = {"state": "running", "event_id": event_id, "slug": slug, "folder": fid, "by": username,
                "dest": str(root / f"drive-{fid}"), "note": "Đang liệt kê ảnh trên Drive…",
                "started": time.time(), "finished": None,
                "total": 0, "done": 0, "new": 0, "skipped": 0, "failed": 0, "bytes": 0, "errors": []}
    threading.Thread(target=_run, args=(root / f"drive-{fid}", fid, username, slug), daemon=True,
                     name="photo-drive").start()
    return status()


def _run(dest: Path, fid: str, username: str, slug: str) -> None:
    from .admin import log_action   # tránh import vòng
    try:
        _download_all(dest, fid)
        state = "cancelled" if _cancel.is_set() else "done"
    except Exception as exc:
        state = "error"
        _update(note=str(exc) if isinstance(exc, DriveError) else f"Lỗi: {exc}")
    with _lock:
        _job["state"], _job["finished"] = state, time.time()
        j = dict(_job)
    log_action(username, "Nhập ảnh từ Google Drive",
               f"{slug}: thư mục {fid} | mới {j['new']}, đã có {j['skipped']}, lỗi {j['failed']} ({state})")


def _list(fid: str, rel: tuple, out: list, depth: int = 0) -> None:
    token = ""
    while True:
        q = urllib.parse.quote(f"'{fid}' in parents and trashed=false")
        url = (f"{DRIVE_API}?q={q}&pageSize=1000&supportsAllDrives=true&includeItemsFromAllDrives=true"
               f"&fields=nextPageToken,files(id,name,mimeType,size)&key={settings.yb_google_api_key}"
               + (f"&pageToken={token}" if token else ""))
        try:
            data = json.loads(_get(url))
        except urllib.error.HTTPError as exc:
            raise DriveError("Không mở được thư mục Drive: " + _drive_error(exc)
                             + '. Hãy chia sẻ "Bất kỳ ai có đường liên kết".') from None
        for f in data.get("files", []):
            if _cancel.is_set():
                return
            if f["mimeType"] == FOLDER:
                if depth < MAX_DEPTH:
                    _list(f["id"], rel + (_safe(f["name"]),), out, depth + 1)
            elif Path(f["name"]).suffix.lower() in EXTENSIONS:
                out.append({"id": f["id"], "name": _safe(f["name"]), "rel": rel, "size": int(f.get("size") or 0)})
        token = data.get("nextPageToken")
        if not token:
            return


def _target(dest: Path, f: dict) -> Path | None:
    """Nơi lưu ảnh; None nếu đã có đúng ảnh này (cùng tên, cùng dung lượng)."""
    folder = dest.joinpath(*f["rel"])
    path = folder / f["name"]
    if path.exists():
        if f["size"] and path.stat().st_size == f["size"]:
            return None
        stem, ext = os.path.splitext(f["name"])
        path = folder / f"{stem}__{f['id'][:10]}{ext}"   # trùng tên nhưng khác ảnh: không ghi đè
        if path.exists() and (not f["size"] or path.stat().st_size == f["size"]):
            return None
    return path


def _fetch(file_id: str) -> bytes:
    try:
        return _get(f"{DRIVE_API}/{file_id}?alt=media&supportsAllDrives=true&key={settings.yb_google_api_key}",
                    timeout=180)
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read()
        except Exception:
            pass
        if exc.code == 429 or (exc.code == 403 and (b"Sorry" in body or b"automated" in body
                                                    or b"ateLimitExceeded" in body)):
            raise Blocked() from None
        exc.read = lambda body=body: body   # _drive_error đọc lại lý do
        raise DriveError(_drive_error(exc)) from None
    except Exception as exc:
        raise DriveError(_drive_error(exc)) from None


def _download_all(dest: Path, fid: str) -> None:
    files: list = []
    _list(fid, (), files)
    if _cancel.is_set():
        _update(note="Đã dừng khi đang liệt kê ảnh.")
        return
    _update(total=len(files), note=f"Thư mục Drive có {len(files)} ảnh")
    limit = settings.drive_max_photo_mb * 1024 * 1024
    quota_hits = 0
    for f in files:
        if _cancel.is_set():
            break
        label = "/".join(f["rel"] + (f["name"],))
        error = ""
        try:
            if f["size"] > limit:
                raise DriveError(f"lớn hơn {settings.drive_max_photo_mb} MB")
            path = _target(dest, f)
            if path is None:
                with _lock:
                    _job["done"] += 1
                    _job["skipped"] += 1
                continue
            data = None
            for wait in (*BLOCK_WAITS, None):
                try:
                    data = _fetch(f["id"])
                    break
                except Blocked:
                    if wait is None or _cancel.is_set():
                        break
                    _update(note=f"Google tạm chặn vì tải nhiều liên tục, chờ {wait // 60} phút rồi thử lại "
                                 f"(đã tải {_job['new']} ảnh)…")
                    if _cancel.wait(wait):
                        break
            if data is None:
                if _cancel.is_set():
                    break
                _update(note=f"Dừng: Google vẫn chặn tải sau ~{sum(BLOCK_WAITS) // 60} phút chờ. Ảnh đã tải được "
                             "giữ nguyên; chạy lại cùng link sau vài giờ để tải tiếp phần còn thiếu.")
                return
            _update(note=f"Thư mục Drive có {len(files)} ảnh")
            if len(data) > limit:
                raise DriveError(f"lớn hơn {settings.drive_max_photo_mb} MB")
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_name(f".{path.name}.part")
            part.write_bytes(data)
            os.replace(part, path)
            with _lock:
                _job["done"] += 1
                _job["new"] += 1
                _job["bytes"] += len(data)
            quota_hits = 0
            _cancel.wait(PAUSE)
        except Exception as exc:
            error = str(exc) if isinstance(exc, DriveError) else f"lỗi ({exc.__class__.__name__})"
        if error:
            with _lock:
                _job["done"] += 1
                _job["failed"] += 1
                _job["errors"].append(f"{label}: {error}")
            if "hạn mức" in error:
                quota_hits += 1
                if quota_hits >= 10:
                    _update(note="Dừng: Drive chặn vì vượt hạn mức tải, thử lại sau ~24 giờ (ảnh đã tải được giữ nguyên).")
                    return
    _update(note=f"Thư mục Drive có {len(files)} ảnh" + (" — đã dừng" if _cancel.is_set() else " — xong"))
