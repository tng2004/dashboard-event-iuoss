"""Trang quản trị (/admin): tài khoản admin, phân quyền, thống kê, sự kiện, VĐV, phát áo, điều khoản,
bật/tắt chức năng landing, nhật ký.

Đăng nhập bằng tài khoản trong bảng admin_users (tạo tài khoản đầu tiên bằng manage.py add-admin),
phiên nằm trong RAM và gửi qua header X-Admin-Session. Khi đặt ADMIN_HOST, middleware trong main.py
chỉ cho mở /admin và /api/admin ở tên miền đó.
"""
import csv
import hashlib
import io
import re
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from . import db as database
from . import certgen, emergency, features, permissions, photo_drive, runners, surveys, vision
from .config import settings
from .db import (DEFAULT_BIB_PATTERN, AdminLog, AdminRole, AdminUser, AdminUserRole, Bib, Event, EventOption, EventSettings,
                 Face, Photo, Runner, RunnerMedal, RunnerProfile, RunnerProxy, RunnerSurvey)
from .security import hash_code, verify_password

router = APIRouter(prefix="/api/admin")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}
USERNAME = r"[a-z0-9._-]{3,64}"
# so sánh với một mã băm giả khi sai tên đăng nhập, để thời gian trả lời không lộ tên nào có thật
_DUMMY_HASH = hash_code(secrets.token_urlsafe(12))


def admin_host_allowed(request: Request) -> bool:
    """Có ADMIN_HOST thì chỉ tên miền đó (và dashboard tổng HUB_HOST), hoặc truy cập thẳng từ máy chủ
    (không qua Cloudflare)."""
    if not settings.admin_host:
        return True
    host = (request.url.hostname or "").lower()
    if host == settings.admin_host.lower() or is_hub(request):
        return True
    return host in LOCAL_HOSTS and "cf-connecting-ip" not in request.headers


def is_hub(request: Request) -> bool:
    """Đang mở ở tên miền dashboard tổng (HUB_HOST)."""
    return bool(settings.hub_host) and (request.url.hostname or "").lower() == settings.hub_host.lower()


def _ip(request: Request) -> str:
    peer = request.client.host if request.client else "?"
    if settings.trust_proxy and peer in ("127.0.0.1", "::1"):
        return request.headers.get("cf-connecting-ip") or peer
    return peer


def _time(value):
    return value.isoformat(timespec="minutes") if value else None


def log_action(username: str, action: str, detail: str = "") -> None:
    with database.SessionLocal.begin() as db:
        db.add(AdminLog(username=username, action=action[:200], detail=detail[:500]))


def get_admin(request: Request, x_admin_session: str = Header("", max_length=64)) -> AdminUser:
    saved = request.app.state.admin_sessions.get(x_admin_session) if x_admin_session else None
    admin = None
    if saved:
        with database.SessionLocal() as db:
            admin = db.get(AdminUser, saved["admin_id"])
    if not admin or not admin.is_active:
        raise HTTPException(401, "Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.")
    return admin


def need(*perms: str):
    """Dependency: tài khoản phải có ít nhất một trong các quyền này."""
    def check(admin: AdminUser = Depends(get_admin)) -> AdminUser:
        with database.SessionLocal() as db:
            have = permissions.permissions_of(db, admin)
        if not have.intersection(perms):
            names = " hoặc ".join(f'"{permissions.PERMISSIONS[p][0]}"' for p in perms)
            raise HTTPException(403, f"Tài khoản của bạn không có quyền {names}.")
        return admin
    return check


def need_system_admin(admin: AdminUser = Depends(get_admin)) -> AdminUser:
    """Chỉ vai trò Quản trị viên (đơn miễn trừ trách nhiệm, cấu hình SMTP)."""
    with database.SessionLocal() as db:
        if not permissions.is_system_admin(db, admin):
            raise HTTPException(403, "Chỉ tài khoản có vai trò Quản trị viên mới được làm việc này.")
    return admin


def admin_event(slug: str, _admin: AdminUser = Depends(get_admin)) -> Event:
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == slug))
    if not event:
        raise HTTPException(404, "Không tìm thấy sự kiện.")
    return event


def admin_json(a: AdminUser, db=None) -> dict:
    if db is None:
        with database.SessionLocal() as own:
            return admin_json(a, own)
    role = permissions.role_of(db, a.id)
    return {"id": a.id, "username": a.username, "full_name": a.full_name, "is_active": a.is_active,
            "pending_setup": a.password_hash.startswith(SETUP_PREFIX),
            "last_login_at": _time(a.last_login_at), "created_at": _time(a.created_at),
            "role_id": role.id if role else None, "role": role.name if role else permissions.ADMIN_ROLE,
            "is_admin": permissions.is_system_admin(db, a),
            "permissions": sorted(permissions.permissions_of(db, a))}


# ---------- Đăng nhập ----------

class AdminLogin(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)


def authenticate(username: str, password: str, request: Request) -> AdminUser:
    """Kiểm tra tên đăng nhập + mật khẩu (dùng chung cho dashboard và trang quầy), có giới hạn sai."""
    state, ip = request.app.state, _ip(request)
    username = username.strip().lower()
    limiter = state.admin_fail_limit
    if limiter.retry_after(ip, record=False) or limiter.retry_after("u:" + username, record=False):
        raise HTTPException(429, "Đăng nhập sai quá nhiều lần, hãy thử lại sau 1 phút.", headers={"Retry-After": "60"})
    with database.SessionLocal() as db:
        admin = db.scalar(select(AdminUser).where(AdminUser.username == username))
    usable = admin and not admin.password_hash.startswith(SETUP_PREFIX)
    ok = verify_password(password, admin.password_hash if usable else _DUMMY_HASH) and usable
    if not admin or not ok or not admin.is_active:
        limiter.retry_after(ip)
        limiter.retry_after("u:" + username)
        raise HTTPException(403, "Tên đăng nhập hoặc mật khẩu không đúng.")
    with database.SessionLocal.begin() as db:
        db.get(AdminUser, admin.id).last_login_at = datetime.now()
    return admin


@router.post("/login")
def login(body: AdminLogin, request: Request):
    state, ip = request.app.state, _ip(request)
    admin = authenticate(body.username, body.password, request)
    log_action(admin.username, "Đăng nhập", ip)
    session = state.admin_sessions.put({"admin_id": admin.id})
    return {"session": session, "admin": admin_json(admin)}


SETUP_PREFIX = "setup:"   # password_hash = "setup:<sha256 của mã>:<hết hạn, unix>" khi tài khoản chờ đặt mật khẩu


def setup_hash(token: str, expires: int) -> str:
    return f"{SETUP_PREFIX}{hashlib.sha256(token.encode()).hexdigest()}:{expires}"


def new_setup_link(minutes: int = 30) -> tuple[str, str]:
    """Mã đặt mật khẩu dùng một lần: trả (mã gửi cho người dùng, giá trị lưu vào password_hash)."""
    token = secrets.token_urlsafe(24)
    return token, setup_hash(token, int(time.time()) + minutes * 60)


class SetupRequest(BaseModel):
    token: str = Field(max_length=64)
    password: str = Field(max_length=200)


@router.post("/setup")
def setup_password(body: SetupRequest, request: Request):
    """Đặt mật khẩu lần đầu bằng link do manage.py add-admin tạo, rồi đăng nhập luôn."""
    state, ip = request.app.state, _ip(request)
    if state.admin_fail_limit.retry_after(ip, record=False):
        raise HTTPException(429, "Thử sai quá nhiều lần, hãy thử lại sau 1 phút.", headers={"Retry-After": "60"})
    digest = hashlib.sha256(body.token.encode()).hexdigest()
    with database.SessionLocal() as db:
        admin = db.scalar(select(AdminUser).where(AdminUser.password_hash.like(f"{SETUP_PREFIX}{digest}:%")))
    expires = int(admin.password_hash.rsplit(":", 1)[1]) if admin else 0
    if not admin or expires < time.time():
        state.admin_fail_limit.retry_after(ip)
        raise HTTPException(403, "Link đặt mật khẩu không đúng hoặc đã hết hạn. Hãy tạo link mới.")
    check_password(body.password)
    with database.SessionLocal.begin() as db:
        # chỉ đổi khi mã vẫn còn đó, để một link không dùng được hai lần
        done = db.execute(update(AdminUser).where(AdminUser.id == admin.id, AdminUser.password_hash == admin.password_hash)
                          .values(password_hash=hash_code(body.password), is_active=True,
                                  last_login_at=datetime.now())).rowcount
    if not done:
        raise HTTPException(403, "Link đặt mật khẩu đã được dùng.")
    log_action(admin.username, "Đặt mật khẩu qua link", ip)
    with database.SessionLocal() as db:
        admin = db.get(AdminUser, admin.id)
    return {"session": state.admin_sessions.put({"admin_id": admin.id}), "admin": admin_json(admin)}


@router.post("/logout")
def logout(request: Request, x_admin_session: str = Header("", max_length=64)):
    request.app.state.admin_sessions.pop(x_admin_session)
    return {"ok": True}


@router.get("/me")
def me(admin: AdminUser = Depends(get_admin)):
    return admin_json(admin)


# ---------- Tổng quan ----------

def _count_by_event(db, stmt) -> dict:
    return dict(db.execute(stmt).all())


def event_stats(db, events: list[Event]) -> list[dict]:
    """Số liệu của nhiều sự kiện, mỗi loại số liệu một câu GROUP BY."""
    ids = [e.id for e in events]
    if not ids:
        return []
    by = lambda col, *where: _count_by_event(  # noqa: E731
        db, select(col.class_.event_id, func.count()).where(col.class_.event_id.in_(ids), *where)
        .group_by(col.class_.event_id))
    photos, errors = by(Photo.id, Photo.status == "done"), by(Photo.id, Photo.status == "error")
    faces, bibs, runner_count = by(Face.id), by(Bib.id), by(Runner.id)
    received = by(Runner.id, Runner.shirt_received_at.is_not(None))
    checked_in = by(RunnerProfile.runner_id, RunnerProfile.checked_in_at.is_not(None))
    uploads = by(Runner.id, Runner.photo_token.is_not(None))
    certs = by(Runner.id, Runner.certificate_file.is_not(None))
    last_photo = _count_by_event(db, select(Photo.event_id, func.max(Photo.created_at))
                                 .where(Photo.event_id.in_(ids)).group_by(Photo.event_id))
    confs = {c.event_id: c for c in db.scalars(select(EventSettings).where(EventSettings.event_id.in_(ids)))}
    out = []
    for e in events:
        conf = confs.get(e.id)
        has_terms = bool(conf and conf.terms)
        accepted = db.scalar(select(func.count(Runner.id)).where(
            Runner.event_id == e.id, Runner.terms_accepted_at >= conf.terms_updated_at)) if has_terms else 0
        out.append({
            "slug": e.slug, "name": e.name, "kind": e.kind, "is_active": e.is_active,
            "source_dir": e.source_dir, "bib_enabled": e.bib_enabled, "bib_pattern": e.bib_pattern,
            "needs_code": bool(e.access_code_hash), "allow_original": e.allow_original,
            "created_at": _time(e.created_at), "last_photo_at": _time(last_photo.get(e.id)),
            "photos": photos.get(e.id, 0), "errors": errors.get(e.id, 0), "faces": faces.get(e.id, 0),
            "bibs": bibs.get(e.id, 0), "runners": runner_count.get(e.id, 0),
            "shirts_received": received.get(e.id, 0), "checked_in": checked_in.get(e.id, 0),
            "runner_photos": uploads.get(e.id, 0),
            "certificates": certs.get(e.id, 0), "has_terms": has_terms, "terms_accepted": accepted,
            "terms_updated_at": _time(conf.terms_updated_at) if has_terms else None,
            "pickup_enabled": features.pickup_ready(e.id, conf),
            "landing": e.slug == settings.landing_event,
        })
    return out


@router.get("/overview")
def overview(request: Request, _admin: AdminUser = Depends(get_admin)):
    with database.SessionLocal() as db:
        events = db.scalars(select(Event).order_by(Event.id.desc())).all()
        stats = event_stats(db, list(events))
    gate = request.app.state.gate
    return {"events": stats,
            "system": {"workers": settings.workers, "waiting": gate.waiting, "max_queue": gate.max_queue,
                       "admin_host": settings.admin_host or None, "landing_event": settings.landing_event or None,
                       "hub_host": settings.hub_host or None,
                       "secret_key": bool(settings.secret_key),
                       "public_url": settings.public_url.rstrip("/") or None}}


# ---------- Dashboard tổng (HUB_HOST): thẻ từng sự kiện + Yearbook, đăng nhập một lần ----------

@router.get("/hub")
def hub(request: Request, admin: AdminUser = Depends(get_admin)):
    """Trang chọn sự kiện: số liệu nhanh của mỗi sự kiện và dashboard Yearbook (nếu có quyền)."""
    with database.SessionLocal() as db:
        have = permissions.permissions_of(db, admin)
        events = db.scalars(select(Event).order_by(Event.id.desc())).all()
        stats = event_stats(db, list(events))
        medals = _count_by_event(db, select(RunnerMedal.event_id, func.count()).group_by(RunnerMedal.event_id))
    ids = {e.slug: e.id for e in events}
    for item in stats:
        item["medals"] = medals.get(ids[item["slug"]], 0)
        item["yearbook_ceremony"] = item["slug"] == settings.yb_event
    yearbook = None
    if have & {"yb.view", "admins"}:
        yearbook = {"url": "/yb-admin"}
        try:
            from . import yearbook as yb
            summary, refs = yb.photo_summary(), yb.refs_map()
            owners = set(summary)
            yearbook.update(ok=True, photos=sum(v["photos"] for v in summary.values()), owners=len(owners),
                            students=len(refs), missing=len(set(refs) - owners))
        except Exception as exc:   # DB yearbook tắt / chưa cấu hình: thẻ vẫn hiện, báo lỗi
            yearbook.update(ok=False, error=str(exc)[:200] or exc.__class__.__name__)
    certificates = None
    if have & {"cert.batches", "admins"}:
        from . import certbatch
        batches = certbatch.list_batches()
        certificates = {"url": "/cert-admin", "batches": len(batches),
                        "recipients": sum(b["recipients"] for b in batches), "made": sum(b["made"] for b in batches),
                        "mailed": sum(b["mailed"] for b in batches), "public": sum(1 for b in batches if b["is_public"]),
                        "latest": [{"name": b["name"], "recipients": b["recipients"], "made": b["made"]}
                                   for b in batches[:3]]}
    admissions = None
    from . import ts_admin
    if ts_admin.enabled() and have & {"ts.view", "admins"}:
        admissions = ts_admin.hub_summary()
    elif ts_admin.enabled() and settings.ts_game_staff_pin and "ts.redeem" in have:
        admissions = {"url": "/ts-admin#quay", "redeem_only": True, "public_url": None, "bot": None}
    return {"me": admin_json(admin), "events": stats, "yearbook": yearbook, "certificates": certificates,
            "admissions": admissions,
            "public_url": settings.public_url.rstrip("/") or None,
            "hosts": {"admin": settings.admin_host or None, "hub": settings.hub_host or None}}


@router.get("/visits")
def visits(request: Request, days: int = 14, _admin: AdminUser = Depends(get_admin)):
    """Bộ đếm lượt truy cập (app/visits.py): theo ngày, và số VĐV đã vào Không gian Runner theo sự kiện."""
    report = request.app.state.visits.report(max(1, min(days, 90)))
    with database.SessionLocal() as db:
        slugs = dict(db.execute(select(Event.id, Event.slug)).all())
    report["runners_ever"] = {slugs[k]: v for k, v in report["runners_ever"].items() if k in slugs}
    return report


@router.get("/events/{slug}/breakdown")
def breakdown(event: Event = Depends(admin_event)):
    """Số VĐV và số áo đã phát theo cự ly, theo size; 10 lượt phát áo gần nhất."""
    def group(col):
        rows = db.execute(select(col, func.count(Runner.id), func.count(Runner.shirt_received_at))
                          .where(Runner.event_id == event.id).group_by(col).order_by(col)).all()
        return [{"key": k or "—", "total": t, "received": r} for k, t, r in rows]

    with database.SessionLocal() as db:
        distances, sizes = group(Runner.distance), group(Runner.shirt_size)
        recent = db.scalars(select(Runner).where(Runner.event_id == event.id, Runner.shirt_received_at.is_not(None))
                            .order_by(Runner.shirt_received_at.desc()).limit(10)).all()
    return {"distances": distances, "sizes": sizes,
            "recent": [{"bib": r.bib, "full_name": r.full_name, "shirt_size": r.shirt_size,
                        "at": _time(r.shirt_received_at)} for r in recent]}


# ---------- Sự kiện ----------

class EventCreate(BaseModel):
    slug: str = Field(max_length=64)
    name: str = Field(min_length=1, max_length=200)
    source_dir: str = Field(min_length=1, max_length=500)
    kind: Literal["run", "graduation", "other"] = "other"
    bib_enabled: bool = False
    allow_original: bool = False
    access_code: str = Field("", max_length=100)


class EventUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    is_active: bool | None = None
    bib_enabled: bool | None = None
    allow_original: bool | None = None
    access_code: str | None = Field(None, max_length=100)   # "" = bỏ mã (công khai)


def _source_dir(text: str) -> str:
    source = Path(text.strip()).resolve()
    if not source.is_dir():
        raise HTTPException(400, f"Không thấy thư mục trên máy chủ: {source}")
    media = settings.media_dir.resolve()
    if source.is_relative_to(media) or media.is_relative_to(source):
        raise HTTPException(400, "Thư mục ảnh gốc không được chứa hoặc nằm trong thư mục media.")
    return str(source)


@router.post("/events", dependencies=[Depends(need("events"))])
def create_event(body: EventCreate, admin: AdminUser = Depends(get_admin)):
    slug = body.slug.strip()
    if not re.fullmatch(r"[a-z0-9-]{1,64}", slug):
        raise HTTPException(400, "Mã sự kiện (slug) chỉ gồm chữ thường không dấu, số và dấu gạch ngang.")
    if body.access_code and len(body.access_code) < 4:
        raise HTTPException(400, "Mã truy cập cần ít nhất 4 ký tự.")
    source = _source_dir(body.source_dir)
    with database.SessionLocal.begin() as db:
        if db.scalar(select(Event.id).where(Event.slug == slug)):
            raise HTTPException(409, f"Đã có sự kiện '{slug}'.")
        db.add(Event(slug=slug, name=body.name.strip(), kind=body.kind, source_dir=source,
                     bib_enabled=body.bib_enabled, bib_pattern=DEFAULT_BIB_PATTERN,
                     allow_original=body.allow_original,
                     access_code_hash=hash_code(body.access_code) if body.access_code else None))
    log_action(admin.username, "Tạo sự kiện", slug)
    return {"slug": slug}


@router.patch("/events/{slug}", dependencies=[Depends(need("events"))])
def edit_event(body: EventUpdate, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    changes = []
    with database.SessionLocal.begin() as db:
        saved = db.get(Event, event.id)
        if body.name is not None and body.name.strip() != saved.name:
            saved.name = body.name.strip()
            changes.append("đổi tên")
        for field, label in (("is_active", "mở"), ("bib_enabled", "tìm BIB"), ("allow_original", "tải ảnh gốc")):
            value = getattr(body, field)
            if value is not None and value != getattr(saved, field):
                setattr(saved, field, value)
                changes.append(f"{label}: {'bật' if value else 'tắt'}")
        if body.access_code is not None:
            if body.access_code and len(body.access_code) < 4:
                raise HTTPException(400, "Mã truy cập cần ít nhất 4 ký tự.")
            saved.access_code_hash = hash_code(body.access_code) if body.access_code else None
            changes.append("đặt mã truy cập" if body.access_code else "bỏ mã truy cập")
    if changes:
        log_action(admin.username, "Sửa sự kiện", f"{event.slug}: {', '.join(changes)}")
    return {"ok": True}


@router.get("/events/{slug}/errors", dependencies=[Depends(need("certs"))])
def photo_errors(event: Event = Depends(admin_event)):
    with database.SessionLocal() as db:
        rows = db.execute(select(Photo.rel_path, Photo.error, Photo.created_at)
                          .where(Photo.event_id == event.id, Photo.status == "error")
                          .order_by(Photo.rel_path).limit(300)).all()
    return [{"path": p, "error": e or "", "at": _time(t)} for p, e, t in rows]


@router.get("/events/{slug}/photos", dependencies=[Depends(need("certs"))])
def photo_gallery(event: Event = Depends(admin_event), offset: int = Query(0, ge=0),
                  limit: int = Query(48, ge=1, le=200), q: str = Query("", max_length=200),
                  faces: Literal["all", "yes", "no"] = "all"):
    """Thư viện ảnh đã xử lý của sự kiện (dashboard > Ảnh), mới nhất trước; lọc theo số BIB hoặc tên file, có/không mặt."""
    face_count = (select(Face.photo_id, func.count().label("n")).where(Face.event_id == event.id)
                  .group_by(Face.photo_id).subquery())
    where = [Photo.event_id == event.id, Photo.status == "done"]
    text = q.strip()
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        by_bib = select(Bib.photo_id).where(Bib.event_id == event.id, Bib.number.like(f"%{escaped.upper()}%", escape="\\"))
        where.append(or_(Photo.rel_path.like(f"%{escaped}%", escape="\\"), Photo.id.in_(by_bib)))
    if faces == "yes":
        where.append(face_count.c.n > 0)
    elif faces == "no":
        where.append(face_count.c.n.is_(None))
    with database.SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(Photo)
                          .outerjoin(face_count, face_count.c.photo_id == Photo.id).where(*where))
        rows = db.execute(select(Photo.id, Photo.rel_path, Photo.token, Photo.created_at, face_count.c.n)
                          .outerjoin(face_count, face_count.c.photo_id == Photo.id).where(*where)
                          .order_by(Photo.id.desc()).offset(offset).limit(limit)).all()
        bibs: dict[int, list[str]] = {}
        people: dict[str, dict] = {}   # VĐV của các số BIB (họ tên, tên trên BIB, cự ly) để hiện khi xem ảnh
        if rows:
            for pid, number in db.execute(select(Bib.photo_id, Bib.number)
                                          .where(Bib.photo_id.in_([r[0] for r in rows]))):
                bibs.setdefault(pid, []).append(number)
            numbers = {n for ns in bibs.values() for n in ns}
            if numbers:
                for r in db.scalars(select(Runner).where(Runner.event_id == event.id, Runner.bib.in_(numbers))):
                    people[r.bib] = {"name": r.full_name, "bib_name": r.bib_name or "", "distance": r.distance or ""}
    media = f"/media/{event.id}"
    items = []
    for pid, path, token, at, n in rows:
        numbers = sorted(set(bibs.get(pid, [])))
        items.append({"path": path, "thumb": f"{media}/{token}_t.jpg", "preview": f"{media}/{token}_p.jpg",
                      "faces": n or 0, "bibs": numbers, "at": _time(at),
                      "runners": [{"bib": b, **people.get(b, {"name": "", "bib_name": "", "distance": ""})}
                                  for b in numbers]})
    return {"total": total, "items": items}


class DriveImport(BaseModel):
    link: str = Field(min_length=10, max_length=500)


@router.post("/events/{slug}/drive-import", dependencies=[Depends(need("certs"))])
def drive_import(body: DriveImport, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    """Tải ảnh từ thư mục Google Drive công khai vào thư mục ảnh gốc (chạy nền, app/photo_drive.py)."""
    try:
        job = photo_drive.start(event.id, event.slug, event.source_dir, body.link, admin.username)
    except photo_drive.DriveError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Bắt đầu nhập ảnh từ Google Drive", f"{event.slug}: {job['folder']}")
    return job


@router.get("/events/{slug}/drive-import", dependencies=[Depends(need("certs"))])
def drive_import_status(event: Event = Depends(admin_event)):
    return photo_drive.status()


@router.post("/events/{slug}/drive-import/cancel", dependencies=[Depends(need("certs"))])
def drive_import_cancel(event: Event = Depends(admin_event)):
    return {"cancelled": photo_drive.cancel()}


# ---------- Vận động viên ----------

RunnerFilter = Literal["all", "received", "not_received", "terms_pending", "photo", "no_photo", "cert", "no_cert",
                       "proxy", "proxy_received"]


def _profiles(db, rows) -> dict[int, RunnerProfile]:
    ids = [r.id for r in rows]
    return {p.runner_id: p for p in db.scalars(select(RunnerProfile).where(RunnerProfile.runner_id.in_(ids)))} \
        if ids else {}


def _proxies(db, rows) -> dict[int, RunnerProxy]:
    ids = [r.id for r in rows]
    return {p.runner_id: p for p in db.scalars(select(RunnerProxy).where(RunnerProxy.runner_id.in_(ids)))} \
        if ids else {}


def runner_row(r: Runner, conf: EventSettings | None, profile: RunnerProfile | None = None,
               proxy: RunnerProxy | None = None) -> dict:
    accepted = (not (conf and conf.terms)) or bool(r.terms_accepted_at and r.terms_accepted_at >= conf.terms_updated_at)
    p = profile or RunnerProfile()
    return {"bib": r.bib, "bib_name": r.bib_name, "full_name": r.full_name, "distance": r.distance,
            "shirt_size": r.shirt_size, "phone": r.phone, "terms_accepted": accepted,
            "terms_accepted_at": _time(r.terms_accepted_at), "shirt_received_at": _time(r.shirt_received_at),
            "photo_at": _time(r.photo_at), "has_photo": bool(r.photo_token),
            "certificate": bool(r.certificate_file), "certificate_auto": certgen.is_auto(r.certificate_file),
            "category": p.category or "", "email": p.email or "", "has_id_number": bool(p.id_hash),
            "birth_date": p.birth_date.strftime("%d/%m/%Y") if p.birth_date else "",
            "checked_in_at": _time(p.checked_in_at), "proxy_name": p.proxy_name or "",
            "proxy_phone": p.proxy_phone or "", "email_sent_at": _time(p.email_sent_at),
            "proxy_declared": {"name": proxy.name, "phone": proxy.phone, "id_last4": proxy.id_last4,
                               "declared_at": _time(proxy.declared_at)}
            if proxy else None}


def _runner_query(event: Event, conf: EventSettings | None, q: str, status: str):
    stmt = select(Runner).where(Runner.event_id == event.id)
    q = q.strip()
    if q:
        like = runners.name_like(q)
        digits = re.sub(r"\D", "", q)
        conds = [Runner.bib.like(f"%{vision.normalize_bib(q)}%"), Runner.full_name.like(like, escape="\\"),
                 Runner.bib_name.like(like, escape="\\")]
        if len(digits) >= 4:
            conds.append(Runner.phone.like(f"%{digits}%"))
        id_number = runners.normalize_id_number(q)
        if id_number and settings.secret_key:   # CCCD chỉ lưu dạng HMAC nên phải khớp đủ số
            conds.append(Runner.id.in_(select(RunnerProfile.runner_id).where(
                RunnerProfile.event_id == event.id, RunnerProfile.id_hash == runners.id_hash(id_number))))
        stmt = stmt.where(or_(*conds))
    has_terms = bool(conf and conf.terms)
    filters = {
        "received": Runner.shirt_received_at.is_not(None),
        "not_received": Runner.shirt_received_at.is_(None),
        "photo": Runner.photo_token.is_not(None), "no_photo": Runner.photo_token.is_(None),
        "cert": Runner.certificate_file.is_not(None), "no_cert": Runner.certificate_file.is_(None),
        "proxy": Runner.id.in_(select(RunnerProxy.runner_id).where(RunnerProxy.event_id == event.id)),
        "proxy_received": Runner.id.in_(select(RunnerProfile.runner_id).where(
            RunnerProfile.event_id == event.id, RunnerProfile.proxy_name != "")),
    }
    if status in filters:
        stmt = stmt.where(filters[status])
    elif status == "terms_pending":
        stmt = stmt.where(or_(Runner.terms_accepted_at.is_(None), Runner.terms_accepted_at < conf.terms_updated_at)
                          if has_terms else Runner.id < 0)
    return stmt


def _conf(event: Event) -> EventSettings | None:
    with database.SessionLocal() as db:
        return db.get(EventSettings, event.id)


@router.get("/events/{slug}/runners", dependencies=[Depends(need("runners.view", "pickup"))])
def list_runners(q: str = "", status: RunnerFilter = "all", page: int = 1,
                 event: Event = Depends(admin_event)):
    conf, size = _conf(event), 50
    page = max(1, min(page, 10000))
    stmt = _runner_query(event, conf, q[:100], status)
    with database.SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.order_by(Runner.bib).offset((page - 1) * size).limit(size)).all()
        profiles, proxies = _profiles(db, rows), _proxies(db, rows)
    return {"total": total, "page": page, "pages": max(1, -(-total // size)),
            "results": [runner_row(r, conf, profiles.get(r.id), proxies.get(r.id)) for r in rows]}


@router.get("/events/{slug}/runners.csv", dependencies=[Depends(need("runners.export"))])
def export_runners(q: str = "", status: RunnerFilter = "all", event: Event = Depends(admin_event),
                   admin: AdminUser = Depends(get_admin)):
    conf = _conf(event)
    with database.SessionLocal() as db:
        rows = db.scalars(_runner_query(event, conf, q[:100], status).order_by(Runner.bib)).all()
        profiles, proxies = {}, {}
        for start in range(0, len(rows), 1000):   # IN (...) theo từng nhóm cho danh sách lớn
            profiles.update(_profiles(db, rows[start:start + 1000]))
            proxies.update(_proxies(db, rows[start:start + 1000]))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Số BIB", "Tên BIB", "Họ tên", "Cự ly", "Size áo", "Số điện thoại", "Đối tượng", "Email",
                     "Ngày sinh", "Xác nhận điều khoản", "Uỷ quyền nhận thay cho", "SĐT người được uỷ quyền",
                     "4 số cuối CCCD người được uỷ quyền",
                     "Nhận đồ lúc", "Người nhận thay", "SĐT người nhận thay",
                     "Check-in lúc", "Gửi email lúc", "Gửi ảnh lúc", "Có chứng nhận"])
    t = lambda v: (v or "").replace("T", " ")  # noqa: E731
    for r in rows:
        d = runner_row(r, conf, profiles.get(r.id), proxies.get(r.id))
        # thêm dấu ' trước số điện thoại để Excel không bỏ số 0 ở đầu
        writer.writerow([d["bib"], d["bib_name"], d["full_name"], d["distance"], d["shirt_size"], "'" + d["phone"],
                         d["category"], d["email"], d["birth_date"],
                         "Đã xác nhận" if d["terms_accepted"] else "Chưa",
                         d["proxy_declared"]["name"] if d["proxy_declared"] else "",
                         "'" + d["proxy_declared"]["phone"] if d["proxy_declared"] else "",
                         "'" + d["proxy_declared"]["id_last4"] if d["proxy_declared"] else "", t(d["shirt_received_at"]),
                         d["proxy_name"], "'" + d["proxy_phone"] if d["proxy_phone"] else "",
                         t(d["checked_in_at"]), t(d["email_sent_at"]),
                         t(d["photo_at"]), "Có" if d["certificate"] else "Chưa"])
    log_action(admin.username, "Xuất danh sách VĐV", f"{event.slug}: {len(rows)} dòng")
    name = f"vdv-{event.slug}-{datetime.now():%Y%m%d-%H%M}.csv"
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------- Huy chương: VĐV đăng ký có huy chương và tình trạng phát ở vạch đích (bảng runner_medals) ----------

MedalFilter = Literal["all", "given", "pending"]


def _medal_rows(event: Event, q: str = "", status: MedalFilter = "all", distance: str = "") -> tuple[list[dict], dict]:
    """(danh sách đã lọc, thống kê). Chỉ VĐV có Đối tượng "Có huy chương"; người được phát nhưng gói không có
    huy chương (dữ liệu cũ / sửa đối tượng sau) vẫn hiện để không mất dấu."""
    with database.SessionLocal() as db:
        rows = db.execute(select(Runner, RunnerProfile.category)
                          .outerjoin(RunnerProfile, RunnerProfile.runner_id == Runner.id)
                          .where(Runner.event_id == event.id).order_by(Runner.bib)).all()
        given = {m.runner_id: m for m in db.scalars(select(RunnerMedal).where(RunnerMedal.event_id == event.id))}
    items, by_distance = [], {}
    for r, category in rows:
        medal = given.get(r.id)
        if not medal and not runners.has_medal(category or ""):
            continue
        item = {"bib": r.bib, "full_name": r.full_name, "bib_name": r.bib_name, "distance": r.distance,
                "category": category or "", "given_at": medal.given_at.isoformat(timespec="seconds") if medal else None,
                "given_by": medal.given_by if medal else "", "certificate": bool(r.certificate_file)}
        items.append(item)
        d = by_distance.setdefault(r.distance or "", {"distance": r.distance or "", "eligible": 0, "given": 0})
        d["eligible"] += 1
        d["given"] += bool(medal)
    stats = {"eligible": len(items), "given": sum(1 for i in items if i["given_at"]),
             "by_distance": sorted(by_distance.values(), key=lambda d: d["distance"])}
    stats["pending"] = stats["eligible"] - stats["given"]
    q = q.strip()[:100]
    if q:
        bib, folded = vision.normalize_bib(q), runners.fold_name(q)
        items = [i for i in items if i["bib"] == bib or (folded and (folded in runners.fold_name(i["full_name"])
                                                                     or folded in runners.fold_name(i["bib_name"])))]
    if distance:
        items = [i for i in items if i["distance"] == distance]
    if status != "all":
        items = [i for i in items if bool(i["given_at"]) == (status == "given")]
    if status == "given":   # mới phát lên đầu
        items.sort(key=lambda i: i["given_at"], reverse=True)
    return items, stats


@router.get("/events/{slug}/medals", dependencies=[Depends(need("pickup", "runners.view"))])
def list_medals(event: Event = Depends(admin_event), q: str = "", status: MedalFilter = "all", distance: str = "",
                page: int = 1):
    items, stats = _medal_rows(event, q, status, distance[:50])
    size = 50
    pages = max(1, -(-len(items) // size))
    page = min(max(page, 1), pages)
    return {**stats, "results": items[(page - 1) * size: page * size], "total": len(items), "page": page, "pages": pages}


@router.get("/events/{slug}/medals.csv", dependencies=[Depends(need("pickup", "runners.view"))])
def export_medals(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin), q: str = "",
                  status: MedalFilter = "all", distance: str = ""):
    items, _ = _medal_rows(event, q, status, distance[:50])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Số BIB", "Tên BIB", "Họ tên", "Cự ly", "Đối tượng", "Đã nhận huy chương", "Phát lúc",
                     "Người phát", "Có chứng nhận"])
    for i in items:
        writer.writerow([i["bib"], i["bib_name"], i["full_name"], i["distance"], i["category"],
                         "Đã nhận" if i["given_at"] else "Chưa", (i["given_at"] or "").replace("T", " "),
                         i["given_by"], "Có" if i["certificate"] else "Chưa"])
    log_action(admin.username, "Xuất danh sách huy chương", f"{event.slug}: {len(items)} dòng")
    name = f"huy-chuong-{event.slug}-{datetime.now():%Y%m%d-%H%M}.csv"
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _find_runner(db, event: Event, bib: str) -> Runner:
    runner = db.scalar(select(Runner).where(Runner.event_id == event.id, Runner.bib == vision.normalize_bib(bib)))
    if not runner:
        raise HTTPException(404, "Không có VĐV với số BIB này.")
    return runner


class RunnerUpdate(BaseModel):
    """Trường bỏ trống (None) thì giữ nguyên. CCCD chỉ lưu dạng HMAC nên không trả về: gửi số mới để thay,
    hoặc clear_id_number để xoá."""
    full_name: str | None = Field(None, max_length=200)
    bib_name: str | None = Field(None, max_length=100)
    distance: str | None = Field(None, max_length=50)
    shirt_size: str | None = Field(None, max_length=20)
    phone: str | None = Field(None, max_length=32)
    email: str | None = Field(None, max_length=200)
    birth_date: str | None = Field(None, max_length=20)
    category: str | None = Field(None, max_length=50)
    id_number: str | None = Field(None, max_length=32)
    clear_id_number: bool = False


class RunnerCreate(RunnerUpdate):
    bib: str = Field(min_length=1, max_length=32)
    full_name: str = Field(min_length=1, max_length=200)


# tên trường hiển thị trong nhật ký
FIELD_NAMES = {"full_name": "Họ tên", "bib_name": "Tên BIB", "distance": "Cự ly", "shirt_size": "Size áo",
               "phone": "SĐT", "email": "Email", "birth_date": "Ngày sinh", "category": "Đối tượng"}
CERT_FIELDS = ("full_name", "distance")   # sửa thì chứng nhận tự tạo được tạo lại (ghi họ tên, BIB, cự ly)


def _clean_runner_fields(body: RunnerUpdate) -> tuple[dict, dict]:
    """Chuẩn hoá như khi nhập CSV. Trả (trường bảng runners, trường bảng runner_profiles), chỉ gồm trường được gửi."""
    base, extra = {}, {}
    for field in ("full_name", "bib_name", "distance", "shirt_size"):
        if (value := getattr(body, field)) is not None:
            base[field] = value.strip()[:runners.LIMITS[field]]
    if "full_name" in base and not base["full_name"]:
        raise HTTPException(400, "Họ tên không được để trống.")
    if body.phone is not None:
        phone = runners.normalize_phone(body.phone)
        if phone and not re.fullmatch(r"0\d{9,10}", phone):
            raise HTTPException(400, "Số điện thoại không hợp lệ (10–11 số, bắt đầu bằng 0).")
        base["phone"] = phone
    if body.email is not None:
        email = body.email.strip().lower()
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise HTTPException(400, "Email không hợp lệ.")
        extra["email"] = email
    if body.birth_date is not None:
        birth = runners.parse_birth_date(body.birth_date)
        if body.birth_date.strip() and not birth:
            raise HTTPException(400, "Ngày sinh không hợp lệ (dạng 31/12/2000).")
        extra["birth_date"] = birth
    if body.category is not None:
        extra["category"] = body.category.strip()
    if body.clear_id_number:
        extra["id_hash"] = None
    elif (body.id_number or "").strip():
        number = runners.normalize_id_number(body.id_number)
        if not number:
            raise HTTPException(400, "Số CCCD / hộ chiếu không hợp lệ (6–20 chữ số hoặc chữ cái).")
        try:
            extra["id_hash"] = runners.id_hash(number)
        except runners.RunnerDataError as exc:
            raise HTTPException(400, str(exc)) from None
    return base, extra


def _login_warnings(runner: Runner, profile: RunnerProfile) -> list[str]:
    """VĐV đăng nhập Không gian Runner bằng CCCD, hoặc SĐT + ngày sinh."""
    warnings = []
    if not runner.phone:
        warnings.append("Chưa có số điện thoại.")
    if not profile.id_hash and not (runner.phone and profile.birth_date):
        warnings.append("VĐV chưa đăng nhập được Không gian Runner: cần CCCD, hoặc số điện thoại + ngày sinh.")
    return warnings


def _shown(field: str, value) -> str:
    if field == "birth_date":
        return value.strftime("%d/%m/%Y") if value else ""
    return value or ""


@router.get("/events/{slug}/runners/options", dependencies=[Depends(need("runners.view", "runners.import"))])
def runner_options(event: Event = Depends(admin_event)):
    """Giá trị đã có trong sự kiện (cự ly, size áo, đối tượng) để gợi ý khi nhập tay."""
    with database.SessionLocal() as db:
        def values(column, where):
            return [v for v in db.scalars(select(column).where(where).distinct().order_by(column)) if v]
        return {"distances": values(Runner.distance, Runner.event_id == event.id),
                "sizes": values(Runner.shirt_size, Runner.event_id == event.id),
                "categories": values(RunnerProfile.category, RunnerProfile.event_id == event.id)}


@router.post("/events/{slug}/runners", dependencies=[Depends(need("runners.import"))])
def add_runner(body: RunnerCreate, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    """Thêm một VĐV nhập tay (VĐV đăng ký muộn, bổ sung, đổi BIB...). BIB đã có thì báo trùng, không ghi đè."""
    bib = vision.normalize_bib(body.bib)
    if not re.fullmatch(r"[0-9A-Z]{1,16}", bib):
        raise HTTPException(400, "Số BIB chỉ gồm chữ và số, tối đa 16 ký tự.")
    base, extra = _clean_runner_fields(body)
    try:
        with database.SessionLocal.begin() as db:
            if other := db.scalar(select(Runner).where(Runner.event_id == event.id, Runner.bib == bib)):
                raise HTTPException(409, f"BIB {bib} đã có VĐV {other.full_name}. Tìm BIB này để sửa thông tin.")
            runner = Runner(event_id=event.id, bib=bib, **{"bib_name": "", "distance": "", "shirt_size": "",
                                                           "phone": "", **base})
            db.add(runner)
            db.flush()
            profile = RunnerProfile(runner_id=runner.id, event_id=event.id, **{"email": "", "category": "", **extra})
            db.add(profile)
            db.flush()
            result = runner_row(runner, db.get(EventSettings, event.id), profile, None)
            warnings = _login_warnings(runner, profile)
    except IntegrityError:   # hai người cùng thêm một BIB
        raise HTTPException(409, f"BIB {bib} vừa được thêm. Tìm BIB này để sửa thông tin.") from None
    log_action(admin.username, "Thêm VĐV", f"{event.slug} BIB {bib}: {result['full_name']}"
               + (f", {result['distance']}" if result["distance"] else "")
               + (f", size {result['shirt_size']}" if result["shirt_size"] else ""))
    return {**result, "warnings": warnings}


@router.patch("/events/{slug}/runners/{bib}", dependencies=[Depends(need("runners.edit"))])
def edit_runner(bib: str, body: RunnerUpdate, event: Event = Depends(admin_event),
                admin: AdminUser = Depends(get_admin)):
    base, extra = _clean_runner_fields(body)
    changes = []
    with database.SessionLocal.begin() as db:
        runner = _find_runner(db, event, bib)
        for field, value in base.items():
            if value != getattr(runner, field):
                changes.append(f"{FIELD_NAMES[field]}: {getattr(runner, field)} → {value}")
                setattr(runner, field, value)
        profile = runners.get_profile(db, runner) if extra else db.get(RunnerProfile, runner.id)
        for field, value in extra.items():
            if value != getattr(profile, field):
                changes.append("CCCD: " + ("xoá" if value is None else "đổi") if field == "id_hash" else
                               f"{FIELD_NAMES[field]}: {_shown(field, getattr(profile, field))} → {_shown(field, value)}")
                setattr(profile, field, value)
        db.flush()
        result = runner_row(runner, db.get(EventSettings, event.id), profile, db.get(RunnerProxy, runner.id))
        warnings = _login_warnings(runner, profile or RunnerProfile())
        runner_id = runner.id
        cert_changed = any(c.startswith(tuple(FIELD_NAMES[f] + ":" for f in CERT_FIELDS)) for c in changes)
    if changes:
        log_action(admin.username, "Sửa VĐV", f"{event.slug} BIB {result['bib']}: {'; '.join(changes)}")
        if cert_changed:
            try:   # chứng nhận tự tạo theo mẫu: tạo lại cho khớp tên/cự ly mới
                if certgen.refresh_if_auto(event.id, runner_id):
                    warnings = [*warnings, "Đã tạo lại chứng nhận theo thông tin mới."]
            except certgen.CertError as exc:
                warnings = [*warnings, f"Chưa tạo lại được chứng nhận: {exc}"]
    return {**result, "warnings": warnings}



@router.delete("/events/{slug}/runners/{bib}", dependencies=[Depends(need("runners.import"))])
def delete_runner(bib: str, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    """Xoá VĐV thêm nhầm. Không xoá VĐV đã nhận đồ, check-in, nhận huy chương, gửi ảnh hoặc có chứng nhận."""
    with database.SessionLocal.begin() as db:
        runner = _find_runner(db, event, bib)
        profile = db.get(RunnerProfile, runner.id)
        blocked = [text for done, text in (
            (runner.shirt_received_at, "đã nhận Race Kit"), (profile and profile.checked_in_at, "đã check-in"),
            (db.get(RunnerMedal, runner.id), "đã nhận huy chương"), (runner.photo_token, "đã gửi ảnh"),
            (db.get(EventOption, (event.id, f"proof.{runner.id}")), "đã gửi minh chứng hoàn thành"),
            (db.get(RunnerSurvey, runner.id), "đã làm khảo sát"),
            (runner.certificate_file and not certgen.is_auto(runner.certificate_file), "đã có chứng nhận gán tay")) if done]
        if blocked:
            raise HTTPException(409, f"Không xoá được BIB {runner.bib}: VĐV {', '.join(blocked)}.")
        name, bib, cert_file = runner.full_name, runner.bib, runner.certificate_file
        for model in (RunnerProfile, RunnerProxy, RunnerMedal):   # SQLite không tự xoá theo khoá ngoại
            if row := db.get(model, runner.id):
                db.delete(row)
        if row := db.get(EventOption, (event.id, f"certmail.{runner.id}")):   # trạng thái đã gửi email chứng nhận
            db.delete(row)
        emergency.remove(db, event.id, runner.id)
        db.flush()
        db.delete(runner)
    if cert_file:   # chứng nhận tự tạo theo mẫu thì xoá theo
        runners.cert_path(event.id, cert_file).unlink(missing_ok=True)
        certgen.drop_thumbs(event.id, cert_file)
    log_action(admin.username, "Xoá VĐV", f"{event.slug} BIB {bib}: {name}")
    return {"ok": True}


@router.get("/events/{slug}/runners/{bib}/emergency", dependencies=[Depends(need("emergency"))])
def runner_emergency(bib: str, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    """Người liên hệ khẩn cấp: chỉ trả khi bấm xem, mỗi lần xem ghi nhật ký."""
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
    log_action(admin.username, "Xem liên hệ khẩn cấp", f"{event.slug} BIB {runner.bib}: {runner.full_name} (dashboard)")
    return JSONResponse({"bib": runner.bib, "full_name": runner.full_name,
                         "contact": emergency.public(emergency.get(event.id, runner.id))},
                        headers={"Cache-Control": "no-store"})


@router.post("/events/{slug}/runners/{bib}/pickup", dependencies=[Depends(need("pickup"))])
def admin_pickup(bib: str, received: bool = True, proxy: bool = False, event: Event = Depends(admin_event),
                 admin: AdminUser = Depends(get_admin)):
    """Đánh dấu hoặc huỷ đánh dấu đã nhận áo (khi nhân viên quên quét, hoặc bấm nhầm).
    proxy=True: phát cho người nhận thay mà VĐV đã khai báo trên Không gian Runner."""
    implicit = False
    with database.SessionLocal.begin() as db:
        runner = _find_runner(db, event, bib)
        if received:
            declared = db.get(RunnerProxy, runner.id) if proxy else None
            if proxy and not declared:
                raise HTTPException(400, "VĐV chưa khai báo người nhận thay: chỉ VĐV được nhận.")
            done = db.execute(update(Runner).where(Runner.id == runner.id, Runner.shirt_received_at.is_(None))
                              .values(shirt_received_at=datetime.now())).rowcount
            if not done:
                raise HTTPException(409, "VĐV này đã nhận áo.")
            if declared:
                profile = runners.get_profile(db, runner)
                profile.proxy_name, profile.proxy_phone = declared.name, declared.phone
            conf = db.get(EventSettings, event.id)
            # quy tắc ngầm: nhận Race Kit là coi như đã xác nhận đơn miễn trừ
            if conf and conf.terms and not (runner.terms_accepted_at and runner.terms_accepted_at >= conf.terms_updated_at):
                runner.terms_accepted_at = datetime.now()
                implicit = True
        else:
            runner.shirt_received_at = None
            if profile := db.get(RunnerProfile, runner.id):
                profile.proxy_name = profile.proxy_phone = ""
        db.flush()
        db.refresh(runner)
        result = runner_row(runner, db.get(EventSettings, event.id), db.get(RunnerProfile, runner.id),
                            db.get(RunnerProxy, runner.id))
    if implicit:
        log_action(admin.username, "Ghi nhận xác nhận miễn trừ", f"{event.slug} BIB {result['bib']} (khi nhận Race Kit)")
    log_action(admin.username, "Phát áo" if received else "Huỷ phát áo", f"{event.slug} BIB {result['bib']}" +
               (f", nhận thay: {result['proxy_name']} ({result['proxy_phone']})" if received and result["proxy_name"] else ""))
    return result


@router.get("/events/{slug}/runners/{bib}/photo", dependencies=[Depends(need("runners.view"))])
def runner_photo(bib: str, event: Event = Depends(admin_event)):
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
    path = runners.photo_path(event.id, runner.photo_token) if runner.photo_token else None
    if not path or not path.is_file():
        raise HTTPException(404, "VĐV chưa gửi ảnh.")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/events/{slug}/runners/{bib}/certificate", dependencies=[Depends(need("runners.view"))])
def runner_certificate(bib: str, event: Event = Depends(admin_event)):
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
    path = runners.cert_path(event.id, runner.certificate_file) if runner.certificate_file else None
    if not path or not path.is_file():
        raise HTTPException(404, "VĐV chưa có chứng nhận.")
    return FileResponse(path, filename=f"chung-nhan-{runner.bib}{path.suffix}")


@router.get("/events/{slug}/runners/{bib}/certificate/view", dependencies=[Depends(need("certs"))])
def runner_certificate_view(bib: str, size: Literal["s", "l"] = "s", event: Event = Depends(admin_event)):
    """Ảnh JPEG của chứng nhận đã tạo (dựng từ chính file của VĐV) để xem lại trên dashboard."""
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
    if not runner.certificate_file:
        raise HTTPException(404, "VĐV chưa có chứng nhận.")
    try:
        path = certgen.thumbnail(event.id, runner.certificate_file, size)
    except certgen.CertError as exc:
        raise HTTPException(404, str(exc)) from None
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/events/{slug}/runners/import", dependencies=[Depends(need("runners.import"))])
async def import_runners(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin),
                         file: UploadFile = File()):
    try:
        stats = runners.import_runners(event.slug, await file.read())
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Nhập danh sách VĐV",
               f"{event.slug}: thêm {stats['new']}, cập nhật {stats['updated']} ({file.filename or 'file'})")
    return stats


class FolderRequest(BaseModel):
    folder: str = Field(min_length=1, max_length=500)


@router.post("/events/{slug}/certificates/assign", dependencies=[Depends(need("certs"))])
def assign_certificates(body: FolderRequest, event: Event = Depends(admin_event),
                        admin: AdminUser = Depends(get_admin)):
    try:
        stats = runners.assign_certificates(event.slug, Path(body.folder.strip()))
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Gán chứng nhận", f"{event.slug}: {stats['assigned']} file từ {body.folder.strip()}")
    return {**stats, "no_runner": stats["no_runner"][:50]}


# ---------- E-certificate tự tạo theo mẫu (app/certgen.py) ----------

class CertField(BaseModel):
    """Một dòng thông tin trên chứng nhận: họ tên, số BIB hoặc cự ly; chữ thêm trước/sau (vd. "BIB ")."""
    key: Literal["ho_ten", "bib", "cu_ly"] = "ho_ten"
    prefix: str = Field(default="", max_length=40)
    suffix: str = Field(default="", max_length=40)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    size: float = Field(ge=0.004, le=0.5)
    font: str = Field(min_length=1, max_length=90)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    align: Literal["left", "center", "right"] = "center"
    transform: Literal["none", "upper", "title"] = "none"
    max_width: float = Field(default=0.8, ge=0.02, le=1)
    effect: Literal["none", "outline", "shadow", "sticker"] = "none"
    effect_color: str = Field(default="#1800AD", pattern=r"^#[0-9a-fA-F]{6}$")
    effect_color2: str = Field(default="#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    spacing: float = Field(default=0, ge=-0.05, le=0.5)     # giãn chữ, theo cỡ chữ


class CertLayout(BaseModel):
    fields: list[CertField] = Field(min_length=1, max_length=3)
    output: Literal["pdf", "png", "jpg"] = "pdf"
    dpi: int = Field(default=200, ge=72, le=600)


class CertPreview(CertLayout):
    bib: str = Field(default="", max_length=32)
    longest: bool = False          # xem thử với VĐV có họ tên dài nhất (kiểm tra tên có tràn khung không)
    download: bool = False


class CertGenerate(BaseModel):
    scope: Literal["missing", "auto", "all"] = "missing"
    distance: str = Field(default="", max_length=50)
    only_checked_in: bool = False
    bibs: str = Field(default="", max_length=20000)


def _name_fields(body: CertLayout) -> list[dict]:
    """Mỗi loại thông tin tối đa một dòng, luôn có họ tên."""
    keys = [f.key for f in body.fields]
    if len(set(keys)) != len(keys) or "ho_ten" not in keys:
        raise HTTPException(400, "Mỗi loại thông tin chỉ một dòng và phải có họ tên VĐV.")
    return [certgen.field_from(**f.model_dump()) for f in body.fields]


def _cert_error(exc: certgen.CertError) -> HTTPException:
    return HTTPException(400, str(exc))


def _cert_state(event: Event) -> dict:
    job = certgen.job_status()
    return {"config": certgen.load_config(event.id), "fonts": certgen.list_fonts(), "font_groups": certgen.FONT_GROUPS, "pdf_supported": certgen.pdf_supported(),
            "stats": certgen.stats(event.id), "job": job if job.get("event") == event.slug else None,
            "busy": bool(job.get("running")) and job.get("event") != event.slug}


@router.get("/events/{slug}/certificates/template", dependencies=[Depends(need("certs"))])
def cert_template(event: Event = Depends(admin_event)):
    return _cert_state(event)


@router.post("/events/{slug}/certificates/template", dependencies=[Depends(need("certs"))])
async def cert_upload_template(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin),
                               file: UploadFile = File()):
    data = await file.read()
    try:
        conf = await run_in_threadpool(certgen.set_template, event.id, data, file.filename or "")
    except certgen.CertError as exc:
        raise _cert_error(exc) from None
    log_action(admin.username, "Tải mẫu chứng nhận", f"{event.slug}: {conf['name']} "
               f"({'PDF' if conf['kind'] == 'pdf' else 'ảnh'} {round(conf['width'])}×{round(conf['height'])})")
    return _cert_state(event)


@router.put("/events/{slug}/certificates/template", dependencies=[Depends(need("certs"))])
def cert_save_layout(body: CertLayout, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    try:
        certgen.save_layout(event.id, _name_fields(body), body.output, body.dpi)
    except certgen.CertError as exc:
        raise _cert_error(exc) from None
    # trang tự lưu sau mỗi lần chỉnh: nhật ký ghi tối đa 10 phút một lần cho mỗi người, mỗi sự kiện
    key = (admin.username, event.id)
    if time.monotonic() - _layout_logged.get(key, -1e9) > 600:
        _layout_logged[key] = time.monotonic()
        log_action(admin.username, "Chỉnh bố cục chứng nhận", f"{event.slug}: xuất {body.output.upper()}")
    return _cert_state(event)


@router.delete("/events/{slug}/certificates/template", dependencies=[Depends(need("certs"))])
def cert_delete_template(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    if certgen.delete_template(event.id):
        log_action(admin.username, "Xoá mẫu chứng nhận", event.slug)
    return _cert_state(event)


_layout_logged: dict[tuple[str, int], float] = {}


def _sample_values(event: Event, bib: str, longest: bool = False) -> tuple[dict, str]:
    with database.SessionLocal() as db:
        if longest:   # đếm ký tự bằng Python (LENGTH của MySQL đếm byte, tiếng Việt có dấu bị tính dài hơn)
            rows = db.execute(select(Runner.id, Runner.full_name).where(Runner.event_id == event.id)).all()
            pick = max(rows, key=lambda r: (len(" ".join((r.full_name or "").split())), -r.id), default=None)
            runner = db.get(Runner, pick.id) if pick else None
        elif bib.strip():
            runner = _find_runner(db, event, bib)
        else:
            runner = None
        if runner is None:
            return dict(certgen.SAMPLE), "mau"
        return certgen.runner_values(runner, db.get(RunnerProfile, runner.id)), runner.bib


@router.post("/events/{slug}/certificates/preview", dependencies=[Depends(need("certs"))])
def cert_preview(body: CertPreview, event: Event = Depends(admin_event)):
    """Xem trước bố cục đang chỉnh (chưa cần lưu). download=true: trả file thật theo định dạng xuất."""
    conf = certgen.load_config(event.id)
    if not conf:
        raise HTTPException(400, "Chưa có mẫu chứng nhận: hãy tải mẫu lên trước.")
    conf = {**conf, "fields": _name_fields(body), "output": body.output, "dpi": body.dpi}
    values, name = _sample_values(event, body.bib, body.longest)
    try:
        data = certgen.template_bytes(event.id, conf)
        if body.download:
            content = certgen.render(conf, data, values)
            media = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}[body.output]
            return Response(content, media_type=media, headers={
                "Content-Disposition": f'attachment; filename="chung-nhan-{name}.{body.output}"'})
        return Response(certgen.preview(conf, data, values), media_type="image/png",
                        headers={"Cache-Control": "no-store", "X-Sample-Bib": name,
                                 "X-Sample-Name": quote(values["ho_ten"])})
    except certgen.CertError as exc:
        raise _cert_error(exc) from None


@router.post("/events/{slug}/certificates/generate", dependencies=[Depends(need("certs"))])
def cert_generate(body: CertGenerate, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    bibs = [vision.normalize_bib(b) for b in re.split(r"[\s,;]+", body.bibs) if b.strip()]
    ids = certgen.select_runners(event.id, body.scope, body.distance.strip(), body.only_checked_in, bibs or None)
    if not ids:
        raise HTTPException(400, "Không có VĐV nào cần tạo chứng nhận theo lựa chọn này.")
    scope_text = {"missing": "VĐV chưa có", "auto": "chưa có + tạo lại bản tự tạo", "all": "tất cả (thay cả bản gán tay)"}

    def done(result: dict) -> None:
        log_action(admin.username, "Tạo chứng nhận xong",
                   f"{event.slug}: tạo {result['done']}, bỏ qua {result['skipped']}, lỗi {result['failed']}"
                   + (" (đã dừng)" if result["stopped"] else ""))
    try:
        certgen.start_job(event.id, event.slug, admin.username, ids, body.scope, on_done=done)
    except certgen.CertError as exc:
        raise HTTPException(409, str(exc)) from None
    log_action(admin.username, "Tạo chứng nhận theo mẫu", f"{event.slug}: {len(ids)} VĐV, {scope_text[body.scope]}"
               + (f", cự ly {body.distance}" if body.distance else "") + (", chỉ VĐV đã check-in" if body.only_checked_in else "")
               + (f", {len(bibs)} BIB chỉ định" if bibs else ""))
    return _cert_state(event)


@router.post("/events/{slug}/certificates/generate/stop", dependencies=[Depends(need("certs"))])
def cert_generate_stop(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    job = certgen.job_status()
    if job.get("running") and job.get("event") == event.slug:
        certgen.stop_job()
        log_action(admin.username, "Dừng tạo chứng nhận", event.slug)
    return _cert_state(event)


@router.delete("/events/{slug}/certificates/auto", dependencies=[Depends(need("certs"))])
def cert_remove_auto(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    job = certgen.job_status()
    if job.get("running") and job.get("event") == event.slug:
        raise HTTPException(409, "Đang tạo chứng nhận: hãy dừng lại trước khi gỡ.")
    count = certgen.remove_auto(event.id)
    log_action(admin.username, "Gỡ chứng nhận tự tạo", f"{event.slug}: {count} VĐV")
    return {**_cert_state(event), "removed": count}


@router.post("/events/{slug}/runners/{bib}/certificate/generate", dependencies=[Depends(need("certs"))])
def cert_generate_one(bib: str, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
        runner_id, bib = runner.id, runner.bib
    try:
        certgen.generate_one(event.id, runner_id)
    except certgen.CertError as exc:
        raise _cert_error(exc) from None
    log_action(admin.username, "Tạo chứng nhận theo mẫu", f"{event.slug} BIB {bib}")
    return {"ok": True}


# ---------- Gửi e-certificate qua email (app/certmail.py; SMTP dùng chung với email báo BIB) ----------

class CertMailTemplate(BaseModel):
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)
    attach: bool = True
    no_reply: bool = True
    no_reply_to: str = Field("", max_length=200)


class CertMailTest(CertMailTemplate):
    to: str = Field(max_length=200)


class CertMailSend(BaseModel):
    scope: Literal["unsent", "all"] = "unsent"
    bibs: list[str] = Field(default_factory=list, max_length=5000)


def _mail_state(event: Event, admin: AdminUser) -> dict:
    from . import certmail, mailer
    conf = mailer.smtp_config()
    job = certmail.job_status()
    return {"template": certmail.load_template(event.id),
            "fields": [{"key": k, "label": v} for k, v in certmail.FIELDS.items()],
            "counts": certmail.counts(event.id),
            "survey_required": surveys.required(event.id),
            "smtp": {"ready": bool(conf["host"] and conf["from"]), "host": conf["host"], "from": conf["from"],
                     "from_name": conf["from_name"], "can_edit": admin_is_system(admin),
                     "no_reply_default": certmail.no_reply_address(conf, {})},
            "public_url": bool(settings.public_url),
            "job": job if job.get("event") == event.slug else None,
            "busy": bool(job.get("running")) and job.get("event") != event.slug}


def admin_is_system(admin: AdminUser) -> bool:
    with database.SessionLocal() as db:
        return permissions.is_system_admin(db, admin)


def _mail_error(exc: Exception) -> HTTPException:
    import smtplib
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return HTTPException(400, "Máy chủ SMTP từ chối đăng nhập: kiểm tra tài khoản và mật khẩu (Gmail cần App Password).")
    if isinstance(exc, (smtplib.SMTPException, OSError)):
        return HTTPException(400, f"Không gửi được: {exc}")
    return HTTPException(400, str(exc))


@router.get("/events/{slug}/certificates/mail", dependencies=[Depends(need("certs"))])
def cert_mail(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    return _mail_state(event, admin)


@router.put("/events/{slug}/certificates/mail", dependencies=[Depends(need("certs"))])
def cert_mail_save(body: CertMailTemplate, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    from . import certmail
    try:
        certmail.save_template(event.id, body.subject, body.body, body.attach, body.no_reply, body.no_reply_to)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Cập nhật mẫu email chứng nhận", f"{event.slug}: {body.subject[:150]}")
    return _mail_state(event, admin)


@router.delete("/events/{slug}/certificates/mail", dependencies=[Depends(need("certs"))])
def cert_mail_reset(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    from . import certmail
    certmail.reset_template(event.id)
    log_action(admin.username, "Khôi phục mẫu email chứng nhận mặc định", event.slug)
    return _mail_state(event, admin)


@router.post("/events/{slug}/certificates/mail/preview", dependencies=[Depends(need("certs"))])
def cert_mail_preview(body: CertMailTemplate, event: Event = Depends(admin_event)):
    from . import certmail
    try:
        subject, text = certmail.render(body.subject, body.body, certmail.sample_values(event.name, event.slug))
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    from . import mailer
    reply = certmail.no_reply_address(mailer.smtp_config(), body.model_dump()) if body.no_reply else ""
    if body.no_reply:
        text = text.rstrip() + "\n\n---\n" + certmail.NO_REPLY_NOTE
    return {"subject": subject, "text": text, "reply_to": reply}


@router.post("/events/{slug}/certificates/mail/test", dependencies=[Depends(need("certs"))])
def cert_mail_test(body: CertMailTest, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    from . import certmail
    to = body.to.strip()
    if not re.fullmatch(EMAIL, to):
        raise HTTPException(400, "Email nhận thử không hợp lệ.")
    try:
        certmail.send_sample(event.id, to, body.subject, body.body, body.attach, body.no_reply, body.no_reply_to)
    except Exception as exc:   # lỗi SMTP / mẫu: báo thẳng cho người dùng
        raise _mail_error(exc) from None
    log_action(admin.username, "Gửi thử email chứng nhận", f"{event.slug} → {to}")
    return {"ok": True}


@router.post("/events/{slug}/certificates/mail/send", dependencies=[Depends(need("certs"))])
def cert_mail_send(body: CertMailSend, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    from . import certmail
    bibs = [vision.normalize_bib(b) for b in body.bibs if b.strip()]
    ids = certmail.pick(event.id, body.scope, bibs or None)
    if not ids:
        raise HTTPException(400, "Không có VĐV nào cần gửi (cần có chứng nhận và email hợp lệ).")

    def done(result: dict) -> None:
        log_action(admin.username, "Gửi email chứng nhận xong",
                   f"{event.slug}: gửi {result['sent']}/{result['total']}, lỗi {result['failed']}"
                   + (" (đã dừng)" if result["stopped"] else "") + (f" – {result['error']}" if result["error"] else ""))
    try:
        certmail.start_job(event.id, event.slug, admin.username, ids, on_done=done)
    except runners.RunnerDataError as exc:
        raise HTTPException(409 if "chưa xong" in str(exc) else 400, str(exc)) from None
    log_action(admin.username, "Gửi email chứng nhận", f"{event.slug}: {len(ids)} VĐV"
               + (f" (chọn {len(bibs)} BIB)" if bibs else " (gửi lại tất cả)" if body.scope == "all" else " (chưa gửi)"))
    return _mail_state(event, admin)


@router.post("/events/{slug}/certificates/mail/stop", dependencies=[Depends(need("certs"))])
def cert_mail_stop(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    from . import certmail
    job = certmail.job_status()
    if job.get("running") and job.get("event") == event.slug:
        certmail.stop_job()
        log_action(admin.username, "Dừng gửi email chứng nhận", event.slug)
    return _mail_state(event, admin)


@router.post("/events/{slug}/runners/{bib}/certificate/send", dependencies=[Depends(need("certs"))])
def cert_send_one(bib: str, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    from . import certmail
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
        runner_id, bib = runner.id, runner.bib
    try:
        to = certmail.send_one(event.id, runner_id)
    except Exception as exc:
        raise _mail_error(exc) from None
    log_action(admin.username, "Gửi email chứng nhận", f"{event.slug} BIB {bib} → {to}")
    return {"ok": True, "to": to}


# ---------- Minh chứng hoàn thành (app/proofs.py): VĐV gửi ảnh, admin duyệt rồi mới nhận chứng nhận ----------

class ProofSettings(BaseModel):
    required: bool


class ProofReview(BaseModel):
    action: Literal["approve", "reject", "reopen"]
    reason: str = Field(default="", max_length=300)
    notify: bool = True


class ProofBulk(BaseModel):
    bibs: list[str] = Field(min_length=1, max_length=500)
    notify: bool = True


def _proof_counts(event: Event) -> dict:
    from . import proofs
    with database.SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(Runner).where(Runner.event_id == event.id)) or 0
    counts = {"pending": 0, "approved": 0, "rejected": 0}
    data = proofs.all_for_event(event.id)
    for proof in data.values():
        counts[proof["s"]] += 1
    # đã nhận huy chương ở vạch đích: mở chứng nhận không cần minh chứng (không tính người đã được duyệt)
    medal = {rid for rid in proofs.medal_ids(event.id) if (data.get(rid) or {}).get("s") != "approved"}
    return {**counts, "medal": len(medal), "none": total - sum(counts.values()) - len(medal - data.keys()),
            "total": total}


@router.get("/events/{slug}/proofs", dependencies=[Depends(need("certs"))])
def proof_list(event: Event = Depends(admin_event), status: Literal["pending", "approved", "rejected", "all"] = "pending",
               q: str = "", page: int = 1):
    from . import proofs
    data = proofs.all_for_event(event.id)
    ids = [rid for rid, p in data.items() if status == "all" or p["s"] == status]
    stmt = (select(Runner, RunnerProfile.email).outerjoin(RunnerProfile, RunnerProfile.runner_id == Runner.id)
            .where(Runner.id.in_(ids)) if ids else None)
    rows = []
    if stmt is not None:
        q = q.strip()[:100]
        if q:
            stmt = stmt.where(or_(Runner.bib == vision.normalize_bib(q),
                                  Runner.full_name.like(runners.name_like(q), escape="\\")))
        with database.SessionLocal() as db:
            rows = db.execute(stmt).all()
    # chờ duyệt: gửi trước duyệt trước; còn lại: mới xử lý lên đầu
    key = (lambda r: data[r[0].id].get("at") or "") if status == "pending" else (lambda r: data[r[0].id].get("rv") or data[r[0].id].get("at") or "")
    rows.sort(key=key, reverse=status != "pending")
    size = 24
    pages = max(1, -(-len(rows) // size))
    page = min(max(page, 1), pages)
    medals = proofs.medal_ids(event.id)
    items = [{"bib": r.bib, "full_name": r.full_name, "distance": r.distance, "email": (email or "").strip(),
              "certificate": bool(r.certificate_file), **proofs.public(data[r.id], r.id in medals)}
             for r, email in rows[(page - 1) * size: page * size]]
    return {"required": proofs.required(event.id), "counts": _proof_counts(event), "items": items,
            "total": len(rows), "page": page, "pages": pages, "reasons": list(proofs.REASONS)}


@router.put("/events/{slug}/proofs/settings", dependencies=[Depends(need("certs"))])
def proof_settings(body: ProofSettings, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    from . import proofs
    proofs.set_required(event.id, body.required)
    log_action(admin.username, "Bật yêu cầu minh chứng hoàn thành" if body.required else "Tắt yêu cầu minh chứng hoàn thành",
               event.slug)
    return {"required": body.required, "counts": _proof_counts(event)}


@router.get("/events/{slug}/proofs/{bib}/{index}", dependencies=[Depends(need("certs"))])
def proof_file(bib: str, index: int, event: Event = Depends(admin_event)):
    from . import proofs
    with database.SessionLocal() as db:
        runner_id = _find_runner(db, event, bib).id
    try:
        path = proofs.file_of(event.id, runner_id, index)
    except proofs.ProofError as exc:
        raise HTTPException(404, str(exc)) from None
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


def _review_one(event: Event, admin: AdminUser, bib: str, action: str, reason: str, notify: bool) -> dict:
    from . import proofs
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
        runner_id, bib = runner.id, runner.bib
    status = {"approve": "approved", "reject": "rejected", "reopen": "pending"}[action]
    try:
        proofs.review(event.id, runner_id, status, admin.username, reason)
    except proofs.ProofError as exc:
        raise HTTPException(400, str(exc)) from None
    notes = []
    if action == "approve":
        try:
            notes.append(proofs.make_certificate(event.id, runner_id))
        except certgen.CertError as exc:
            notes.append(f"chưa tạo được chứng nhận: {exc}")
    if notify and action != "reopen":
        def done(ok: bool, info: str) -> None:
            log_action(admin.username, "Email minh chứng " + ("đã gửi" if ok else "lỗi"), f"{event.slug} BIB {bib}: {info}")
        with database.SessionLocal() as db:
            has_cert = bool(db.get(Runner, runner_id).certificate_file)
        if action == "approve" and not has_cert:
            notes.append("chưa gửi email vì chưa có chứng nhận")
        elif action == "approve" and not surveys.can_download(event.id, runner_id):
            notes.append("chưa gửi email vì VĐV chưa làm khảo sát (làm xong là tải được ở Không gian Runner)")
        elif proofs.notify_async(event.id, runner_id, action == "approve", reason, on_done=done):
            notes.append("đang gửi email")
        else:
            notes.append("không gửi email (chưa cấu hình SMTP hoặc VĐV không có email)")
    label = {"approve": "Duyệt minh chứng", "reject": "Từ chối minh chứng", "reopen": "Đặt lại chờ duyệt minh chứng"}[action]
    log_action(admin.username, label, f"{event.slug} BIB {bib}" + (f": {reason}" if action == "reject" else "")
               + (f" ({'; '.join(notes)})" if notes else ""))
    return {"bib": bib, "notes": notes}


@router.post("/events/{slug}/proofs/{bib}", dependencies=[Depends(need("certs"))])
def proof_review(bib: str, body: ProofReview, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    result = _review_one(event, admin, bib, body.action, body.reason, body.notify)
    return {**result, "counts": _proof_counts(event)}


@router.post("/events/{slug}/proofs-approve", dependencies=[Depends(need("certs"))])
def proof_approve_many(body: ProofBulk, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    """Duyệt nhiều VĐV đang chờ (bỏ qua người không ở trạng thái chờ duyệt)."""
    from . import proofs
    data = proofs.all_for_event(event.id)
    done, skipped = [], []
    for bib in body.bibs[:500]:
        with database.SessionLocal() as db:
            runner = db.scalar(select(Runner).where(Runner.event_id == event.id, Runner.bib == vision.normalize_bib(bib)))
        if not runner or (data.get(runner.id) or {}).get("s") != "pending":
            skipped.append(bib)
            continue
        done.append(_review_one(event, admin, runner.bib, "approve", "", body.notify)["bib"])
    return {"approved": done, "skipped": skipped, "counts": _proof_counts(event)}


# ---------- Khảo sát trước khi nhận chứng nhận (app/surveys.py): VĐV làm ở Không gian Runner, kết quả xem ở đây ----------

class SurveyConfigBody(BaseModel):
    config: dict


class SurveySettings(BaseModel):
    required: bool


SurveyFilter = Literal["all", "done", "none"]
# Mục Khảo sát (app/surveys.py): xem cần survey.view, thay đổi cần survey.manage
SURVEY_VIEW = [Depends(need("survey.view", "survey.manage"))]
SURVEY_MANAGE = [Depends(need("survey.manage"))]


def _survey_state(event: Event, distance: str = "") -> dict:
    conf, saved = surveys.load_config(event.id)
    return {"required": surveys.required(event.id), "config": conf, "saved": saved, "default": surveys.DEFAULT,
            "other": surveys.OTHER, "results": surveys.results(event.id, distance[:50]),
            "distances": surveys.by_distance(event.id)}


@router.get("/events/{slug}/survey", dependencies=SURVEY_VIEW)
def survey_state(event: Event = Depends(admin_event), distance: str = ""):
    return _survey_state(event, distance)


@router.put("/events/{slug}/survey", dependencies=SURVEY_MANAGE)
def survey_save(body: SurveyConfigBody, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    try:
        conf = surveys.save_config(event.id, body.config, admin.username)
    except surveys.SurveyError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Sửa bộ câu hỏi khảo sát", f"{event.slug}: {len(conf['questions'])} câu")
    return _survey_state(event)


@router.put("/events/{slug}/survey/settings", dependencies=SURVEY_MANAGE)
def survey_settings(body: SurveySettings, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    surveys.set_required(event.id, body.required)
    log_action(admin.username, "Bật khảo sát trước khi nhận chứng nhận" if body.required
               else "Tắt khảo sát trước khi nhận chứng nhận", event.slug)
    return _survey_state(event)


@router.get("/events/{slug}/survey.csv", dependencies=SURVEY_VIEW)
def survey_export(event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin), distance: str = ""):
    distance = distance[:50]
    data, count = surveys.export_csv(event.id, distance)
    log_action(admin.username, "Xuất kết quả khảo sát", f"{event.slug}{f' ({distance})' if distance else ''}: {count} dòng")
    tail = f"-{re.sub(r'[^0-9A-Za-z]+', '', distance)}" if distance else ""
    name = f"khao-sat-{event.slug}{tail}-{datetime.now():%Y%m%d-%H%M}.csv"
    return Response(data, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/events/{slug}/survey/runners", dependencies=SURVEY_VIEW)
def survey_runners(event: Event = Depends(admin_event), status: SurveyFilter = "all", q: str = "", distance: str = "",
                   page: int = 1):
    """Từng VĐV: đã / chưa gửi khảo sát, lúc gửi, chứng nhận đang mở hay bị khoá vì chưa khảo sát."""
    return {**surveys.runner_list(event.id, status, q, distance[:50], page), "required": surveys.required(event.id)}


@router.get("/events/{slug}/survey/runners/{bib}", dependencies=SURVEY_VIEW)
def survey_answers(bib: str, event: Event = Depends(admin_event)):
    """Phiếu trả lời của một VĐV."""
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
        info = {"bib": runner.bib, "full_name": runner.full_name, "distance": runner.distance or ""}
        runner_id = runner.id
    sheet = surveys.answer_sheet(event.id, runner_id)
    if sheet is None:
        raise HTTPException(404, f"BIB {info['bib']} chưa gửi khảo sát.")
    return {**info, **sheet}


@router.delete("/events/{slug}/survey/runners/{bib}", dependencies=SURVEY_MANAGE)
def survey_reset(bib: str, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    """Cho VĐV làm lại khảo sát: xoá câu trả lời; đang bắt buộc khảo sát thì chứng nhận khoá lại đến khi gửi lại."""
    with database.SessionLocal() as db:
        runner = _find_runner(db, event, bib)
        runner_id, label = runner.id, f"BIB {runner.bib} - {runner.full_name}"
    if not surveys.reset(event.id, runner_id):
        raise HTTPException(409, f"{label} chưa gửi khảo sát (hoặc vừa được cho làm lại).")
    log_action(admin.username, "Cho VĐV làm lại khảo sát", f"{event.slug}: {label}")
    return {"ok": True, "required": surveys.required(event.id)}


CertRunnerFilter = Literal["all", "no_cert", "cert", "unsent", "sent", "no_email"]


@router.get("/events/{slug}/certificates/runners", dependencies=[Depends(need("certs"))])
def cert_runners(event: Event = Depends(admin_event), q: str = "", status: CertRunnerFilter = "all", page: int = 1):
    """Danh sách VĐV cho trang E-certificate: chứng nhận và trạng thái gửi email của từng người."""
    from . import certmail
    stmt = (select(Runner, RunnerProfile.email).outerjoin(RunnerProfile, RunnerProfile.runner_id == Runner.id)
            .where(Runner.event_id == event.id))
    q = q.strip()[:100]
    if q:
        stmt = stmt.where(or_(Runner.bib == vision.normalize_bib(q),
                              Runner.full_name.like(runners.name_like(q), escape="\\"),
                              RunnerProfile.email.like(f"%{q}%")))
    with database.SessionLocal() as db:
        rows = db.execute(stmt.order_by(Runner.bib)).all()
    sent = certmail.sent_map(event.id)
    from . import proofs
    proof_on, proof_of = proofs.required(event.id), proofs.all_for_event(event.id)
    medals = proofs.medal_ids(event.id) if proof_on else set()
    survey_on = surveys.required(event.id)
    survey_done = surveys.done_ids(event.id) if survey_on else set()
    items = []
    for r, email in rows:
        email = (email or "").strip()
        valid = bool(certmail.EMAIL_RE.fullmatch(email))
        state = certmail.sent_state(r, sent.get(r.id))
        kind = "none" if not r.certificate_file else "auto" if certgen.is_auto(r.certificate_file) else "manual"
        keep = {"all": True, "no_cert": kind == "none", "cert": kind != "none",
                "unsent": kind != "none" and valid and state != "sent", "sent": state != "none",
                "no_email": not valid}[status]
        if keep:
            items.append({"bib": r.bib, "full_name": r.full_name, "distance": r.distance, "email": email,
                          "email_valid": valid, "cert": kind, "mail": state,
                          "proof": ("" if not proof_on else "medal" if r.id in medals
                                    and (proof_of.get(r.id) or {}).get("s") != "approved"
                                    else (proof_of.get(r.id) or {}).get("s", "none")),
                          "survey": "" if not survey_on else "done" if r.id in survey_done else "none",
                          "mail_at": (sent.get(r.id) or {}).get("at")})
    size = 50
    pages = max(1, -(-len(items) // size))
    page = min(max(page, 1), pages)
    shown = items[(page - 1) * size: page * size]
    files = {r.bib: r.certificate_file for r, _ in rows}
    for item in shown:     # lúc tạo chứng nhận (giờ ghi file), dùng làm phiên bản ảnh xem lại
        path = runners.cert_path(event.id, files[item["bib"]]) if files[item["bib"]] else None
        try:
            item["cert_at"] = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds") if path else None
        except OSError:
            item["cert_at"] = None
    return {"items": shown, "total": len(items), "page": page, "pages": pages}


@router.post("/certificates/fonts", dependencies=[Depends(need("certs", "cert.batches"))])
async def cert_upload_font(admin: AdminUser = Depends(get_admin), file: UploadFile = File()):
    try:
        font = certgen.save_font(await file.read(), file.filename or "")
    except certgen.CertError as exc:
        raise _cert_error(exc) from None
    log_action(admin.username, "Tải font chứng nhận", font["name"])
    return {"font": font, "fonts": certgen.list_fonts()}


@router.get("/certificates/fonts/{key}/sample", dependencies=[Depends(need("certs", "cert.batches"))])
def cert_font_sample(key: str):
    try:
        data = certgen.font_sample(key)
    except certgen.CertError as exc:
        raise HTTPException(404, str(exc)) from None
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/certificates/fonts/{key}/file", dependencies=[Depends(need("certs", "cert.batches"))])
def cert_font_file(key: str):
    try:
        data, ascent, descent = certgen.font_file(key)
    except certgen.CertError as exc:
        raise HTTPException(404, str(exc)) from None
    return Response(data, media_type="application/octet-stream",
                    headers={"Cache-Control": "private, max-age=86400", "X-Font-Ascent": str(ascent),
                             "X-Font-Descent": str(descent)})


@router.get("/events/{slug}/certificates/background", dependencies=[Depends(need("certs"))])
def cert_background(event: Event = Depends(admin_event)):
    conf = certgen.load_config(event.id)
    if not conf:
        raise HTTPException(404, "Chưa có mẫu chứng nhận.")
    try:
        png = certgen.background(conf, certgen.template_bytes(event.id, conf))
    except certgen.CertError as exc:
        raise _cert_error(exc) from None
    return Response(png, media_type="image/png")


@router.get("/events/{slug}/certificates/sample", dependencies=[Depends(need("certs"))])
def cert_sample(event: Event = Depends(admin_event), bib: str = "", longest: bool = False):
    """Thông tin để xem thử: VĐV theo BIB, VĐV có họ tên dài nhất, hoặc dữ liệu mẫu."""
    values, name = _sample_values(event, bib[:32], longest)
    return {"values": {k: values.get(k, "") for k in certgen.FIELD_KEYS}, "bib": name}


@router.delete("/certificates/fonts/{name}", dependencies=[Depends(need("certs", "cert.batches"))])
def cert_delete_font(name: str, admin: AdminUser = Depends(get_admin)):
    if not certgen.delete_font(name):
        raise HTTPException(404, "Không tìm thấy font.")
    log_action(admin.username, "Xoá font chứng nhận", name)
    return {"fonts": certgen.list_fonts()}


@router.post("/events/{slug}/runner-photos/export", dependencies=[Depends(need("certs"))])
def export_runner_photos(body: FolderRequest, event: Event = Depends(admin_event),
                         admin: AdminUser = Depends(get_admin)):
    out = Path(body.folder.strip()).resolve()
    for protected in (settings.media_dir, settings.upload_dir, settings.cert_dir, Path(event.source_dir)):
        if out.is_relative_to(protected.resolve()):
            raise HTTPException(400, "Chọn thư mục khác: thư mục này do hệ thống quản lý.")
    count = runners.export_photos(event.slug, out)
    log_action(admin.username, "Xuất ảnh VĐV", f"{event.slug}: {count} ảnh vào {out}")
    return {"count": count, "folder": str(out)}


# ---------- Điều khoản và phát áo ----------

class TermsRequest(BaseModel):
    text: str = Field(max_length=30000)


class PickupSwitch(BaseModel):
    open: bool


@router.get("/events/{slug}/terms", dependencies=[Depends(need("terms"))])
def get_terms(event: Event = Depends(admin_event)):
    conf = _conf(event)
    return {"text": conf.terms if conf else "", "updated_at": _time(conf.terms_updated_at) if conf else None,
            "pickup_open": features.pickup_ready(event.id, conf), "secret_key": bool(settings.secret_key)}


@router.put("/events/{slug}/terms", dependencies=[Depends(need_system_admin)])
def put_terms(body: TermsRequest, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    try:
        runners.set_terms(event.slug, body.text)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Cập nhật điều khoản", event.slug)
    return get_terms(event)


@router.put("/events/{slug}/pickup", dependencies=[Depends(need("terms"))])
def put_pickup(body: PickupSwitch, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    """Mở/đóng nhận racekit. Nhân viên quầy đăng nhập bằng tài khoản dashboard có quyền phát áo."""
    try:
        runners.set_pickup(event.slug, body.open)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Mở nhận racekit" if body.open else "Đóng nhận racekit", event.slug)
    return get_terms(event)


class GeoFence(BaseModel):
    on: bool
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    radius_m: int = Field(3000, ge=100, le=50000)


@router.get("/events/{slug}/geo", dependencies=[Depends(need("terms"))])
def get_geo(event: Event = Depends(admin_event)):
    """Giới hạn vị trí trang quầy: máy nhân viên phải ở trong bán kính quanh điểm phát mới quét được."""
    return features.geo_fence(event.id)


@router.put("/events/{slug}/geo", dependencies=[Depends(need("terms"))])
def put_geo(body: GeoFence, event: Event = Depends(admin_event), admin: AdminUser = Depends(get_admin)):
    try:
        fence = features.set_geo_fence(event.id, body.on, body.lat, body.lng, body.radius_m)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    where = f"{fence['lat']},{fence['lng']}" if fence["lat"] is not None else "chưa có toạ độ"
    log_action(admin.username, "Bật giới hạn vị trí quầy" if body.on else "Tắt giới hạn vị trí quầy",
               f"{event.slug} {where} bán kính {fence['radius_m']} m")
    return fence


# ---------- Tài khoản admin và nhật ký ----------

class AdminCreate(BaseModel):
    username: str = Field(max_length=64)
    full_name: str = Field("", max_length=200)
    password: str = Field(max_length=200)
    role_id: int | None = None


class AdminUpdate(BaseModel):
    full_name: str | None = Field(None, max_length=200)
    is_active: bool | None = None
    password: str | None = Field(None, max_length=200)
    role_id: int | None = None


def check_password(password: str) -> None:
    if len(password) < 8:
        raise HTTPException(400, "Mật khẩu cần ít nhất 8 ký tự.")


@router.get("/admins", dependencies=[Depends(need("admins"))])
def list_admins(_admin: AdminUser = Depends(get_admin)):
    with database.SessionLocal() as db:
        return [admin_json(a, db) for a in db.scalars(select(AdminUser).order_by(AdminUser.username))]


@router.post("/admins", dependencies=[Depends(need("admins"))])
def create_admin(body: AdminCreate, admin: AdminUser = Depends(get_admin)):
    username = body.username.strip().lower()
    if not re.fullmatch(USERNAME, username):
        raise HTTPException(400, "Tên đăng nhập 3-64 ký tự: chữ thường không dấu, số, dấu chấm, gạch ngang, gạch dưới.")
    check_password(body.password)
    with database.SessionLocal.begin() as db:
        if db.scalar(select(AdminUser.id).where(AdminUser.username == username)):
            raise HTTPException(409, f"Đã có tài khoản '{username}'.")
        # không chọn vai trò thì cho quyền thấp nhất, không bao giờ mặc định là Quản trị viên
        role = _role(db, body.role_id) if body.role_id else db.scalar(
            select(AdminRole).where(AdminRole.name == "Chỉ xem"))
        if not role:
            raise HTTPException(400, "Hãy chọn vai trò cho tài khoản.")
        new = AdminUser(username=username, full_name=body.full_name.strip(), password_hash=hash_code(body.password))
        db.add(new)
        db.flush()
        db.add(AdminUserRole(admin_id=new.id, role_id=role.id))
        db.flush()
        result = admin_json(new, db)
    log_action(admin.username, "Tạo tài khoản admin", f"{username} (vai trò {result['role']})")
    return result


def _role(db, role_id: int) -> AdminRole:
    role = db.get(AdminRole, role_id)
    if not role:
        raise HTTPException(404, "Không tìm thấy vai trò.")
    return role


@router.patch("/admins/{admin_id}")
def edit_admin(admin_id: int, body: AdminUpdate, request: Request, admin: AdminUser = Depends(get_admin)):
    changes = []
    with database.SessionLocal.begin() as db:
        # ai cũng tự đổi được mật khẩu của mình; việc khác cần quyền quản lý tài khoản
        only_own_password = (admin_id == admin.id and body.full_name is None and body.is_active is None
                             and body.role_id is None)
        if not only_own_password and "admins" not in permissions.permissions_of(db, admin):
            raise HTTPException(403, 'Tài khoản của bạn không có quyền "Tài khoản, vai trò & ma trận quyền".')
        target = db.get(AdminUser, admin_id)
        if not target:
            raise HTTPException(404, "Không tìm thấy tài khoản.")
        if body.full_name is not None and body.full_name.strip() != target.full_name:
            target.full_name = body.full_name.strip()
            changes.append("đổi họ tên")
        if body.is_active is not None and body.is_active != target.is_active:
            if not body.is_active and target.id == admin.id:
                raise HTTPException(400, "Không thể tự khoá tài khoản đang dùng.")
            target.is_active = body.is_active
            changes.append("mở khoá" if body.is_active else "khoá")
        if body.role_id is not None and body.role_id != (permissions.role_of(db, target.id) or AdminRole()).id:
            role = _role(db, body.role_id)
            db.merge(AdminUserRole(admin_id=target.id, role_id=role.id))
            changes.append(f"đổi vai trò thành {role.name}")
        if body.password:
            check_password(body.password)
            target.password_hash = hash_code(body.password)
            changes.append("đặt lại mật khẩu")
        db.flush()
        if changes and permissions.active_managers(db) == 0:
            raise HTTPException(400, "Phải còn ít nhất một tài khoản đang hoạt động có quyền quản lý tài khoản.")
        result = admin_json(target, db)
    if "khoá" in changes or "đặt lại mật khẩu" in changes:
        # đăng xuất mọi phiên của tài khoản đó, trừ phiên đang thao tác khi tự đổi mật khẩu
        current = request.headers.get("x-admin-session", "")
        keep = request.app.state.admin_sessions.get(current) if admin_id == admin.id else None
        request.app.state.admin_sessions.drop(lambda v: v["admin_id"] == admin_id and v is not keep)
    if changes:
        log_action(admin.username, "Sửa tài khoản admin", f"{result['username']}: {', '.join(changes)}")
    return result


def _log_query(username: str, q: str, since: str, until: str):
    stmt = select(AdminLog)
    if username:
        stmt = stmt.where(AdminLog.username == username)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(AdminLog.action.like(like), AdminLog.detail.like(like)))
    for value, op in ((since, "ge"), (until, "le")):
        if value:
            try:
                day = datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(400, "Ngày không hợp lệ (dạng YYYY-MM-DD).") from None
            stmt = stmt.where(AdminLog.created_at >= day if op == "ge"
                              else AdminLog.created_at < day.replace(hour=23, minute=59, second=59))
    return stmt


def _log_row(r: AdminLog) -> dict:
    return {"at": _time(r.created_at), "username": r.username, "action": r.action, "detail": r.detail}


@router.get("/logs", dependencies=[Depends(need("logs"))])
def logs(username: str = "", q: str = "", since: str = "", until: str = "", page: int = 1, limit: int = 100):
    limit, page = max(1, min(limit, 500)), max(1, min(page, 10000))
    stmt = _log_query(username[:64], q[:100], since[:10], until[:10])
    with database.SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.order_by(AdminLog.id.desc()).offset((page - 1) * limit).limit(limit)).all()
        users = db.scalars(select(AdminLog.username).distinct().order_by(AdminLog.username)).all()
    return {"total": total, "page": page, "pages": max(1, -(-total // limit)),
            "results": [_log_row(r) for r in rows], "usernames": users}


@router.get("/logs.csv")
def export_logs(username: str = "", q: str = "", since: str = "", until: str = "",
                admin: AdminUser = Depends(need("logs"))):
    with database.SessionLocal() as db:
        rows = db.scalars(_log_query(username[:64], q[:100], since[:10], until[:10])
                          .order_by(AdminLog.id.desc()).limit(50000)).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Thời gian", "Tài khoản", "Thao tác", "Chi tiết"])
    for r in rows:
        writer.writerow([r.created_at.strftime("%Y-%m-%d %H:%M:%S"), r.username, r.action, r.detail])
    log_action(admin.username, "Xuất nhật ký", f"{len(rows)} dòng")
    name = f"nhat-ky-{datetime.now():%Y%m%d-%H%M}.csv"
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------- Vai trò & ma trận quyền ----------

class RoleBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=300)
    permissions: list[str] = Field(default_factory=list, max_length=50)


def role_json(db, role: AdminRole) -> dict:
    members = db.scalar(select(func.count()).select_from(AdminUserRole).where(AdminUserRole.role_id == role.id))
    if role.is_system:   # tài khoản chưa gán vai trò cũng là Quản trị viên
        members += db.scalar(select(func.count(AdminUser.id)).where(
            AdminUser.id.not_in(select(AdminUserRole.admin_id))))
    return {"id": role.id, "name": role.name, "description": role.description, "is_system": role.is_system,
            "permissions": permissions.ALL if role.is_system else permissions.parse(role.permissions),
            "members": members}


def _clean_permissions(values: list[str]) -> list[str]:
    unknown = [v for v in values if v not in permissions.PERMISSIONS]
    if unknown:
        raise HTTPException(400, f"Không có quyền: {', '.join(unknown)}")
    return [p for p in permissions.ALL if p in values]


@router.get("/roles", dependencies=[Depends(need("admins"))])
def list_roles():
    with database.SessionLocal() as db:
        roles = [role_json(db, r) for r in db.scalars(select(AdminRole).order_by(AdminRole.is_system.desc(),
                                                                                    AdminRole.id))]
    catalog = [{"key": k, "name": name, "group": group} for k, (name, group) in permissions.PERMISSIONS.items()]
    return {"roles": roles, "permissions": catalog}


@router.post("/roles")
def create_role(body: RoleBody, admin: AdminUser = Depends(need("admins"))):
    perms = _clean_permissions(body.permissions)
    with database.SessionLocal.begin() as db:
        if db.scalar(select(AdminRole.id).where(AdminRole.name == body.name.strip())):
            raise HTTPException(409, f"Đã có vai trò '{body.name.strip()}'.")
        role = AdminRole(name=body.name.strip(), description=body.description.strip(), permissions=",".join(perms))
        db.add(role)
        db.flush()
        result = role_json(db, role)
    log_action(admin.username, "Tạo vai trò", f"{result['name']}: {', '.join(perms) or 'không quyền nào'}")
    return result


@router.put("/roles/{role_id}")
def edit_role(role_id: int, body: RoleBody, admin: AdminUser = Depends(need("admins"))):
    perms = _clean_permissions(body.permissions)
    with database.SessionLocal.begin() as db:
        role = _role(db, role_id)
        if role.is_system:
            raise HTTPException(400, "Vai trò Quản trị viên luôn đủ quyền, không sửa được.")
        name = body.name.strip()
        if name != role.name and db.scalar(select(AdminRole.id).where(AdminRole.name == name)):
            raise HTTPException(409, f"Đã có vai trò '{name}'.")
        before = permissions.parse(role.permissions)
        role.name, role.description, role.permissions = name, body.description.strip(), ",".join(perms)
        db.flush()
        if permissions.active_managers(db) == 0:
            raise HTTPException(400, "Phải còn ít nhất một tài khoản đang hoạt động có quyền quản lý tài khoản.")
        result = role_json(db, role)
    added = [p for p in perms if p not in before]
    removed = [p for p in before if p not in perms]
    detail = "; ".join(x for x in (f"thêm {', '.join(added)}" if added else "",
                                   f"bỏ {', '.join(removed)}" if removed else "") if x)
    log_action(admin.username, "Sửa vai trò", f"{result['name']}" + (f": {detail}" if detail else ""))
    return result


@router.delete("/roles/{role_id}")
def delete_role(role_id: int, admin: AdminUser = Depends(need("admins"))):
    with database.SessionLocal.begin() as db:
        role = _role(db, role_id)
        if role.is_system:
            raise HTTPException(400, "Không xoá được vai trò Quản trị viên.")
        if db.scalar(select(func.count()).select_from(AdminUserRole).where(AdminUserRole.role_id == role.id)):
            raise HTTPException(409, "Vai trò đang được gán cho tài khoản. Hãy đổi vai trò các tài khoản đó trước.")
        name = role.name
        db.delete(role)
    log_action(admin.username, "Xoá vai trò", name)
    return {"ok": True}


# ---------- Bật/tắt chức năng, ẩn/hiện nội dung landing ----------

@router.get("/events/{slug}/features")
def get_features(event: Event = Depends(admin_event)):
    return {"values": features.load(event.id), "catalog": features.describe()}


@router.put("/events/{slug}/features")
def put_features(body: dict[str, bool], event: Event = Depends(admin_event),
                 admin: AdminUser = Depends(need("landing"))):
    before = features.load(event.id)
    try:
        values = features.save(event.id, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    changed = [f"{'bật' if values[k] else 'tắt'} {features.FEATURES[k][0]}" for k in body if before[k] != values[k]]
    if changed:
        log_action(admin.username, "Bật/tắt chức năng", f"{event.slug}: {', '.join(changed)}")
    return {"values": values, "catalog": features.describe()}


# ---------- Email (SMTP): chỉ Quản trị viên ----------

class SmtpBody(BaseModel):
    host: str = Field("", max_length=200)
    port: int = Field(587, ge=1, le=65535)
    ssl: bool = False
    user: str = Field("", max_length=200)
    password: str = Field("", max_length=500)
    keep_password: bool = True        # ô mật khẩu để trống = giữ mật khẩu đã lưu
    from_: str = Field("", max_length=200, alias="from")
    from_name: str = Field("", max_length=200)
    reply_to: str = Field("", max_length=200)


class SmtpTest(BaseModel):
    to: str = Field(max_length=200)


def smtp_json(conf: dict) -> dict:
    """Không bao giờ trả mật khẩu về trình duyệt, chỉ báo đã có hay chưa."""
    return {"host": conf["host"], "port": conf["port"], "ssl": conf["ssl"], "user": conf["user"],
            "has_password": bool(conf["password"]), "from": conf["from"], "from_name": conf["from_name"],
            "reply_to": conf["reply_to"], "source": conf["source"], "secret_key": bool(settings.secret_key)}


EMAIL = r"[^@\s]+@[^@\s]+\.[^@\s]+"


@router.get("/smtp", dependencies=[Depends(need_system_admin)])
def get_smtp():
    from . import mailer
    return smtp_json(mailer.smtp_config())


@router.put("/smtp")
def put_smtp(body: SmtpBody, admin: AdminUser = Depends(need_system_admin)):
    from . import mailer
    for value, label in ((body.from_, "Địa chỉ gửi"), (body.reply_to, "Địa chỉ trả lời")):
        if value.strip() and not re.fullmatch(EMAIL, value.strip()):
            raise HTTPException(400, f"{label} không phải email hợp lệ.")
    if body.host.strip() and not re.fullmatch(r"[A-Za-z0-9.-]{1,200}", body.host.strip()):
        raise HTTPException(400, "Máy chủ SMTP không hợp lệ (vd. smtp.gmail.com).")
    values = body.model_dump(by_alias=True)
    try:
        conf = mailer.save_smtp(values, keep_password=body.keep_password and not body.password)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Cập nhật cấu hình SMTP",
               f"{conf['host']}:{conf['port']} gửi từ {conf['from']}" + (" (đổi mật khẩu)" if body.password else ""))
    return smtp_json(conf)


class MailTemplate(BaseModel):
    subject: str = Field(max_length=300)
    body: str = Field(max_length=20000)


class MailTemplateTest(MailTemplate):
    to: str = Field(max_length=200)


def template_json() -> dict:
    from . import mailer
    saved = mailer.saved_template()
    subject, body = saved or mailer.parse_template(mailer.DEFAULT_TEMPLATE)
    return {"subject": subject, "body": body, "custom": bool(saved),
            "fields": [{"key": k, "label": v} for k, v in mailer.FIELDS.items()]}


@router.get("/mail-template", dependencies=[Depends(need_system_admin)])
def get_mail_template():
    return template_json()


@router.put("/mail-template")
def put_mail_template(body: MailTemplate, admin: AdminUser = Depends(need_system_admin)):
    from . import mailer
    try:
        mailer.save_template(body.subject, body.body)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Cập nhật mẫu email", body.subject[:200])
    return template_json()


@router.delete("/mail-template")
def reset_mail_template(admin: AdminUser = Depends(need_system_admin)):
    from . import mailer
    mailer.reset_template()
    log_action(admin.username, "Khôi phục mẫu email mặc định")
    return template_json()


@router.post("/mail-template/preview", dependencies=[Depends(need_system_admin)])
def preview_mail_template(body: MailTemplate):
    """Điền dữ liệu mẫu (không phải VĐV thật) để xem trước."""
    from . import mailer
    try:
        subject, text = mailer.render(*mailer.check_template(body.subject, body.body), mailer.sample_fields())
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"subject": subject, "body": text}


@router.post("/mail-template/test")
def test_mail_template(body: MailTemplateTest, admin: AdminUser = Depends(need_system_admin)):
    import smtplib

    from . import mailer
    to = body.to.strip()
    if not re.fullmatch(EMAIL, to):
        raise HTTPException(400, "Email nhận thử không hợp lệ.")
    try:
        mailer.send_sample(to, body.subject, body.body)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    except smtplib.SMTPAuthenticationError:
        raise HTTPException(400, "Máy chủ SMTP từ chối đăng nhập: kiểm tra tài khoản và mật khẩu (Gmail cần App Password).") from None
    except (smtplib.SMTPException, OSError) as exc:
        raise HTTPException(400, f"Không gửi được: {exc}") from None
    log_action(admin.username, "Gửi thử mẫu email", to)
    return {"ok": True}


class SendEmails(BaseModel):
    resend: bool = False


@router.get("/events/{slug}/emails", dependencies=[Depends(need_system_admin)])
def email_status(event: Event = Depends(admin_event)):
    from . import mailer
    job = mailer.job_status()
    return {**mailer.email_counts(event.slug), "job": job if job.get("slug") == event.slug else None}


@router.post("/events/{slug}/emails/send")
def send_emails(body: SendEmails, event: Event = Depends(admin_event), admin: AdminUser = Depends(need_system_admin)):
    """Gửi email thẻ pass cho VĐV (chạy nền, mỗi email cách nhau 1 giây)."""
    from . import mailer

    def done(job: dict) -> None:
        log_action(admin.username, "Gửi email báo BIB xong",
                   f"{event.slug}: đã gửi {job['sent']}/{job['total']}, lỗi {len(job['failed'])}"
                   + (" (đã dừng)" if job["stopped"] else "") + (f" – {job['error']}" if job["error"] else ""))
    try:
        job = mailer.start_job(event.slug, admin.username, resend=body.resend, on_done=done)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    log_action(admin.username, "Bắt đầu gửi email báo BIB",
               f"{event.slug}: {job['total']} VĐV" + (" (gửi lại cho tất cả)" if body.resend else ""))
    return email_status(event)


@router.post("/events/{slug}/emails/stop")
def stop_emails(event: Event = Depends(admin_event), admin: AdminUser = Depends(need_system_admin)):
    from . import mailer
    mailer.stop_job()
    log_action(admin.username, "Dừng gửi email báo BIB", event.slug)
    return email_status(event)


@router.post("/smtp/test")
def test_smtp(body: SmtpTest, admin: AdminUser = Depends(need_system_admin)):
    import smtplib

    from . import mailer
    to = body.to.strip()
    if not re.fullmatch(EMAIL, to):
        raise HTTPException(400, "Email nhận thử không hợp lệ.")
    try:
        mailer.send_test(to)
    except runners.RunnerDataError as exc:
        raise HTTPException(400, str(exc)) from None
    except smtplib.SMTPAuthenticationError:
        raise HTTPException(400, "Máy chủ SMTP từ chối đăng nhập: kiểm tra tài khoản và mật khẩu (Gmail cần App Password).") from None
    except (smtplib.SMTPException, OSError) as exc:
        raise HTTPException(400, f"Không gửi được: {exc}") from None
    log_action(admin.username, "Gửi email thử", to)
    return {"ok": True}
