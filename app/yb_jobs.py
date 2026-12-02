"""Việc chạy nền của dashboard Yearbook: nhập ảnh từ file zip hoặc thư mục Google Drive công khai.

Mỗi lúc chỉ một việc, chạy trong một luồng của tiến trình web; trạng thái trong RAM (khởi động lại server là mất
trạng thái, ảnh đã lưu vẫn còn). MSSV lấy từ tên file, hoặc từ tên thư mục chứa ảnh (ITITIU21001/anh1.jpg).
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import yearbook as yb
from .config import settings

DRIVE_API = "https://www.googleapis.com/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"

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


def _start(kind: str, note: str, username: str, target, *args) -> dict:
    global _job
    with _lock:
        if _job and _job["state"] == "running":
            raise yb.YbError("Đang có một việc nhập ảnh chạy, hãy chờ xong hoặc dừng việc đó.")
        _cancel.clear()
        _job = {"kind": kind, "state": "running", "note": note, "by": username, "started": time.time(),
                "finished": None, "total": 0, "done": 0, "new": 0, "replaced": 0, "skipped": 0, "failed": 0,
                "errors": [], "unknown_mssv": []}
    threading.Thread(target=_run, args=(target, username, *args), daemon=True, name=f"yb-{kind}").start()
    return status()


def _run(target, username, *args):
    from .admin import log_action   # tránh import vòng
    try:
        target(*args)
        state = "cancelled" if _cancel.is_set() else "done"
    except Exception as exc:   # lỗi chung của cả việc (vd. không đọc được zip)
        state = "error"
        _update(note=str(exc) if isinstance(exc, yb.YbError) else f"Lỗi: {exc}")
    with _lock:
        _job["state"], _job["finished"] = state, time.time()
        j = dict(_job)
    log_action(username, f"Yearbook: nhập ảnh ({j['kind']})",
               f"{j['note'][:200]} | mới {j['new']}, thay {j['replaced']}, bỏ qua {j['skipped']}, lỗi {j['failed']}")


def _update(**kw):
    with _lock:
        _job.update(kw)


def _count(result: dict | None = None, error: str = "", name: str = "") -> None:
    with _lock:
        _job["done"] += 1
        if error:
            _job["failed"] += 1
            _job["errors"].append(f"{name}: {error}")
        elif result["status"] == "skip":
            _job["skipped"] += 1
        else:
            _job[result["status"]] += 1


def _ingest(name: str, hint: str, data_fn, forced: str, overwrite: bool, known: dict) -> None:
    try:
        mssv, file_name = yb.name_for_upload(name, forced, hint)
        result = yb.save_photo(mssv, file_name, data_fn(), overwrite=overwrite)
        if mssv not in known:
            with _lock:
                if mssv not in _job["unknown_mssv"]:
                    _job["unknown_mssv"].append(mssv)
        _count(result)
    except yb.YbError as exc:
        _count(error=str(exc), name=name)
    except Exception as exc:
        _count(error=f"lỗi không xác định ({exc.__class__.__name__})", name=name)


# ---------- Zip ----------

def start_zip(path: Path, original_name: str, forced: str, overwrite: bool, username: str) -> dict:
    return _start("zip", f"File {original_name}", username, _zip, path, forced, overwrite)


def _zip(path: Path, forced: str, overwrite: bool) -> None:
    known = yb.refs_map()
    try:
        with zipfile.ZipFile(path) as z:
            entries = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename
                       and not Path(i.filename).name.startswith(".")
                       and Path(i.filename).suffix.lower() in yb.EXTS]
            _update(total=len(entries))
            for info in entries:
                if _cancel.is_set():
                    break
                parts = Path(info.filename).parts
                if info.file_size > settings.yb_max_photo_mb * 1024 * 1024:
                    _count(error=f"lớn hơn {settings.yb_max_photo_mb} MB", name=info.filename)
                    continue
                _ingest(parts[-1], parts[-2] if len(parts) > 1 else "", lambda i=info: z.read(i), forced,
                        overwrite, known)
    except zipfile.BadZipFile:
        raise yb.YbError("File không phải zip hợp lệ.") from None
    finally:
        path.unlink(missing_ok=True)
    _update(note=_job["note"] + (" — đã dừng" if _cancel.is_set() else " — xong"))


# ---------- Google Drive ----------

def folder_id(link: str) -> str:
    s = str(link or "").strip()
    m = re.search(r"/folders/([A-Za-z0-9_-]{10,})", s) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", s):
        return s
    raise yb.YbError("Link thư mục Google Drive không hợp lệ.")


def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "yearbook-dashboard"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _drive_error(exc) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            reason = json.loads(exc.read().decode())["error"]["errors"][0]["reason"]
        except Exception:
            reason = ""
        if reason == "downloadQuotaExceeded":
            return "Drive đã chặn vì vượt hạn mức tải (thường mở lại sau ~24 giờ)"
        if exc.code == 404:
            return "không tìm thấy / chưa chia sẻ công khai"
        return f"Drive trả lỗi {exc.code} {reason}".strip()
    return f"không tải được ({exc.__class__.__name__})"


def _list(fid: str, hint: str, out: list, depth: int = 0) -> None:
    token = ""
    while True:
        q = urllib.parse.quote(f"'{fid}' in parents and trashed=false")
        url = (f"{DRIVE_API}?q={q}&pageSize=1000&supportsAllDrives=true&includeItemsFromAllDrives=true"
               f"&fields=nextPageToken,files(id,name,mimeType,size)&key={settings.yb_google_api_key}"
               + (f"&pageToken={token}" if token else ""))
        try:
            data = json.loads(_get(url))
        except urllib.error.HTTPError as exc:
            raise yb.YbError("Không mở được thư mục Drive: " + _drive_error(exc)
                             + ". Hãy chia sẻ \"Bất kỳ ai có đường liên kết\".") from None
        for f in data.get("files", []):
            if f["mimeType"] == FOLDER and depth < 4:
                _list(f["id"], f["name"], out, depth + 1)
            elif Path(f["name"]).suffix.lower() in yb.EXTS:
                out.append({"id": f["id"], "name": f["name"], "hint": hint, "size": int(f.get("size") or 0)})
        token = data.get("nextPageToken")
        if not token:
            return


def start_drive(link: str, forced: str, overwrite: bool, username: str) -> dict:
    if not settings.yb_google_api_key:
        raise yb.YbError("Chưa cấu hình YB_GOOGLE_API_KEY trong .env của Album, chưa nhập từ Drive được.")
    fid = folder_id(link)
    return _start("drive", f"Thư mục Drive {fid}", username, _drive, fid, forced, overwrite)


def _drive(fid: str, forced: str, overwrite: bool) -> None:
    files: list = []
    _update(note=_job["note"] + " — đang liệt kê ảnh…")
    _list(fid, "", files)
    _update(total=len(files), note=f"Thư mục Drive {fid}: {len(files)} ảnh")
    known = yb.refs_map()
    quota_hits = 0
    for f in files:
        if _cancel.is_set():
            break
        if f["size"] > settings.yb_max_photo_mb * 1024 * 1024:
            _count(error=f"lớn hơn {settings.yb_max_photo_mb} MB", name=f["name"])
            continue

        def download(f=f):
            try:
                return _get(f"{DRIVE_API}/{f['id']}?alt=media&supportsAllDrives=true&key={settings.yb_google_api_key}",
                            timeout=180)
            except Exception as exc:
                raise yb.YbError(_drive_error(exc)) from None

        before = _job["failed"]
        _ingest(f["name"], f["hint"], download, forced, overwrite, known)
        if _job["failed"] > before and "hạn mức" in _job["errors"][-1]:
            quota_hits += 1
            if quota_hits >= 10:
                _update(note=_job["note"] + " — dừng: Drive chặn vì vượt hạn mức tải, thử lại sau ~24 giờ")
                return
        else:
            quota_hits = 0
    _update(note=_job["note"] + (" — đã dừng" if _cancel.is_set() else " — xong"))
