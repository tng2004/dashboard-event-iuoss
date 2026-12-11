"""API dashboard Yearbook (/api/yb), trang /yb-admin. Người dùng mở qua yearbook.iuoss.com/admin: server yearbook
chuyển tiếp request về đây kèm header X-YB-Proxy (main.py chặn mọi request thiếu header đúng).

Dùng chung tài khoản, phiên (X-Admin-Session), vai trò, ma trận quyền và nhật ký với trang quản trị /admin.
Quyền: yb.view (vào dashboard, xem), yb.photos (tải/sửa ảnh), yb.delete (xoá, thùng rác), yb.refs (mã 6 số),
yb.export (xuất CSV), yb.ceremony (bật/tắt tìm ảnh buổi lễ, mở/đóng khối và phiếu khảo sát),
yb.survey (xem/xoá phiếu khảo sát, có email + SĐT), logs (nhật ký), admins (tài khoản & ma trận quyền).
"""
import csv
import io
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import admin, features, permissions
from . import db as database
from . import yb_jobs, yb_match
from . import yearbook as yb
from .config import settings
from .db import AdminLog, AdminUser, Event, Face, Photo, YbCeremonyMatch

router = APIRouter(prefix="/api/yb")
need = admin.need


def perms_of(user: AdminUser) -> set[str]:
    with database.SessionLocal() as db:
        return permissions.permissions_of(db, user)


def _err(exc: yb.YbError):
    raise HTTPException(400, str(exc)) from None


def act(user: AdminUser, action: str, detail: str = "") -> None:
    admin.log_action(user.username, f"Yearbook: {action}", detail)


# ---------- Đăng nhập ----------

def can_enter(perms: set[str]) -> bool:
    return "yb.view" in perms or "admins" in perms


@router.post("/login")
def login(body: admin.AdminLogin, request: Request):
    user = admin.authenticate(body.username, body.password, request)
    if not can_enter(perms_of(user)):
        raise HTTPException(403, "Tài khoản chưa được cấp quyền vào dashboard Yearbook.")
    act(user, "đăng nhập", admin._ip(request))
    session = request.app.state.admin_sessions.put({"admin_id": user.id})
    return {"session": session, "admin": admin.admin_json(user)}


@router.post("/logout")
def logout(request: Request, x_admin_session: str = Header("", max_length=64)):
    request.app.state.admin_sessions.pop(x_admin_session)
    return {"ok": True}


@router.get("/me")
def me(user: AdminUser = Depends(admin.get_admin)):
    data = admin.admin_json(user)
    if not can_enter(set(data["permissions"])):
        raise HTTPException(403, "Tài khoản chưa được cấp quyền vào dashboard Yearbook.")
    return data


# ---------- Tổng quan ----------

def _ceremony_brief() -> dict | None:
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == settings.yb_event))
        if not event:
            return None
        done = db.scalar(select(func.count(Photo.id)).where(Photo.event_id == event.id, Photo.status == "done"))
        errors = db.scalar(select(func.count(Photo.id)).where(Photo.event_id == event.id, Photo.status == "error"))
        faces = db.scalar(select(func.count(Face.id)).where(Face.event_id == event.id))
        last = db.scalar(select(func.max(Photo.created_at)).where(Photo.event_id == event.id))
    return {"slug": event.slug, "name": event.name, "is_active": event.is_active, "source_dir": event.source_dir,
            "allow_original": event.allow_original, "photos": done, "errors": errors, "faces": faces,
            "last_photo_at": yb._iso(last), "search_on": features.load(event.id)["photos"]}


@router.get("/overview", dependencies=[Depends(need("yb.view"))])
def overview():
    summary, refs = yb.photo_summary(), yb.refs_map()
    looks, dls = yb.activity_summary()
    owners = set(summary)
    sv = [m for m in owners if yb.level_of(m) == "sv"]
    return {
        "photos": sum(v["photos"] for v in summary.values()), "owners": len(owners),
        "svOwners": len(sv), "chOwners": len(owners) - len(sv),
        "svPhotos": sum(summary[m]["photos"] for m in sv),
        "students": len(refs), "codes": sum(len(e["codes"]) for e in refs.values()),
        "studentsWithPhotos": len(owners & set(refs)), "studentsMissingPhotos": len(set(refs) - owners),
        "photosWithoutCodes": len(owners - set(refs)),
        "viewed": len(set(looks) & owners), "downloadedOwners": len(set(dls) & owners),
        "disk": yb.disk_usage(), **yb.window_counts(),
        "ceremony": _ceremony_brief(), "job": yb_jobs.status(),
    }


# ---------- Sinh viên ----------

FILTERS = Literal["all", "has", "missing", "nocode", "notviewed", "downloaded"]


def _students(show_codes: bool) -> list[dict]:
    summary, refs = yb.photo_summary(), yb.refs_map()
    looks, dls = yb.activity_summary()
    out = []
    for mssv in sorted(set(summary) | set(refs)):
        e, s = refs.get(mssv, {}), summary.get(mssv, {})
        row = {"mssv": mssv, "name": e.get("name", ""), "level": yb.level_of(mssv),
               "photos": s.get("photos", 0), "last_upload": s.get("last_upload"),
               "has_code": bool(e.get("codes")), **looks.get(mssv, {"lookups": 0, "last_lookup": None}),
               **dls.get(mssv, {"downloads": 0, "last_download": None})}
        if show_codes:
            row["codes"] = e.get("codes", [])
        out.append(row)
    return out


def _filter(rows: list[dict], q: str, flt: str, level: str) -> list[dict]:
    q = q.strip().lower()
    if q:
        qm = yb.norm_mssv(q)
        rows = [r for r in rows if (qm and qm in r["mssv"]) or q in r["name"].lower()]
    if level in ("sv", "ch"):
        rows = [r for r in rows if r["level"] == level]
    pick = {
        "has": lambda r: r["photos"] > 0, "missing": lambda r: r["photos"] == 0,
        "nocode": lambda r: r["photos"] > 0 and not r["has_code"],
        "notviewed": lambda r: r["photos"] > 0 and r["has_code"] and not r["lookups"],
        "downloaded": lambda r: r["downloads"] > 0,
    }.get(flt)
    return [r for r in rows if pick(r)] if pick else rows


@router.get("/students")
def students(q: str = "", filter: FILTERS = "all", level: str = "", page: int = 1, size: int = 50,
             user: AdminUser = Depends(need("yb.view"))):
    rows = _filter(_students("yb.refs" in perms_of(user)), q[:100], filter, level)
    size, page = max(10, min(size, 200)), max(1, page)
    return {"total": len(rows), "page": page, "pages": max(1, -(-len(rows) // size)),
            "results": rows[(page - 1) * size: page * size]}


@router.get("/students/{mssv}")
def student(mssv: str, user: AdminUser = Depends(need("yb.view"))):
    try:
        mssv = yb.check_mssv(mssv)
    except yb.YbError as exc:
        _err(exc)
    e = yb.refs_map().get(mssv, {"name": "", "codes": []})
    act_ = yb.recent_activity(mssv, limit=50)
    data = {"mssv": mssv, "name": e["name"], "level": yb.level_of(mssv), "in_list": mssv in yb.refs_map(),
            "has_code": bool(e["codes"]), "photos": yb.photos_of(mssv), **act_}
    if "yb.refs" in perms_of(user):
        data["codes"] = e["codes"]
    return data


@router.get("/students.csv")
def students_csv(q: str = "", filter: FILTERS = "all", level: str = "", user: AdminUser = Depends(need("yb.export"))):
    codes = "yb.refs" in perms_of(user)
    rows = _filter(_students(codes), q[:100], filter, level)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["MSSV", "Họ tên", "Bậc", "Số ảnh", "Có mã 6 số"] + (["Mã 6 số"] if codes else [])
               + ["Lượt tra cứu", "Tra cứu gần nhất", "Lượt tải", "Tải gần nhất"])
    for r in rows:
        w.writerow([r["mssv"], r["name"], "Cao học" if r["level"] == "ch" else "Đại học", r["photos"],
                    "có" if r["has_code"] else "không"] + ([" ".join(r["codes"])] if codes else [])
                   + [r["lookups"], r["last_lookup"] or "", r["downloads"], r["last_download"] or ""])
    act(user, "xuất CSV sinh viên", f"{len(rows)} dòng, lọc {filter}" + (", có mã 6 số" if codes else ""))
    return _csv(buf, "yearbook-sinh-vien")


def _csv(buf: io.StringIO, prefix: str) -> Response:
    name = f"{prefix}-{datetime.now():%Y%m%d-%H%M}.csv"
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------- Ảnh ----------

@router.get("/photos", dependencies=[Depends(need("yb.view"))])
def list_photos(q: str = "", page: int = 1):
    return yb.search_photos(q.strip()[:60], max(1, page))


def _photo_or_404(photo_id: int) -> dict:
    try:
        return yb.get_photo(photo_id)
    except yb.YbError:
        raise HTTPException(404, "Không tìm thấy ảnh.") from None


@router.get("/photos/{photo_id}/thumb", dependencies=[Depends(need("yb.view"))])
def thumb(photo_id: int, w: int = 480):
    p = _photo_or_404(photo_id)
    try:
        f = yb.resized(photo_id, p["mssv"], p["file_name"], 1200 if w > 480 else 480)
    except (OSError, yb.YbError):
        raise HTTPException(404, "Không đọc được file ảnh.") from None
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@router.get("/photos/{photo_id}/original")
def original(photo_id: int, user: AdminUser = Depends(need("yb.view"))):
    p = _photo_or_404(photo_id)
    path = yb.original_path(p["mssv"], p["file_name"])
    if not path.exists():
        raise HTTPException(404, "File ảnh không còn trên ổ đĩa.")
    name = p["file_name"] if p["file_name"].upper().startswith(p["mssv"]) else f"{p['mssv']}_{p['file_name']}"
    return FileResponse(path, filename=name, headers={"Cache-Control": "private, no-store"})


@router.post("/photos")
async def upload_photos(files: list[UploadFile] = File(...), mssv: str = Form(""), overwrite: bool = Form(False),
                        user: AdminUser = Depends(need("yb.photos"))):
    if len(files) > 200:
        raise HTTPException(400, "Mỗi lần tối đa 200 ảnh; nhiều hơn hãy nén zip.")
    known = yb.refs_map()
    results = []
    for f in files:
        name = f.filename or "anh.jpg"
        try:
            target, file_name = yb.name_for_upload(name, mssv)
            data = await f.read()
            r = await run_in_threadpool(yb.save_photo, target, file_name, data, overwrite)
            r["file"], r["known"] = name, target in known
        except yb.YbError as exc:
            r = {"file": name, "status": "error", "reason": str(exc)}
        results.append(r)
    count = {k: sum(1 for r in results if r["status"] == k) for k in ("new", "replaced", "skip", "error")}
    owners = sorted({r["mssv"] for r in results if r.get("mssv") and r["status"] in ("new", "replaced")})
    act(user, "tải ảnh lên", f"mới {count['new']}, thay {count['replaced']}, bỏ qua {count['skip']}, "
        f"lỗi {count['error']} — {', '.join(owners[:20])}{'…' if len(owners) > 20 else ''}")
    return {"count": count, "results": results}


@router.post("/photos/{photo_id}/replace")
async def replace(photo_id: int, file: UploadFile = File(...), user: AdminUser = Depends(need("yb.photos"))):
    data = await file.read()
    try:
        r = await run_in_threadpool(yb.replace_photo, photo_id, data)
    except yb.YbError as exc:
        _err(exc)
    act(user, "thay ảnh", f"{r['mssv']}/{r['name']} bằng file {file.filename}")
    return r


class MoveBody(BaseModel):
    mssv: str | None = Field(None, max_length=20)
    name: str | None = Field(None, max_length=200)


@router.patch("/photos/{photo_id}")
def move(photo_id: int, body: MoveBody, user: AdminUser = Depends(need("yb.photos"))):
    try:
        r = yb.move_photo(photo_id, body.mssv or None, body.name or None)
    except yb.YbError as exc:
        _err(exc)
    if r["changed"]:
        act(user, "đổi tên / chuyển ảnh", f"{r['from']} → {r['mssv']}/{r['name']}")
    return r


@router.delete("/photos/{photo_id}")
def remove(photo_id: int, user: AdminUser = Depends(need("yb.delete"))):
    try:
        r = yb.trash_photo(photo_id, user.username)
    except yb.YbError as exc:
        _err(exc)
    act(user, "xoá ảnh (vào thùng rác)", f"{r['mssv']}/{r['name']}")
    return r


class BulkBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    mssv: str | None = Field(None, max_length=20)


@router.post("/photos/bulk-delete")
def bulk_delete(body: BulkBody, user: AdminUser = Depends(need("yb.delete"))):
    done, errors = [], []
    for pid in body.ids:
        try:
            r = yb.trash_photo(pid, user.username)
            done.append(f"{r['mssv']}/{r['name']}")
        except yb.YbError as exc:
            errors.append(f"#{pid}: {exc}")
    act(user, "xoá nhiều ảnh (vào thùng rác)", f"{len(done)} ảnh: {', '.join(done[:30])}")
    return {"done": len(done), "errors": errors}


@router.post("/photos/bulk-move")
def bulk_move(body: BulkBody, user: AdminUser = Depends(need("yb.photos"))):
    if not body.mssv:
        raise HTTPException(400, "Hãy nhập MSSV đích.")
    done, errors = [], []
    for pid in body.ids:
        try:
            r = yb.move_photo(pid, body.mssv, None)
            done.append(f"{r.get('from', '')} → {r['mssv']}/{r['name']}")
        except yb.YbError as exc:
            errors.append(f"#{pid}: {exc}")
    act(user, "chuyển nhiều ảnh", f"{len(done)} ảnh sang {yb.norm_mssv(body.mssv)}")
    return {"done": len(done), "errors": errors}


@router.post("/photos/{photo_id}/forget")
def forget(photo_id: int, user: AdminUser = Depends(need("yb.delete"))):
    p = _photo_or_404(photo_id)
    try:
        yb.forget_missing(photo_id)
    except yb.YbError as exc:
        _err(exc)
    act(user, "bỏ ảnh mất file khỏi danh sách", f"{p['mssv']}/{p['file_name']}")
    return {"ok": True}


@router.get("/integrity", dependencies=[Depends(need("yb.view"))])
def integrity():
    return yb.orphan_check()


class ExtraBody(BaseModel):
    mssv: str = Field(max_length=20)
    name: str = Field(max_length=255)


@router.post("/integrity/register")
def register(body: ExtraBody, user: AdminUser = Depends(need("yb.photos"))):
    try:
        r = yb.register_extra(body.mssv, body.name)
    except yb.YbError as exc:
        _err(exc)
    act(user, "đưa file có sẵn vào danh sách ảnh", f"{r['mssv']}/{r['name']}")
    return r


# ---------- Nhập hàng loạt (zip, Google Drive) ----------

@router.post("/import/zip")
async def import_zip(file: UploadFile = File(...), mssv: str = Form(""), overwrite: bool = Form(False),
                     user: AdminUser = Depends(need("yb.photos"))):
    if mssv:
        try:
            mssv = yb.check_mssv(mssv)
        except yb.YbError as exc:
            _err(exc)
    tmp = Path(tempfile.mkstemp(prefix="yb-zip-", suffix=".zip")[1])
    with tmp.open("wb") as out:
        await run_in_threadpool(shutil.copyfileobj, file.file, out, 4 * 1024 * 1024)
    try:
        return yb_jobs.start_zip(tmp, file.filename or "ảnh.zip", mssv, overwrite, user.username)
    except yb.YbError as exc:
        tmp.unlink(missing_ok=True)
        _err(exc)


class DriveBody(BaseModel):
    link: str = Field(max_length=500)
    mssv: str = Field("", max_length=20)
    overwrite: bool = False


@router.post("/import/drive")
def import_drive(body: DriveBody, user: AdminUser = Depends(need("yb.photos"))):
    try:
        mssv = yb.check_mssv(body.mssv) if body.mssv else ""
        return yb_jobs.start_drive(body.link, mssv, body.overwrite, user.username)
    except yb.YbError as exc:
        _err(exc)


@router.get("/import/status", dependencies=[Depends(need("yb.view"))])
def import_status():
    return yb_jobs.status()


@router.post("/import/cancel")
def import_cancel(user: AdminUser = Depends(need("yb.photos"))):
    if yb_jobs.cancel():
        act(user, "dừng việc nhập ảnh")
    return yb_jobs.status()


# ---------- Thùng rác ----------

@router.get("/trash", dependencies=[Depends(need("yb.delete"))])
def trash():
    return yb.list_trash()


@router.get("/trash/{trash_id}/file", dependencies=[Depends(need("yb.delete"))])
def trash_file(trash_id: int):
    try:
        row, path = yb.trash_path(trash_id)
    except yb.YbError:
        raise HTTPException(404, "Không tìm thấy ảnh.") from None
    if not path.exists():
        raise HTTPException(404, "File không còn trên ổ đĩa.")
    return FileResponse(path, filename=row["file_name"], headers={"Cache-Control": "private, no-store"})


@router.post("/trash/{trash_id}/restore")
def trash_restore(trash_id: int, user: AdminUser = Depends(need("yb.delete"))):
    try:
        r = yb.restore_photo(trash_id)
    except yb.YbError as exc:
        _err(exc)
    act(user, "khôi phục ảnh", f"{r['mssv']}/{r['name']}")
    return r


@router.delete("/trash/{trash_id}")
def trash_purge_one(trash_id: int, user: AdminUser = Depends(need("yb.delete"))):
    try:
        row, _ = yb.trash_path(trash_id)
    except yb.YbError as exc:
        _err(exc)
    yb.purge_trash(trash_id)
    act(user, "xoá hẳn ảnh trong thùng rác", f"{row['mssv']}/{row['file_name']}")
    return {"ok": True}


class PurgeBody(BaseModel):
    older_than_days: int | None = Field(None, ge=0, le=3650)


@router.post("/trash/purge")
def trash_purge(body: PurgeBody, user: AdminUser = Depends(need("yb.delete"))):
    n = yb.purge_trash(older_than_days=body.older_than_days)
    act(user, "dọn thùng rác", f"xoá hẳn {n} ảnh" + (f" cũ hơn {body.older_than_days} ngày"
                                                     if body.older_than_days is not None else ""))
    return {"purged": n}


# ---------- Danh sách & mã 6 số ----------

@router.get("/refs", dependencies=[Depends(need("yb.refs"))])
def refs(q: str = ""):
    summary = yb.photo_summary()
    rows = [{"mssv": m, "name": e["name"], "codes": e["codes"], "photos": summary.get(m, {}).get("photos", 0)}
            for m, e in yb.refs_map().items()]
    q = q.strip().lower()
    if q:
        rows = [r for r in rows if q.upper() in r["mssv"] or q in r["name"].lower() or q in r["codes"]]
    return {"total": len(rows), "results": rows}


class RefBody(BaseModel):
    name: str = Field("", max_length=200)
    codes: list[str] = Field(default_factory=list, max_length=10)


def _check_codes(codes: list[str]) -> list[str]:
    out = []
    for c in codes:
        c = "".join(c.split())
        if not c:
            continue
        if not (len(c) == 6 and c.isdigit()):
            raise HTTPException(400, f"Mã '{c}' không phải 6 chữ số.")
        if c not in out:
            out.append(c)
    return out


@router.put("/refs/{mssv}")
def save_ref(mssv: str, body: RefBody, user: AdminUser = Depends(need("yb.refs"))):
    try:
        mssv = yb.check_mssv(mssv)
    except yb.YbError as exc:
        _err(exc)
    codes = _check_codes(body.codes)
    data = yb.refs_map()
    used = {c for m, e in data.items() if m != mssv for c in e["codes"]}
    clash = [c for c in codes if c in used]
    if clash:
        raise HTTPException(409, f"Mã {', '.join(clash)} đang thuộc sinh viên khác.")
    if not codes:
        codes = [yb.new_code(used)]
    before = data.get(mssv)
    data[mssv] = {"name": body.name.strip(), "codes": codes}
    yb.save_refs(yb.rows_from_map(data))
    if before:
        changes = []
        if before["name"] != data[mssv]["name"]:
            changes.append(f"tên '{before['name']}' → '{data[mssv]['name']}'")
        if before["codes"] != codes:
            changes.append("đổi mã 6 số")
        act(user, "sửa sinh viên", f"{mssv}: {', '.join(changes) or 'không đổi'}")
    else:
        act(user, "thêm sinh viên", f"{mssv} {data[mssv]['name']}")
    return {"mssv": mssv, **data[mssv]}


@router.delete("/refs/{mssv}")
def delete_ref(mssv: str, user: AdminUser = Depends(need("yb.refs"))):
    mssv = yb.norm_mssv(mssv)
    data = yb.refs_map()
    if mssv not in data:
        raise HTTPException(404, "MSSV không có trong danh sách.")
    gone = data.pop(mssv)
    yb.save_refs(yb.rows_from_map(data))
    act(user, "xoá sinh viên khỏi danh sách mã", f"{mssv} {gone['name']} (ảnh giữ nguyên)")
    return {"ok": True}


class GenerateBody(BaseModel):
    mssv: list[str] = Field(default_factory=list, max_length=5000)
    missing: bool = False   # tạo mã cho mọi MSSV có ảnh mà chưa có mã


@router.post("/refs/generate")
def generate(body: GenerateBody, user: AdminUser = Depends(need("yb.refs"))):
    data = yb.refs_map()
    used = {c for e in data.values() for c in e["codes"]}
    targets = [yb.norm_mssv(m) for m in body.mssv]
    if body.missing:
        targets += [m for m in yb.photo_summary() if m not in data or not data[m]["codes"]]
    made = []
    for m in dict.fromkeys(targets):
        if not yb.MSSV_RE.fullmatch(m):
            continue
        e = data.setdefault(m, {"name": "", "codes": []})
        if not e["codes"]:
            e["codes"].append(yb.new_code(used))
            made.append(m)
    if made:
        yb.save_refs(yb.rows_from_map(data))
    act(user, "tạo mã 6 số", f"{len(made)} MSSV: {', '.join(made[:30])}{'…' if len(made) > 30 else ''}")
    return {"created": len(made), "mssv": made}


@router.post("/refs/import")
async def import_refs(file: UploadFile = File(...), mode: Literal["merge", "replace"] = Form("merge"),
                      dry_run: bool = Form(True), user: AdminUser = Depends(need("yb.refs"))):
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(400, "File danh sách quá lớn (tối đa 5 MB).")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1258", errors="replace")
    rows, problems = yb.parse_import(text)
    if not rows:
        raise HTTPException(400, "Không đọc được dòng nào. Cột cần có: Họ tên, MSSV, Mã 6 số (mã có thể để trống).")
    current = yb.refs_map()
    data: dict[str, dict] = {} if mode == "replace" else {m: {"name": e["name"], "codes": list(e["codes"])}
                                                           for m, e in current.items()}
    used = {c for e in data.values() for c in e["codes"]}
    added = updated = new_codes = 0
    owner = {c: m for m, e in data.items() for c in e["codes"]}
    for name, mssv, code in rows:
        e = data.get(mssv)
        if e is None:
            e = data[mssv] = {"name": name, "codes": []}
            added += 1
        elif name and e["name"] != name:
            e["name"] = name
            updated += 1
        if code:
            if owner.get(code, mssv) != mssv:
                problems.append(f"Mã {code} của {mssv} đang thuộc {owner[code]}, bỏ qua")
                continue
            if code not in e["codes"]:
                e["codes"].append(code)
                used.add(code)
                owner[code] = mssv
    for e in data.values():
        if not e["codes"]:
            e["codes"].append(yb.new_code(used))
            new_codes += 1
    removed = len(set(current) - set(data))
    summary = {"rows": len(rows), "added": added, "updated": updated, "new_codes": new_codes,
               "removed": removed, "total_after": len(data), "problems": problems[:200], "mode": mode,
               "dry_run": dry_run}
    if not dry_run:
        yb.save_refs(yb.rows_from_map(data))
        act(user, "nhập danh sách mã 6 số", f"{file.filename}: {mode}, thêm {added}, sửa tên {updated}, "
            f"tạo mã {new_codes}, bỏ {removed}")
    return summary


@router.get("/refs.csv")
def refs_csv(user: AdminUser = Depends(need("yb.refs"))):
    if "yb.export" not in perms_of(user):
        raise HTTPException(403, 'Tài khoản của bạn không có quyền "Xuất CSV".')
    summary = yb.photo_summary()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Họ tên", "MSSV", "Mã 6 số", "Số ảnh"])
    rows = yb.load_refs()
    for name, mssv, code in rows:
        w.writerow([name, mssv, code, summary.get(mssv, {}).get("photos", 0)])
    act(user, "xuất CSV mã 6 số", f"{len(rows)} dòng")
    return _csv(buf, "yearbook-ma-6-so")


# ---------- Ảnh buổi lễ (sự kiện Album) ----------

@router.get("/ceremony", dependencies=[Depends(need("yb.view"))])
def ceremony():
    brief = _ceremony_brief()
    counts = yb.window_counts()
    errors = []
    if brief:
        with database.SessionLocal() as db:
            event_id = db.scalar(select(Event.id).where(Event.slug == settings.yb_event))
            errors = [{"path": p.rel_path, "error": p.error} for p in db.scalars(
                select(Photo).where(Photo.event_id == event_id, Photo.status == "error").limit(200))]
    return {"event": brief, "errors": errors, "survey": {"tickets": counts["surveyTickets"],
                                                         "done": counts["surveyDone"]}}


class SearchToggle(BaseModel):
    on: bool


@router.put("/ceremony/search")
def ceremony_search(body: SearchToggle, user: AdminUser = Depends(need("yb.ceremony"))):
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == settings.yb_event))
    if not event:
        raise HTTPException(404, f"Chưa có sự kiện {settings.yb_event} trong Album.")
    features.save(event.id, {"photos": body.on})
    features.CACHE.clear()
    act(user, "bật tìm ảnh buổi lễ" if body.on else "tắt tìm ảnh buổi lễ", event.slug)
    return _ceremony_brief()


# ---------- Phiếu khảo sát buổi lễ (yearbook src/grad.js) ----------

class GradSettings(BaseModel):
    open: bool | None = None
    required: bool | None = None
    accepting: bool | None = None


@router.get("/survey", dependencies=[Depends(need("yb.view"))])
def survey():
    return {"settings": yb.grad_settings(), "stats": yb.survey_stats()}


@router.put("/survey/settings")
def survey_settings(body: GradSettings, user: AdminUser = Depends(need("yb.ceremony"))):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(400, "Không có thay đổi.")
    out = yb.save_grad_settings(changes, user.username)
    names = {"open": ("mở khối Ảnh buổi lễ", "đóng khối Ảnh buổi lễ"),
             "required": ("bắt buộc khảo sát trước khi tìm ảnh", "bỏ bắt buộc khảo sát"),
             "accepting": ("mở nhận phiếu khảo sát", "ngừng nhận phiếu khảo sát")}
    for key, value in changes.items():
        act(user, names[key][0 if value else 1])
    return out


SurveyFilter = Literal["", "co", "chua"]


@router.get("/survey/responses", dependencies=[Depends(need("yb.survey"))])
def survey_responses(q: str = "", viec_lam: SurveyFilter = "", page: int = 1, size: int = 100):
    rows = yb.survey_rows(q[:80], viec_lam)
    size = max(10, min(size, 500))
    page = max(1, page)
    items = [{k: r[k] for k in ("mssv", "ho_ten", "email", "phone", "viec_lam", "created_at", "updated_at")}
             for r in rows[(page - 1) * size: page * size]]
    return {"total": len(rows), "page": page, "size": size, "items": items}


@router.get("/survey/responses/{mssv}", dependencies=[Depends(need("yb.survey"))])
def survey_response(mssv: str):
    row = yb.survey_get(mssv)
    if not row:
        raise HTTPException(404, "Không có phiếu của MSSV này.")
    return {"row": row, "labels": dict(zip(yb.SURVEY_COLS, yb.SURVEY_LABELS))}


class SurveyDelete(BaseModel):
    reset_ticket: bool = True


@router.post("/survey/responses/{mssv}/delete")
def survey_response_delete(mssv: str, body: SurveyDelete, user: AdminUser = Depends(need("yb.survey"))):
    if not yb.survey_delete(mssv, body.reset_ticket):
        raise HTTPException(404, "Không có phiếu của MSSV này.")
    act(user, "xoá phiếu khảo sát" + (", bắt làm lại" if body.reset_ticket else ""), yb.norm_mssv(mssv))
    return {"ok": True}


def _cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text   # chặn công thức khi mở bằng Excel


@router.get("/survey.csv")
def survey_csv(q: str = "", viec_lam: SurveyFilter = "", user: AdminUser = Depends(need("yb.survey"))):
    if "yb.export" not in perms_of(user):
        raise HTTPException(403, "Cần quyền xuất CSV (yb.export).")
    rows = yb.survey_rows(q[:80], viec_lam)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(yb.SURVEY_LABELS + ["Nộp lúc", "Sửa lúc"])
    for r in reversed(rows):
        w.writerow([_cell(r[c]) for c in yb.SURVEY_COLS] + [r["created_at"] or "", r["updated_at"] or ""])
    act(user, "xuất CSV phiếu khảo sát", f"{len(rows)} phiếu")
    return _csv(buf, "yearbook-khao-sat")


# ---------- Khớp ảnh kỷ yếu với ảnh buổi lễ (app/yb_match.py) ----------

MatchFilter = Literal["all", "matched", "none"]


def _match_rows(q: str, status: MatchFilter) -> tuple[list[dict], dict]:
    summary, refs, found = yb.photo_summary(), yb.refs_map(), yb_match.counts()
    rows = []
    for mssv, info in summary.items():   # sinh viên có ảnh kỷ yếu
        hit = found.get(mssv, {})
        rows.append({"mssv": mssv, "name": refs.get(mssv, {}).get("name", ""), "yb_photos": info["photos"],
                     "matches": hit.get("matches", 0), "matched_at": hit.get("matched_at")})
    stats = {"students": len(rows), "matched": sum(1 for r in rows if r["matches"]),
             "photos": sum(r["matches"] for r in rows)}
    with database.SessionLocal() as db:   # số ảnh buổi lễ khác nhau đã khớp được ít nhất một sinh viên
        stats["ceremony_photos"] = db.scalar(select(func.count(func.distinct(YbCeremonyMatch.photo_id)))) or 0
    stats["none"] = stats["students"] - stats["matched"]
    needle = yb.norm_mssv(q) if q.strip() else ""
    text = q.strip().lower()
    if text:
        rows = [r for r in rows if needle in r["mssv"] or text in r["name"].lower()]
    if status == "matched":
        rows = [r for r in rows if r["matches"]]
    elif status == "none":
        rows = [r for r in rows if not r["matches"]]
    rows.sort(key=lambda r: (-r["matches"], r["mssv"]))
    return rows, stats


@router.get("/ceremony/matches", dependencies=[Depends(need("yb.view"))])
def ceremony_matches(q: str = "", status: MatchFilter = "all", page: int = 1, size: int = 100):
    rows, stats = _match_rows(q[:60], status)
    size = max(10, min(size, 500))
    page = max(1, page)
    return {"stats": stats, "job": yb_match.status(), "total": len(rows), "page": page, "size": size,
            "items": rows[(page - 1) * size: page * size]}


@router.get("/ceremony/matches.csv")
def ceremony_matches_csv(q: str = "", status: MatchFilter = "all", user: AdminUser = Depends(need("yb.export"))):
    rows, _ = _match_rows(q[:60], status)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["MSSV", "Họ tên", "Ảnh kỷ yếu", "Ảnh buổi lễ khớp", "Quét lúc", "File ảnh buổi lễ"])
    for r in rows:
        files = " | ".join(x["name"] for x in yb_match.photos_of(r["mssv"])) if r["matches"] else ""
        w.writerow([r["mssv"], r["name"], r["yb_photos"], r["matches"], r["matched_at"] or "", files])
    act(user, "xuất CSV khớp ảnh buổi lễ", f"{len(rows)} sinh viên")
    return _csv(buf, "yearbook-anh-buoi-le")


@router.get("/ceremony/matches/{mssv}", dependencies=[Depends(need("yb.view"))])
def ceremony_matches_of(mssv: str):
    mssv = yb.norm_mssv(mssv)
    return {"mssv": mssv, "name": yb.refs_map().get(mssv, {}).get("name", ""), "photos": yb_match.photos_of(mssv)}


@router.get("/ceremony/matched-photo/{photo_id}", dependencies=[Depends(need("yb.view"))])
def ceremony_matched_photo(photo_id: int, size: Literal["t", "p"] = "t"):
    path = yb_match.media_file(photo_id, size)
    if path is None:
        raise HTTPException(404, "Không tìm thấy ảnh.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


class MatchStart(BaseModel):
    mssv: list[str] = Field(default_factory=list, max_length=2000)


@router.post("/ceremony/matches/run")
def ceremony_matches_run(body: MatchStart, request: Request, user: AdminUser = Depends(need("yb.ceremony"))):
    state = request.app.state
    try:
        job = yb_match.start(state.pool, state.index, user.username, body.mssv or None)
    except (yb_match.MatchError, yb.YbError) as exc:
        raise HTTPException(409 if "Đang có" in str(exc) else 400, str(exc)) from None
    act(user, "bắt đầu khớp ảnh kỷ yếu với ảnh buổi lễ", f"{job['total']} sinh viên ({job['scope']})")
    return job


@router.post("/ceremony/matches/cancel")
def ceremony_matches_cancel(user: AdminUser = Depends(need("yb.ceremony"))):
    if yb_match.cancel():
        act(user, "dừng khớp ảnh kỷ yếu với ảnh buổi lễ")
    return yb_match.status()


# ---------- Hoạt động, nhật ký ----------

@router.get("/activity", dependencies=[Depends(need("yb.view"))])
def activity(mssv: str = ""):
    return yb.recent_activity(yb.norm_mssv(mssv)[:20], limit=300)


ACCOUNT_ACTIONS = ("Tạo tài khoản admin", "Sửa tài khoản admin", "Tạo vai trò", "Sửa vai trò", "Xoá vai trò")
YB_LOG = AdminLog.action.like("Yearbook%") | AdminLog.action.in_(ACCOUNT_ACTIONS)


def _yb_logs(username: str, q: str, since: str, until: str):
    """Nhật ký của dashboard Yearbook, kèm thao tác tài khoản/vai trò (dùng chung với /admin)."""
    return admin._log_query(username[:64], q[:100], since[:10], until[:10]).where(YB_LOG)


@router.get("/logs", dependencies=[Depends(need("logs"))])
def logs(username: str = "", q: str = "", since: str = "", until: str = "", page: int = 1, limit: int = 100):
    limit, page = max(1, min(limit, 500)), max(1, min(page, 10000))
    stmt = _yb_logs(username, q, since, until)
    with database.SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.order_by(AdminLog.id.desc()).offset((page - 1) * limit).limit(limit)).all()
        users = db.scalars(select(AdminLog.username).where(YB_LOG)
                           .distinct().order_by(AdminLog.username)).all()
    return {"total": total, "page": page, "pages": max(1, -(-total // limit)),
            "results": [admin._log_row(r) for r in rows], "usernames": users}


@router.get("/logs.csv")
def logs_csv(username: str = "", q: str = "", since: str = "", until: str = "",
             user: AdminUser = Depends(need("logs"))):
    with database.SessionLocal() as db:
        rows = db.scalars(_yb_logs(username, q, since, until).order_by(AdminLog.id.desc()).limit(50000)).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Thời gian", "Tài khoản", "Thao tác", "Chi tiết"])
    for r in rows:
        w.writerow([r.created_at.strftime("%Y-%m-%d %H:%M:%S"), r.username, r.action, r.detail])
    act(user, "xuất nhật ký", f"{len(rows)} dòng")
    return _csv(buf, "yearbook-nhat-ky")


# ---------- Tài khoản, vai trò & ma trận quyền (dùng chung với /admin) ----------

_admins = need("admins")
router.add_api_route("/admins", admin.list_admins, methods=["GET"], dependencies=[Depends(_admins)])
router.add_api_route("/admins", admin.create_admin, methods=["POST"], dependencies=[Depends(_admins)])
router.add_api_route("/admins/{admin_id}", admin.edit_admin, methods=["PATCH"])   # tự đổi mật khẩu: không cần quyền
router.add_api_route("/roles", admin.list_roles, methods=["GET"], dependencies=[Depends(_admins)])
router.add_api_route("/roles", admin.create_role, methods=["POST"])
router.add_api_route("/roles/{role_id}", admin.edit_role, methods=["PUT"])
router.add_api_route("/roles/{role_id}", admin.delete_role, methods=["DELETE"])
