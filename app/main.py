"""Web server. Chạy đúng 1 tiến trình uvicorn (phiên tạm và hàng đợi nằm trong RAM);
việc nhận diện được chia cho nhiều tiến trình con theo WORKERS."""
import asyncio
import logging
import secrets
import re
import signal
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import asynccontextmanager
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from . import db as database
from . import (admin, cert_admin, certgen, emergency, face_models, features, loopback6, permissions, proofs, runners, surveys,
               ts_admin, vision, yb_admin)
from .config import settings
from .db import AdminLog, AdminUser, Bib, Event, EventSettings, Photo, Runner, RunnerMedal, RunnerProfile, RunnerProxy
from .limits import BodyLimit, Busy, Gate, Lanes, RateLimiter, SessionStore, load_sessions, save_sessions
from .matcher import FaceIndex
from .security import verify_code
from .visits import PAGES, Visits

log = logging.getLogger("album")
STATIC = Path(__file__).parent / "static"


class ImmutableFiles(StaticFiles):
    """Ảnh có tên ngẫu nhiên và không đổi nội dung, nên cho Cloudflare và trình duyệt cache lâu."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


class SearchRequest(BaseModel):
    session: str = Field(max_length=64)
    faces: list[int] = Field(min_length=1, max_length=8)
    mode: Literal["any", "all"] = "any"


class LoginRequest(BaseModel):
    """Đăng nhập bằng số CCCD, hoặc bằng số điện thoại kèm ngày sinh."""
    id_number: str = Field("", max_length=32)
    phone: str = Field("", max_length=32)
    birth_date: str = Field("", max_length=32)


class StaffLogin(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)


class PickupRequest(BaseModel):
    token: str = Field(max_length=64)


class HandoverRequest(PickupRequest):
    """Phát đồ. proxy=True: phát cho người nhận thay mà VĐV đã khai báo trước (bảng runner_proxies)."""
    proxy: bool = False


class ProxyRequest(BaseModel):
    name: str = Field(max_length=200)
    phone: str = Field(max_length=32)
    id_last4: str = Field(max_length=10)


def create_app() -> FastAPI:
    settings.media_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        face_models.require()
        database.init_db()
        permissions.ensure_defaults()
        state = app.state
        state.gate = Gate(settings.workers, settings.max_queue, settings.queue_timeout)
        state.pool = new_pool()
        # nạp sẵn mô hình để người dùng đầu tiên không phải chờ
        loop = asyncio.get_running_loop()
        await asyncio.gather(*(loop.run_in_executor(state.pool, vision.warm_up) for _ in range(settings.workers)))
        if not state.visits.loaded:
            await run_in_threadpool(seed_visits, state.visits)
        settings.restart_flag.unlink(missing_ok=True)   # yêu cầu cũ (vd. server đã bị tắt hẳn) không còn tác dụng
        load_sessions(settings.sessions_file, persistent_sessions(state))
        saver = asyncio.create_task(save_visits_forever(state.visits))
        session_saver = asyncio.create_task(save_sessions_forever(state))
        watcher = asyncio.create_task(watch_restart_flag())
        loopback = await loopback6.start(settings.ipv6_loopback_port)
        yield
        if loopback is not None:
            loopback.close()
        watcher.cancel()
        saver.cancel()
        session_saver.cancel()
        await run_in_threadpool(state.visits.save)
        await run_in_threadpool(save_sessions, settings.sessions_file, persistent_sessions(state), True)
        state.pool.shutdown(cancel_futures=True)

    app = FastAPI(title="Album sự kiện", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sessions = SessionStore(settings.session_ttl, settings.max_sessions)
    app.state.index = FaceIndex(database.SessionLocal)
    app.state.detect_limit = RateLimiter(settings.detect_per_minute)
    app.state.search_limit = RateLimiter(settings.search_per_minute)
    app.state.code_fail_limit = RateLimiter(20)
    app.state.runner_sessions = SessionStore(settings.runner_session_ttl, 50000)
    app.state.staff_sessions = SessionStore(settings.staff_session_ttl, 2000, sliding=True, hashed=True)
    app.state.login_fail_limit = RateLimiter(settings.login_fail_per_minute)
    app.state.scan_limit = RateLimiter(240)   # khung hình camera gửi lên đọc QR, theo phiên quầy
    app.state.admin_sessions = SessionStore(settings.admin_session_ttl, 500, sliding=True, hashed=True)
    app.state.admin_fail_limit = RateLimiter(settings.login_fail_per_minute)
    app.state.visits = Visits(settings.visits_file, settings.secret_key)
    app.add_middleware(BodyLimit, max_bytes=int(settings.max_upload_mb * 1024 * 1024),
                       large_prefix="/api/yb/", large_max_bytes=settings.yb_max_upload_mb * 1024 * 1024,
                       medium_suffixes=("/certificates/template", "/certificates/fonts", "/recipients/import"),
                       medium_max_bytes=int(settings.cert_upload_mb * 1024 * 1024))
    app.add_middleware(Lanes, limit=settings.lane_limit, max_queue=settings.lane_queue, wait=settings.lane_wait,
                       cache=features.CACHE)

    @app.middleware("http")
    async def yearbook_proxy_only(request: Request, call_next):
        """Dashboard Yearbook chỉ mở qua server yearbook (yearbook.iuoss.com/admin), nhận ra nhờ header
        X-YB-Proxy = YB_PROXY_SECRET. Thiếu hoặc sai (kể cả khi chưa đặt bí mật) thì như không tồn tại."""
        path = request.url.path
        if (path == "/yb-admin" or path.startswith("/api/yb/")) and not admin.is_hub(request):   # dashboard tổng: mở thẳng
            given = request.headers.get("x-yb-proxy", "")
            if not settings.yb_proxy_secret or not secrets.compare_digest(given.encode(),
                                                                          settings.yb_proxy_secret.encode()):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
        return await call_next(request)

    @app.middleware("http")
    async def admin_host_only(request: Request, call_next):
        """Có ADMIN_HOST: /admin chỉ mở ở tên miền đó (và HUB_HOST); ở tên miền đó, "/" chuyển tới /admin.
        Ở HUB_HOST, "/" là trang chọn sự kiện (dashboard tổng)."""
        path = request.url.path
        if path == "/" and admin.is_hub(request):   # dashboard tổng: trang chọn sự kiện
            return FileResponse(STATIC / "hub" / "index.html", headers={"Cache-Control": "no-cache"})
        if settings.admin_host:
            is_admin_path = (path in ("/admin", "/cert-admin", "/ts-admin")
                             or path.startswith(("/admin/", "/api/admin/", "/api/ts/")))
            allowed = admin.admin_host_allowed(request)
            if is_admin_path and not allowed:
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            if path == "/" and allowed and (request.url.hostname or "").lower() == settings.admin_host.lower():
                return RedirectResponse("/admin", status_code=302)
            # trang nhân viên chỉ ở tên miền quản trị; QR cũ (tên miền công khai) vẫn dùng được nhờ chuyển hướng
            if path == "/staff" and not allowed:
                query = f"?{request.url.query}" if request.url.query else ""
                return RedirectResponse(f"{staff_origin(request)}/staff{query}", status_code=302)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'")
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith(("/static/admin/", "/static/certs/", "/static/ts/", "/static/hub/", "/static/shared/", "/admin/ed/")):
            # trang quản trị đổi thường xuyên: không để Cloudflare/trình duyệt giữ bản cũ hàng giờ
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.middleware("http")
    async def count_visits(request: Request, call_next):
        """Đếm lượt mở trang (chỉ các trang trong visits.PAGES, GET trả 200)."""
        response = await call_next(request)
        if request.method == "GET" and response.status_code == 200 and request.url.path in PAGES:
            request.app.state.visits.page(request.url.path, client_ip(request),
                                          request.headers.get("user-agent", ""))
        return response

    @app.exception_handler(Busy)
    async def busy_handler(_request, exc: Busy):
        return JSONResponse({"detail": "Hệ thống đang đông, vui lòng chờ trong giây lát."},
                            status_code=503, headers={"Retry-After": str(exc.retry_after)})

    app.include_router(api)
    app.include_router(admin.router)
    app.include_router(yb_admin.router)
    app.include_router(cert_admin.router)
    app.include_router(cert_admin.public)
    app.include_router(ts_admin.router)
    app.include_router(ts_admin.zalo)
    app.mount("/media", ImmutableFiles(directory=settings.media_dir), name="media")
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    # dashboard Yearbook dùng đường dẫn tài nguyên như khi mở qua server yearbook (/admin/assets, /admin/fonts);
    # ở dashboard tổng nó được phục vụ thẳng từ đây (middleware chỉ cho các đường dẫn /admin/* ở tên miền quản trị)
    app.mount("/admin/assets", StaticFiles(directory=STATIC / "yb"), name="yb-assets")
    # phần dùng chung của mọi dashboard (static/shared: ed.css, ed.js, từ điển tiếng Anh); yearbook chuyển tiếp /admin/ed/*
    app.mount("/admin/ed", StaticFiles(directory=STATIC / "shared"), name="ed-shared")
    app.mount("/admin/fonts", StaticFiles(directory=STATIC / "fonts"), name="yb-fonts")

    @app.get("/")
    def home(request: Request):
        landing = (STATIC / settings.landing_page).resolve()
        if (settings.landing_event and "e" not in request.query_params
                and landing.is_relative_to(STATIC.resolve()) and landing.is_file()):
            return FileResponse(landing)
        return FileResponse(STATIC / "index.html")

    @app.get("/api/site")
    def site():
        return features.CACHE.get("site", _site)

    def _site():
        """Trang chủ landing: sự kiện nào, và khối nào đang bật (ẩn/hiện bằng trang quản trị)."""
        values = None
        if settings.landing_event:
            with database.SessionLocal() as db:
                event_id = db.scalar(select(Event.id).where(Event.slug == settings.landing_event))
            if event_id:
                values = features.load(event_id)
        return {"landing_event": settings.landing_event or None,
                "public_url": settings.public_url.rstrip("/") or None,
                "features": values or {key: True for key in features.FEATURES}}

    @app.get("/runner")
    def runner_page():
        return FileResponse(STATIC / "runner.html")

    @app.get("/staff")
    def staff_page():
        return FileResponse(STATIC / "staff.html")

    @app.get("/admin")
    def admin_page():
        return FileResponse(STATIC / "admin" / "admin.html", headers={"Cache-Control": "no-cache"})

    @app.get("/cert-admin")
    def cert_admin_page():
        """Module Chứng nhận (đợt chứng nhận cho workshop / sự kiện khác), mở từ dashboard tổng."""
        return FileResponse(STATIC / "certs" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/chung-nhan/{slug}")
    def cert_lookup_page(slug: str):
        """Trang công khai: người nhận tra cứu chứng nhận bằng email hoặc mã tra cứu."""
        return FileResponse(STATIC / "certs" / "lookup.html", headers={"Cache-Control": "no-cache"})

    @app.get("/zalo_verifier{token}.html", include_in_schema=False)
    def zalo_domain_verification(token: str):
        """File xác thực tên miền của Zalo (developers.zalo.me), để đặt webhook/callback ở tên miền này.
        Thả file Zalo cấp vào static/zalo/; tên lạ thì 404."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", token):
            raise HTTPException(404)
        file = STATIC / "zalo" / f"zalo_verifier{token}.html"
        if not file.is_file():
            raise HTTPException(404)
        return FileResponse(file, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/tuyen-sinh")
    def admissions_landing(request: Request):
        """Landing page tuyển sinh IU (công khai): chỉ ở dashboard tổng. Số liệu: static/landing/data.js."""
        if not admin.is_hub(request):
            raise HTTPException(404)
        return FileResponse(STATIC / "landing" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/ts-admin")
    def admissions_admin_page():
        """Dashboard Tuyển sinh IU (mini game + chatbot), mở từ dashboard tổng."""
        return FileResponse(STATIC / "ts" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/yb-admin")
    def yearbook_admin_page():
        return FileResponse(STATIC / "yb" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/health")
    def health(request: Request):
        return {"ok": True, "waiting": request.app.state.gate.waiting}

    return app


def new_pool():
    return ProcessPoolExecutor(max_workers=settings.workers, initializer=vision.warm_up)


async def watch_restart_flag():
    """Deploy yêu cầu khởi động lại: gửi SIGINT cho chính mình để uvicorn dừng êm như khi bấm Ctrl+C
    (xử lý nốt request đang chạy, chạy phần tắt của lifespan); run-server.ps1 sẽ chạy lại với code mới."""
    while True:
        await asyncio.sleep(1)
        if settings.restart_flag.exists():
            settings.restart_flag.unlink(missing_ok=True)
            log.warning("Có yêu cầu khởi động lại (deploy): dừng server")
            signal.raise_signal(signal.SIGINT)
            return


def persistent_sessions(state) -> dict:
    """Phiên admin và quầy: lưu (đã băm) ra SESSIONS_FILE để khởi động lại (deploy) không đăng xuất ai."""
    return {"admin": state.admin_sessions, "staff": state.staff_sessions}


async def save_sessions_forever(state):
    while True:
        await asyncio.sleep(30)
        try:
            await run_in_threadpool(save_sessions, settings.sessions_file, persistent_sessions(state))
        except OSError as exc:
            log.warning("Không lưu được phiên đăng nhập: %s", exc)


async def save_visits_forever(visits: Visits):
    while True:
        await asyncio.sleep(settings.visits_save_every)
        await run_in_threadpool(visits.save)


def seed_visits(visits: Visits) -> None:
    """Lần đầu có bộ đếm: tính các VĐV chắc chắn đã đăng nhập Không gian Runner từ trước
    (đã khai báo người nhận thay, hoặc đã xác nhận miễn trừ trên web chứ không phải được ghi nhận tại quầy)."""
    with database.SessionLocal() as db:
        desk = {(m.group(1), m.group(2)) for d in db.scalars(select(AdminLog.detail).where(
                    AdminLog.action == "Ghi nhận xác nhận miễn trừ"))
                if (m := re.match(r"(\S+) BIB (\S+)", d or ""))}
        rows = db.execute(select(Runner.event_id, Runner.id, Runner.bib, Event.slug)
                          .join(Event, Event.id == Runner.event_id)
                          .where(Runner.terms_accepted_at.is_not(None))).all()
        found: dict[int, set[int]] = {}
        for event_id, runner_id, bib, slug in rows:
            if (slug, bib) not in desk:
                found.setdefault(event_id, set()).add(runner_id)
        for event_id, runner_id in db.execute(select(RunnerProxy.event_id, RunnerProxy.runner_id)).all():
            found.setdefault(event_id, set()).add(runner_id)
    for event_id, ids in found.items():
        visits.seed_runners(event_id, ids)
    visits.save()


def staff_origin(request: Request) -> str:
    """Trang nhân viên (quét QR, phát đồ) nằm ở tên miền quản trị khi có ADMIN_HOST (Cloudflare luôn HTTPS)."""
    if settings.admin_host:
        return f"https://{settings.admin_host}"
    return str(request.base_url).rstrip("/")


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "?"
    if settings.trust_proxy and peer in ("127.0.0.1", "::1"):
        return request.headers.get("cf-connecting-ip") or peer
    return peer


def throttle(limiter: RateLimiter, request: Request):
    wait = limiter.retry_after(client_ip(request))
    if wait:
        raise HTTPException(429, "Bạn thao tác quá nhanh, vui lòng chờ một chút.",
                            headers={"Retry-After": str(wait)})


def _load_event(slug: str) -> Event | None:
    with database.SessionLocal() as db:
        return db.scalar(select(Event).where(Event.slug == slug, Event.is_active))


def get_event(slug: str, request: Request) -> Event:
    """Lấy sự kiện đang mở và kiểm tra mã truy cập (nếu có)."""
    event = features.CACHE.get(("event", slug), lambda: _load_event(slug))
    if not event:
        raise HTTPException(404, "Không tìm thấy sự kiện.")
    if event.access_code_hash:
        failures, ip = request.app.state.code_fail_limit, client_ip(request)
        code = unquote(request.headers.get("x-access-code", ""))[:100]
        if failures.retry_after(ip, record=False):
            raise HTTPException(429, "Nhập sai mã quá nhiều lần, hãy thử lại sau 1 phút.")
        if not code or not verify_code(code, event.access_code_hash):
            if code:
                failures.retry_after(ip)
            raise HTTPException(403, "Mã sự kiện không đúng.")
    return event


async def run_job(state, job):
    """Chạy việc nặng trong process pool, qua hàng đợi Gate. Lỗi BadImage thành 400 cho người dùng."""
    async with state.gate:
        pool = state.pool
        try:
            return await asyncio.get_running_loop().run_in_executor(pool, job)
        except vision.BadImage as exc:
            raise HTTPException(400, str(exc)) from None
        except BrokenProcessPool:
            log.exception("Tiến trình nhận diện bị dừng, khởi tạo lại")
            if state.pool is pool:
                state.pool = new_pool()
            raise Busy() from None


def photo_json(event: Event, token: str, **extra):
    base = f"/media/{event.id}/{token}"
    download = (f"/api/events/{event.slug}/photos/{token}/original" if event.allow_original
                else f"{base}_p.jpg")
    return {"id": token, "thumb": f"{base}_t.jpg", "preview": f"{base}_p.jpg", "download": download, **extra}


def photo_bibs(event_id: int, photo_ids) -> dict[int, list[dict]]:
    """Số BIB đọc được trong từng ảnh (đã đối chiếu danh sách VĐV) kèm tên in trên BIB, để hiện khi xem ảnh."""
    if not photo_ids:
        return {}
    with database.SessionLocal() as db:
        rows = db.execute(select(Bib.photo_id, Bib.number, Runner.bib_name)
                          .outerjoin(Runner, (Runner.event_id == Bib.event_id) & (Runner.bib == Bib.number))
                          .where(Bib.event_id == event_id, Bib.photo_id.in_(list(photo_ids)))
                          .order_by(Bib.number)).all()
    out: dict[int, list[dict]] = {}
    for pid, number, name in rows:
        if all(x["bib"] != number for x in out.get(pid, [])):
            out.setdefault(pid, []).append({"bib": number, "name": name or ""})
    return out


api = APIRouter(prefix="/api")


@api.get("/events")
def list_events():
    return features.CACHE.get("events", _list_events)


def _list_events():
    with database.SessionLocal() as db:
        counts = dict(db.execute(select(Photo.event_id, func.count()).where(Photo.status == "done")
                                 .group_by(Photo.event_id)).all())
        runner_counts = dict(db.execute(select(Runner.event_id, func.count()).group_by(Runner.event_id)).all())
        confs = {c.event_id: c for c in db.scalars(select(EventSettings))}
        events = db.scalars(select(Event).where(Event.is_active).order_by(Event.id.desc())).all()
    return [{"slug": e.slug, "name": e.name, "kind": e.kind, "bib": e.bib_enabled,
             "needs_code": bool(e.access_code_hash), "photos": counts.get(e.id, 0),
             "runners": runner_counts.get(e.id, 0) > 0,
             "terms": bool(e.id in confs and confs[e.id].terms),
             "pickup": features.pickup_ready(e.id, confs.get(e.id)),
             "features": features.load(e.id)}
            for e in events]


def require_feature(event: Event, key: str) -> None:
    """Chức năng đang bị ban tổ chức tạm đóng thì chặn ở máy chủ, không chỉ ẩn trên giao diện."""
    if not features.load(event.id)[key]:
        name = {"photos": "Tìm ảnh", "certificate": "Chứng nhận", "racekit": "Nhận racekit", "upload": "Gửi ảnh"}.get(key, "Chức năng này")
        raise HTTPException(403, f"{name} đang tạm đóng, ban tổ chức sẽ mở lại sau.")


@api.post("/events/{slug}/detect")
async def detect(request: Request, event: Event = Depends(get_event),
                 file: UploadFile = File(), consent: bool = Form(False)):
    """Bước 1: tìm các khuôn mặt (và số BIB) trong ảnh người dùng gửi lên."""
    require_feature(event, "photos")
    if not consent:
        raise HTTPException(400, "Bạn cần đồng ý cho phép xử lý ảnh khuôn mặt.")
    state = request.app.state
    throttle(state.detect_limit, request)
    data = await file.read()
    job = partial(vision.analyze_upload, data, max_pixels=settings.max_upload_pixels,
                  max_side=settings.selfie_max_side, max_faces=settings.max_faces_per_upload,
                  bib_pattern=event.bib_pattern if event.bib_enabled else None)
    result = await run_job(state, job)

    encodings = [f["encoding"] for f in result["faces"]]
    session = state.sessions.put({"event_id": event.id, "encodings": encodings})
    return {"session": session,
            "faces": [{"index": i, "crop": f["crop"]} for i, f in enumerate(result["faces"])],
            "bibs": result["bibs"]}


@api.post("/events/{slug}/search")
def search(body: SearchRequest, request: Request, event: Event = Depends(get_event)):
    """Bước 2: tìm ảnh có (các) khuôn mặt đã chọn."""
    require_feature(event, "photos")
    state = request.app.state
    throttle(state.search_limit, request)
    saved = state.sessions.get(body.session)
    if not saved or saved["event_id"] != event.id:
        raise HTTPException(410, "Phiên đã hết hạn, vui lòng tải ảnh lên lại.")
    chosen = sorted(set(body.faces))
    if any(i < 0 or i >= len(saved["encodings"]) for i in chosen):
        raise HTTPException(400, "Khuôn mặt đã chọn không hợp lệ.")
    queries = [saved["encodings"][i] for i in chosen]
    found = state.index.search(event.id, queries, settings.match_threshold, settings.dlib_tolerance, body.mode)
    total = len(found)
    found = found[:settings.max_results]
    with database.SessionLocal() as db:
        tokens = dict(db.execute(select(Photo.id, Photo.token)
                                 .where(Photo.id.in_([f[0] for f in found]), Photo.status == "done")).all())
    bibs = photo_bibs(event.id, tokens) if event.bib_enabled else {}
    return {"total": total, "results": [
        photo_json(event, tokens[pid], people=[chosen[p] for p in people], bibs=bibs.get(pid, []))
        for pid, _score, people in found if pid in tokens]}


@api.get("/events/{slug}/bib/{number}")
def search_bib(number: str, request: Request, event: Event = Depends(get_event)):
    require_feature(event, "photos")
    throttle(request.app.state.search_limit, request)
    if not event.bib_enabled:
        raise HTTPException(404, "Sự kiện này không tìm theo số BIB.")
    number = vision.normalize_bib(number)
    if not re.fullmatch(r"[0-9A-Z]{1,16}", number):
        raise HTTPException(400, "Số BIB không hợp lệ.")
    # gõ nhầm ký tự đầu (vd. "130120" thay vì "I30120") vẫn tìm đúng BIB đã đăng ký
    known = features.CACHE.get(("bibs", event.id), lambda: runners.known_bibs(event.id))
    numbers = {number, vision.snap_bib(number, known)}
    stmt = (select(Photo.id, Photo.token).join(Bib, Bib.photo_id == Photo.id)
            .where(Bib.event_id == event.id, Bib.number.in_(numbers), Photo.status == "done")
            .group_by(Photo.id, Photo.token, Photo.rel_path).order_by(Photo.rel_path).limit(settings.max_results))
    with database.SessionLocal() as db:
        rows = db.execute(stmt).all()
    bibs = photo_bibs(event.id, [pid for pid, _ in rows])
    return {"total": len(rows), "results": [photo_json(event, t, bibs=bibs.get(pid, [])) for pid, t in rows]}


@api.get("/events/{slug}/photos/{token}/original")
def original(slug: str, token: str):
    # Mở bằng thẻ <a> nên không gửi được header mã sự kiện; token ngẫu nhiên đóng vai trò chìa khoá.
    with database.SessionLocal() as db:
        row = db.execute(select(Event, Photo).join(Photo, Photo.event_id == Event.id)
                         .where(Event.slug == slug, Event.is_active, Event.allow_original,
                                Photo.token == token)).first()
    if not row:
        raise HTTPException(404, "Không tìm thấy ảnh.")
    event, photo = row
    root = Path(event.source_dir).resolve()
    path = (root / photo.rel_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "Không tìm thấy ảnh.")
    return FileResponse(path, filename=path.name)


def _time(value):
    return value.isoformat(timespec="minutes") if value else None


def load_settings(event: Event) -> EventSettings:
    def load():
        with database.SessionLocal() as db:
            return db.get(EventSettings, event.id) or EventSettings(event_id=event.id)
    return features.CACHE.get(("settings", event.id), load)


def terms_accepted(runner: Runner, conf: EventSettings) -> bool:
    """Đã xác nhận đúng bản điều khoản hiện tại (sửa điều khoản thì phải xác nhận lại)."""
    if not conf.terms:
        return True
    return bool(runner.terms_accepted_at and runner.terms_accepted_at >= conf.terms_updated_at)


def load_profile(runner: Runner) -> RunnerProfile:
    with database.SessionLocal() as db:
        return db.get(RunnerProfile, runner.id) or RunnerProfile(runner_id=runner.id, event_id=runner.event_id)


def load_proxy(runner: Runner) -> dict | None:
    with database.SessionLocal() as db:
        proxy = db.get(RunnerProxy, runner.id)
    return {"name": proxy.name, "phone": proxy.phone, "id_last4": proxy.id_last4,
            "declared_at": _time(proxy.declared_at)} if proxy else None


def runner_json(event: Event, runner: Runner):
    conf = load_settings(event)
    with database.SessionLocal() as db:   # một lần lấy kết nối cho cả hồ sơ và người nhận thay
        profile = db.get(RunnerProfile, runner.id) or RunnerProfile(runner_id=runner.id, event_id=runner.event_id)
        proxy = db.get(RunnerProxy, runner.id)
    proxy = ({"name": proxy.name, "phone": proxy.phone, "id_last4": proxy.id_last4,
              "declared_at": _time(proxy.declared_at)} if proxy else None)
    flags = features.load(event.id)
    proof_required, proof = proofs.for_runner(event.id, runner.id)
    medal = proof_required and proofs.has_medal(runner.id)   # nhận huy chương ở vạch đích = đã hoàn thành
    unlocked = not proof_required or medal or bool(proof and proof["s"] == "approved")   # cần minh chứng được duyệt
    survey = surveys.for_runner(event.id, runner.id)   # giải bật khảo sát: gửi khảo sát xong mới nhận chứng nhận
    unlocked = unlocked and (not survey["required"] or survey["done"])
    certificate = (f"/api/events/{event.slug}/certificates/{runner.certificate_token}"
                   if runner.certificate_token and flags["certificate"] and unlocked else None)
    return {"full_name": runner.full_name, "bib": runner.bib, "bib_name": runner.bib_name,
            "distance": runner.distance, "shirt_size": runner.shirt_size, "category": profile.category,
            "photo_at": _time(runner.photo_at), "certificate": certificate,
            "proof": {**proofs.public(proof, medal), "required": proof_required, "max_files": proofs.MAX_FILES},
            "survey": survey,
            "emergency": emergency.public(emergency.get(event.id, runner.id)),   # thông tin của chính VĐV
            "has_terms": bool(conf.terms), "terms_accepted": terms_accepted(runner, conf),
            "pickup_enabled": flags["racekit"] and features.pickup_ready(event.id, conf),
            "shirt_received_at": _time(runner.shirt_received_at), "proxy_name": profile.proxy_name,
            "checked_in_at": _time(profile.checked_in_at), "features": flags, "proxy": proxy}


def get_runner(request: Request, event: Event = Depends(get_event),
               x_runner_session: str = Header("", max_length=64)) -> tuple[Event, Runner]:
    """VĐV đang đăng nhập (qua header X-Runner-Session) của đúng sự kiện này."""
    saved = request.app.state.runner_sessions.get(x_runner_session) if x_runner_session else None
    runner = None
    if saved and saved["event_id"] == event.id:
        with database.SessionLocal() as db:
            runner = db.get(Runner, saved["runner_id"])
    if not runner or runner.event_id != event.id:
        raise HTTPException(401, "Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.")
    request.app.state.visits.runner(event.id, runner.id)
    return event, runner


@api.post("/events/{slug}/runner/login")
def runner_login(body: LoginRequest, request: Request, event: Event = Depends(get_event)):
    state, ip = request.app.state, client_ip(request)
    if state.login_fail_limit.retry_after(ip, record=False):
        raise HTTPException(429, "Đăng nhập sai quá nhiều lần, hãy thử lại sau 1 phút.",
                            headers={"Retry-After": "60"})
    if body.id_number.strip():
        id_number = runners.normalize_id_number(body.id_number)
        if not id_number:
            raise HTTPException(400, "Số CCCD/CMND/hộ chiếu không hợp lệ.")
        phone, birth, wrong = "", None, "Số giấy tờ không có trong danh sách vận động viên."
    else:
        id_number, phone = "", runners.normalize_phone(body.phone)
        birth = runners.parse_birth_date(body.birth_date)
        if not phone or not birth:
            raise HTTPException(400, "Nhập số điện thoại và ngày sinh (ngày/tháng/năm, ví dụ 31/12/2000).")
        wrong = "Số điện thoại hoặc ngày sinh không khớp với thông tin đăng ký."
    with database.SessionLocal() as db:
        found = runners.find_for_login(db, event.id, id_number, phone, birth)
    if not found:
        state.login_fail_limit.retry_after(ip)
        raise HTTPException(403, wrong)
    if len(found) > 1:
        raise HTTPException(409, "Thông tin này trùng với nhiều vận động viên. Vui lòng liên hệ ban tổ chức.")
    runner = found[0]
    state.visits.runner(event.id, runner.id, login=True)
    session = state.runner_sessions.put({"event_id": event.id, "runner_id": runner.id})
    return {"session": session, "runner": runner_json(event, runner)}


@api.get("/events/{slug}/runner/me")
def runner_me(current=Depends(get_runner)):
    return runner_json(*current)


@api.post("/events/{slug}/runner/photo")
async def runner_upload_photo(request: Request, current=Depends(get_runner), file: UploadFile = File()):
    """VĐV gửi ảnh sau khi chạy xong để BTC ghép vào chứng nhận. Ảnh mới thay ảnh cũ."""
    event, runner = current
    require_feature(event, "certificate")
    require_feature(event, "upload")
    state = request.app.state
    throttle(state.detect_limit, request)
    job = partial(vision.normalize_photo, await file.read(), max_pixels=settings.max_upload_pixels,
                  max_side=settings.runner_photo_max_side)
    jpeg = await run_job(state, job)
    token = secrets.token_urlsafe(16)
    path = runners.photo_path(event.id, token)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jpeg)
    with database.SessionLocal.begin() as db:
        saved = db.get(Runner, runner.id)
        old, saved.photo_token, saved.photo_at = saved.photo_token, token, datetime.now()
    if old:
        runners.photo_path(event.id, old).unlink(missing_ok=True)
    return runner_json(event, saved)


@api.post("/events/{slug}/runner/proof")
async def runner_upload_proof(request: Request, current=Depends(get_runner), files: list[UploadFile] = File()):
    """VĐV gửi 1–3 ảnh minh chứng hoàn thành (thay bộ cũ), chờ ban tổ chức duyệt rồi mới nhận chứng nhận."""
    event, runner = current
    require_feature(event, "certificate")
    if not proofs.required(event.id):
        raise HTTPException(409, "Giải này không yêu cầu gửi minh chứng.")
    if not 1 <= len(files) <= proofs.MAX_FILES:
        raise HTTPException(400, f"Gửi từ 1 đến {proofs.MAX_FILES} ảnh.")
    state = request.app.state
    throttle(state.detect_limit, request)
    jpegs = []
    for file in files:
        job = partial(vision.normalize_photo, await file.read(), max_pixels=settings.max_upload_pixels,
                      max_side=settings.runner_photo_max_side)
        jpegs.append(await run_job(state, job))
    try:
        proofs.submit(event.id, runner.id, jpegs)
    except proofs.ProofError as exc:
        raise HTTPException(409, str(exc)) from None
    return runner_json(event, runner)


@api.get("/events/{slug}/runner/proof/{index}")
def runner_proof_file(index: int, current=Depends(get_runner)):
    event, runner = current
    try:
        path = proofs.file_of(event.id, runner.id, index)
    except proofs.ProofError as exc:
        raise HTTPException(404, str(exc)) from None
    return FileResponse(path, media_type="image/jpeg")


class SurveyRequest(BaseModel):
    answers: dict = Field(default_factory=dict)


@api.get("/events/{slug}/runner/survey")
def runner_survey(current=Depends(get_runner)):
    """Bộ câu hỏi khảo sát trước khi nhận chứng nhận (app/surveys.py) và VĐV đã gửi chưa; đã gửi thì kèm câu trả lời
    của chính VĐV (`mine`) để xem lại."""
    event, runner = current
    require_feature(event, "certificate")
    state = surveys.for_runner(event.id, runner.id)
    if not state["required"]:
        raise HTTPException(404, "Khảo sát chưa mở.")
    conf = surveys.config(event.id)
    return {**state, "title": conf["title"], "intro": conf["intro"], "thanks": conf["thanks"],
            "other": surveys.OTHER, "questions": conf["questions"],
            "mine": surveys.answer_sheet(event.id, runner.id) if state["done"] else None}


@api.post("/events/{slug}/runner/survey")
def runner_submit_survey(body: SurveyRequest, current=Depends(get_runner)):
    """VĐV gửi khảo sát (một lần); gửi xong chứng nhận được mở (nếu không còn chờ duyệt minh chứng)."""
    event, runner = current
    require_feature(event, "certificate")
    try:
        surveys.submit(event.id, runner.id, body.answers)
    except surveys.SurveyConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except surveys.SurveyError as exc:
        raise HTTPException(400, str(exc)) from None
    return runner_json(event, runner)


@api.get("/events/{slug}/runner/terms")
def runner_terms(current=Depends(get_runner)):
    event, runner = current
    conf = load_settings(event)
    if not conf.terms:
        raise HTTPException(404, "Sự kiện này chưa có điều khoản cam kết.")
    return {"text": conf.terms, "updated_at": _time(conf.terms_updated_at),
            "accepted": terms_accepted(runner, conf), "accepted_at": _time(runner.terms_accepted_at)}


@api.post("/events/{slug}/runner/terms/accept")
def runner_accept_terms(current=Depends(get_runner)):
    event, runner = current
    if not load_settings(event).terms:
        raise HTTPException(404, "Sự kiện này chưa có điều khoản cam kết.")
    with database.SessionLocal.begin() as db:
        saved = db.get(Runner, runner.id)
        saved.terms_accepted_at = datetime.now()
    return runner_json(event, saved)


@api.get("/events/{slug}/runner/qr.png")
def runner_qr_png(request: Request, current=Depends(get_runner)):
    """Tải mã QR dạng ảnh PNG (lưu vào điện thoại, gửi cho người nhận thay)."""
    event, runner = current
    require_feature(event, "racekit")
    conf = load_settings(event)
    if not features.pickup_ready(event.id, conf):
        raise HTTPException(404, "Ban tổ chức chưa mở phát áo.")
    if not terms_accepted(runner, conf):
        raise HTTPException(409, "Bạn cần đọc và xác nhận điều khoản cam kết trước khi nhận mã QR.")
    url = staff_origin(request) + runners.staff_query(event.slug, runners.pickup_token(event.id, runner.id))
    category = load_profile(runner).category
    png = vision.qr_png(url, caption=runners.qr_caption(runner.bib, category),
                        badge=runners.medal_badge(runner.distance, category))
    return Response(png, media_type="image/png", headers={
        "Content-Disposition": f'attachment; filename="QR-BIB-{runner.bib}.png"', "Cache-Control": "no-store"})


@api.put("/events/{slug}/runner/proxy")
def runner_set_proxy(body: ProxyRequest, current=Depends(get_runner)):
    """VĐV khai báo (hoặc sửa) người nhận racekit thay mình."""
    event, runner = current
    require_feature(event, "racekit")
    name, phone = " ".join(body.name.split()), runners.normalize_phone(body.phone)
    if len(name) < 2:
        raise HTTPException(400, "Nhập họ tên người nhận thay.")
    if not re.fullmatch(r"0\d{9,10}", phone):
        raise HTTPException(400, "Số điện thoại người nhận thay không hợp lệ.")
    last4 = re.sub(r"\s", "", body.id_last4).upper()
    if not re.fullmatch(r"[0-9A-Z]{4}", last4):
        raise HTTPException(400, "Nhập đúng 4 số cuối CCCD (hoặc 4 ký tự cuối hộ chiếu) của người nhận thay.")
    if runner.shirt_received_at:
        raise HTTPException(409, "Bạn đã nhận racekit, không đổi được người nhận thay.")
    with database.SessionLocal.begin() as db:
        db.merge(RunnerProxy(runner_id=runner.id, event_id=event.id, name=name, phone=phone, id_last4=last4,
                             declared_at=datetime.now()))
    return runner_json(event, runner)


@api.delete("/events/{slug}/runner/proxy")
def runner_clear_proxy(current=Depends(get_runner)):
    event, runner = current
    require_feature(event, "racekit")
    if runner.shirt_received_at:
        raise HTTPException(409, "Bạn đã nhận racekit, không đổi được người nhận thay.")
    with database.SessionLocal.begin() as db:
        proxy = db.get(RunnerProxy, runner.id)
        if proxy:
            db.delete(proxy)
    return runner_json(event, runner)


class EmergencyRequest(BaseModel):
    name: str = Field(max_length=200)
    phone: str = Field(max_length=32)
    relation: str = Field(default="", max_length=100)


@api.put("/events/{slug}/runner/emergency")
def runner_set_emergency(body: EmergencyRequest, current=Depends(get_runner)):
    """VĐV khai báo / sửa người liên hệ khẩn cấp (ban tổ chức chỉ mở xem khi cần)."""
    event, runner = current
    try:
        name, phone, relation = emergency.clean(body.name, body.phone, body.relation)
    except emergency.EmergencyError as exc:
        raise HTTPException(400, str(exc)) from None
    emergency.save(event.id, runner.id, name, phone, relation, "runner")
    return runner_json(event, runner)


@api.get("/events/{slug}/runner/qr")
def runner_qr(request: Request, current=Depends(get_runner)):
    """Mã QR nhận áo: là đường dẫn tới trang nhân viên, quét bằng camera điện thoại là mở được."""
    event, runner = current
    require_feature(event, "racekit")
    conf = load_settings(event)
    if not features.pickup_ready(event.id, conf):
        raise HTTPException(404, "Ban tổ chức chưa mở phát áo.")
    if not terms_accepted(runner, conf):
        raise HTTPException(409, "Bạn cần đọc và xác nhận điều khoản cam kết trước khi nhận mã QR.")
    token = runners.pickup_token(event.id, runner.id)
    url = staff_origin(request) + runners.staff_query(event.slug, token)
    badge = runners.medal_badge(runner.distance, load_profile(runner).category)
    return Response(vision.qr_svg(url, badge=badge), media_type="image/svg+xml")


@api.get("/events/{slug}/runner/photo")
def runner_photo(current=Depends(get_runner)):
    event, runner = current
    path = runners.photo_path(event.id, runner.photo_token) if runner.photo_token else None
    if not path or not path.is_file():
        raise HTTPException(404, "Bạn chưa gửi ảnh.")
    return FileResponse(path, media_type="image/jpeg")


def get_staff(request: Request, event: Event = Depends(get_event),
              x_staff_session: str = Header("", max_length=64),
              x_staff_geo: str = Header("", max_length=80)) -> Event:
    """Nhân viên quầy đăng nhập bằng tài khoản dashboard có quyền "pickup". Kiểm tra lại mỗi lần gọi:
    khoá tài khoản, bỏ quyền hay đóng nhận racekit là phiên ở quầy dừng ngay."""
    saved = request.app.state.staff_sessions.get(x_staff_session) if x_staff_session else None
    if not saved or saved["event_id"] != event.id:
        raise HTTPException(401, "Phiên đăng nhập quầy đã hết hạn, vui lòng đăng nhập lại.")
    with database.SessionLocal() as db:
        account = db.get(AdminUser, saved["admin_id"])
        allowed = bool(account and account.is_active and "pickup" in permissions.permissions_of(db, account))
    if not allowed or not features.pickup_ready(event.id, load_settings(event)):
        request.app.state.staff_sessions.pop(x_staff_session)
        raise HTTPException(401, "Tài khoản đã bị khoá, hết quyền phát áo hoặc quầy đã đóng. Vui lòng đăng nhập lại.")
    check_staff_geo(event, x_staff_geo)
    request.state.staff_user = account.username
    request.state.staff_admin_id = account.id
    return event


def check_staff_geo(event: Event, header: str) -> None:
    """Bật giới hạn vị trí (dashboard) thì máy quầy phải gửi vị trí, trong bán kính quanh điểm phát.
    Trả 428 (không phải 401/403) để trang quầy giữ phiên và hiện hướng dẫn bật vị trí. Không lưu vị trí."""
    fence = features.geo_fence(event.id)
    if not fence["on"]:
        return
    where = features.parse_geo(header) if header else None
    if not where:
        raise HTTPException(428, "Cần bật vị trí (GPS) trên máy này để dùng trang quầy.", headers={"X-Geo": "need"})
    lat, lng, accuracy = where
    away = features.distance_m(lat, lng, fence["lat"], fence["lng"])
    if away - min(accuracy, features.GEO_MAX_ACCURACY) > fence["radius_m"]:
        raise HTTPException(428, f"Máy đang cách điểm phát khoảng {away / 1000:.1f} km, ngoài bán kính "
                                 f"{fence['radius_m'] / 1000:g} km nên không quét được.", headers={"X-Geo": "far"})


@api.post("/events/{slug}/staff/login")
def staff_login(body: StaffLogin, request: Request, event: Event = Depends(get_event)):
    if not features.pickup_ready(event.id, load_settings(event)):
        raise HTTPException(404, "Sự kiện này chưa mở nhận racekit.")
    account = admin.authenticate(body.username, body.password, request)
    with database.SessionLocal() as db:
        if "pickup" not in permissions.permissions_of(db, account):
            raise HTTPException(403, "Tài khoản này không có quyền phát áo. Liên hệ Quản trị viên để được cấp quyền.")
    admin.log_action(account.username, "Đăng nhập quầy", f"{event.slug} {client_ip(request)}")
    session = request.app.state.staff_sessions.put({"event_id": event.id, "admin_id": account.id})
    fence = features.geo_fence(event.id)
    return {"session": session, "username": account.username, "full_name": account.full_name,
            "geo": {"on": fence["on"], "radius_m": fence["radius_m"]}}


def accept_terms_at_desk(event: Event, runner: Runner, username: str, how: str) -> None:
    """Quy tắc ngầm: VĐV đến nhận Race Kit / check-in thì coi như đã xác nhận đơn miễn trừ trách nhiệm.
    Chưa xác nhận trên Không gian Runner thì ghi nhận tại thời điểm này (không chặn, không hỏi), có ghi nhật ký."""
    conf = load_settings(event)
    if not conf.terms or terms_accepted(runner, conf):
        return
    with database.SessionLocal.begin() as db:
        db.get(Runner, runner.id).terms_accepted_at = datetime.now()
    admin.log_action(username, "Ghi nhận xác nhận miễn trừ", f"{event.slug} BIB {runner.bib} (khi {how} tại quầy)")


def staff_find(event: Event, token: str = "", bib: str = "") -> Runner:
    with database.SessionLocal() as db:
        if token:
            runner_id = runners.runner_id_from_token(event.id, token)
            runner = db.get(Runner, runner_id) if runner_id else None
        else:
            number = vision.normalize_bib(bib)
            runner = db.scalar(select(Runner).where(Runner.event_id == event.id, Runner.bib == number)) \
                if number else None
    if not runner or runner.event_id != event.id:
        raise HTTPException(404, "Mã QR không hợp lệ." if token else "Không có VĐV với số BIB này.")
    return runner


def load_medal(runner: Runner) -> RunnerMedal | None:
    with database.SessionLocal() as db:
        return db.get(RunnerMedal, runner.id)


def staff_json(event: Event, runner: Runner):
    profile = load_profile(runner)
    medal = load_medal(runner)
    return {"medal": runners.has_medal(profile.category), "medal_given_at": _time(medal.given_at) if medal else None,
            "full_name": runner.full_name, "bib": runner.bib, "bib_name": runner.bib_name,
            "distance": runner.distance, "shirt_size": runner.shirt_size, "category": profile.category,
            "terms_accepted": terms_accepted(runner, load_settings(event)),
            "shirt_received_at": _time(runner.shirt_received_at),
            "proxy_name": profile.proxy_name, "proxy_phone": profile.proxy_phone,
            "checked_in_at": _time(profile.checked_in_at), "proxy_declared": load_proxy(runner),
            "has_emergency": emergency.get(event.id, runner.id) is not None,   # chỉ có / không, nội dung xem riêng
            "token": runners.pickup_token(event.id, runner.id)}


def staff_can(request: Request, permission: str) -> bool:
    with database.SessionLocal() as db:
        account = db.get(AdminUser, request.state.staff_admin_id)
        return bool(account and permission in permissions.permissions_of(db, account))


@api.get("/events/{slug}/staff/emergency")
def staff_emergency(request: Request, t: str = "", bib: str = "", event: Event = Depends(get_staff)):
    """Người liên hệ khẩn cấp: chỉ khi nhân viên bấm xem, tài khoản cần quyền "emergency", có ghi nhật ký."""
    if not staff_can(request, emergency.PERMISSION):
        raise HTTPException(403, "Tài khoản này không có quyền xem thông tin khẩn cấp. Liên hệ Quản trị viên.")
    runner = staff_find(event, t[:64], bib[:32])
    admin.log_action(request.state.staff_user, "Xem liên hệ khẩn cấp",
                     f"{event.slug} BIB {runner.bib}: {runner.full_name} (trang quầy)")
    return JSONResponse({"bib": runner.bib, "full_name": runner.full_name,
                         "contact": emergency.public(emergency.get(event.id, runner.id))},
                        headers={"Cache-Control": "no-store"})


@api.get("/events/{slug}/staff/runner")
def staff_runner(t: str = "", bib: str = "", event: Event = Depends(get_staff)):
    return staff_json(event, staff_find(event, t[:64], bib[:32]))


@api.get("/events/{slug}/staff/search")
def staff_search(q: str = "", event: Event = Depends(get_staff)):
    """Tìm VĐV tại quầy theo số BIB, số CCCD/hộ chiếu hoặc tên (họ tên hay tên in trên BIB)."""
    q = " ".join(q[:100].split())
    if not q:
        raise HTTPException(400, "Nhập số BIB, số CCCD hoặc tên VĐV.")
    found: dict[int, Runner] = {}
    with database.SessionLocal() as db:
        base = select(Runner).where(Runner.event_id == event.id)
        number = vision.normalize_bib(q)
        if number:
            for r in db.scalars(base.where(Runner.bib == number)):
                found[r.id] = r
        id_number = runners.normalize_id_number(q)
        if id_number and settings.secret_key:
            for r in runners.find_for_login(db, event.id, id_number=id_number):
                found[r.id] = r
        if len(q) >= 2 and re.search(r"[^\W\d_]", q):
            like = runners.name_like(q)
            # tên trên BIB hay viết liền ("ChiHuy") hoặc tách khác danh sách: so cả khi bỏ hết dấu cách
            tight = runners.name_like(q.replace(" ", ""))
            for r in db.scalars(base.where(or_(Runner.full_name.like(like, escape="\\"),
                                               Runner.bib_name.like(like, escape="\\"),
                                               func.replace(Runner.bib_name, " ", "").like(tight, escape="\\")))
                                .order_by(Runner.bib).limit(300)):
                found.setdefault(r.id, r)
            # so thêm bản bỏ dấu ở Python: SQLite (và collation phân biệt dấu) không coi "tuan" = "Tuấn"
            key = runners.fold_name(q)
            extra = [rid for rid, full, nick in db.execute(select(Runner.id, Runner.full_name, Runner.bib_name)
                                                           .where(Runner.event_id == event.id))
                     if rid not in found and (key in runners.fold_name(nick) or key in runners.fold_name(full))]
            for r in db.scalars(base.where(Runner.id.in_(extra[:300]))) if extra else ():
                found.setdefault(r.id, r)
    if not found:
        raise HTTPException(404, "Không tìm thấy VĐV với số BIB, số CCCD hay tên này.")
    # khớp đúng tên trên BIB lên đầu, rồi đúng họ tên, rồi tên trên BIB có trọn chữ đã gõ, rồi bắt đầu bằng chữ đó
    key = runners.fold_name(q)
    def rank(r: Runner) -> tuple:
        bib_name, full = runners.fold_name(r.bib_name), runners.fold_name(r.full_name)
        words = [runners.fold_name(w) for w in r.bib_name.split()]
        return (0 if r.bib == vision.normalize_bib(q) else 1 if bib_name == key else 2 if full == key
                else 3 if key in words else 4 if bib_name.startswith(key) else 5, r.bib)
    ordered = sorted(found.values(), key=rank)
    rows = ordered[:30]
    with database.SessionLocal() as db:
        ids = [r.id for r in rows]
        cats = dict(db.execute(select(RunnerProfile.runner_id, RunnerProfile.category)
                               .where(RunnerProfile.runner_id.in_(ids))).all())
        given = set(db.scalars(select(RunnerMedal.runner_id).where(RunnerMedal.runner_id.in_(ids))))
    return {"total": len(ordered),
            "results": [{"bib": r.bib, "medal": runners.has_medal(cats.get(r.id, "")), "medal_given": r.id in given,
                         "full_name": r.full_name, "bib_name": r.bib_name, "distance": r.distance,
                         "received": bool(r.shirt_received_at), "token": runners.pickup_token(event.id, r.id)}
                        for r in rows]}


@api.post("/events/{slug}/staff/scan")
async def staff_scan(request: Request, event: Event = Depends(get_staff),
                     x_staff_session: str = Header("", max_length=64)):
    """Đọc QR từ một khung hình camera (JPEG) cho máy không tự đọc được (iPhone, Chrome trên Windows).
    Khung hình chỉ xử lý trong bộ nhớ, không lưu."""
    if request.app.state.scan_limit.retry_after(x_staff_session):
        raise HTTPException(429, "Quét quá nhanh, chờ một chút rồi thử lại.", headers={"Retry-After": "5"})
    data = await request.body()
    if not data or len(data) > 1_500_000:
        raise HTTPException(413, "Khung hình quá lớn.")
    try:
        text = await run_in_threadpool(vision.read_qr, data)
    except vision.BadImage as exc:
        raise HTTPException(400, str(exc)) from None
    return {"text": text}


@api.get("/events/{slug}/staff/stats")
def staff_stats(request: Request, event: Event = Depends(get_staff)):
    with database.SessionLocal() as db:
        total, received = db.execute(select(func.count(Runner.id), func.count(Runner.shirt_received_at))
                                     .where(Runner.event_id == event.id)).one()
        checked_in = db.scalar(select(func.count(RunnerProfile.runner_id)).where(
            RunnerProfile.event_id == event.id, RunnerProfile.checked_in_at.is_not(None)))
        medals = db.scalar(select(func.count(RunnerMedal.runner_id)).where(RunnerMedal.event_id == event.id))
    return {"total": total, "received": received, "checked_in": checked_in, "medals": medals, "default_mode": features.desk_mode(event.slug),
            "today": date.today().isoformat(), "can_emergency": staff_can(request, emergency.PERMISSION)}


@api.post("/events/{slug}/staff/pickup")
def staff_pickup(body: HandoverRequest, request: Request, event: Event = Depends(get_staff)):
    """Đánh dấu đã nhận đồ. Một câu UPDATE có điều kiện để 2 máy quét cùng lúc không phát trùng."""
    runner = staff_find(event, token=body.token)
    proxy_name = proxy_phone = ""
    if body.proxy:
        declared = load_proxy(runner)
        if not declared:
            raise HTTPException(400, "VĐV chưa khai báo người nhận thay trên Không gian Runner: chỉ VĐV được nhận.")
        proxy_name, proxy_phone = declared["name"], declared["phone"]
    runners.ensure_profile(runner)
    with database.SessionLocal.begin() as db:
        done = db.execute(update(Runner).where(Runner.id == runner.id, Runner.shirt_received_at.is_(None))
                          .values(shirt_received_at=datetime.now())).rowcount
        runner = db.get(Runner, runner.id)
        if done:
            profile = db.get(RunnerProfile, runner.id)
            profile.proxy_name, profile.proxy_phone = proxy_name, proxy_phone if proxy_name else ""
    if not done:
        raise HTTPException(409, f"VĐV này đã nhận đồ lúc {_time(runner.shirt_received_at).replace('T', ' ')}.")
    accept_terms_at_desk(event, runner, request.state.staff_user, "nhận Race Kit")
    runner = staff_find(event, token=body.token)
    admin.log_action(request.state.staff_user, "Phát đồ", f"{event.slug} BIB {runner.bib}" +
                     (f", nhận thay: {proxy_name} ({proxy_phone})" if proxy_name else ""))
    return staff_json(event, runner)


@api.post("/events/{slug}/staff/undo")
def staff_undo(body: PickupRequest, request: Request, event: Event = Depends(get_staff)):
    """Huỷ đánh dấu nhận đồ khi bấm nhầm."""
    runner = staff_find(event, token=body.token)
    runners.ensure_profile(runner)
    with database.SessionLocal.begin() as db:
        saved = db.get(Runner, runner.id)
        saved.shirt_received_at = None
        profile = db.get(RunnerProfile, runner.id)
        profile.proxy_name = profile.proxy_phone = ""
    admin.log_action(request.state.staff_user, "Huỷ phát đồ", f"{event.slug} BIB {runner.bib}")
    return staff_json(event, saved)


@api.post("/events/{slug}/staff/checkin")
def staff_checkin(body: PickupRequest, request: Request, event: Event = Depends(get_staff)):
    """Check-in chạy ngày Raceday. Cũng là UPDATE có điều kiện như phát đồ."""
    runner = staff_find(event, token=body.token)
    runners.ensure_profile(runner)
    with database.SessionLocal.begin() as db:
        done = db.execute(update(RunnerProfile).where(RunnerProfile.runner_id == runner.id,
                                                      RunnerProfile.checked_in_at.is_(None))
                          .values(checked_in_at=datetime.now())).rowcount
        at = db.get(RunnerProfile, runner.id).checked_in_at
    if not done:
        raise HTTPException(409, f"VĐV này đã check-in lúc {_time(at).replace('T', ' ')}.")
    accept_terms_at_desk(event, runner, request.state.staff_user, "check-in")
    admin.log_action(request.state.staff_user, "Check-in", f"{event.slug} BIB {runner.bib}")
    return staff_json(event, staff_find(event, token=body.token))


@api.post("/events/{slug}/staff/checkin/undo")
def staff_checkin_undo(body: PickupRequest, request: Request, event: Event = Depends(get_staff)):
    runner = staff_find(event, token=body.token)
    runners.ensure_profile(runner)
    with database.SessionLocal.begin() as db:
        db.get(RunnerProfile, runner.id).checked_in_at = None
    admin.log_action(request.state.staff_user, "Huỷ check-in", f"{event.slug} BIB {runner.bib}")
    return staff_json(event, runner)


@api.post("/events/{slug}/staff/medal")
def staff_medal(body: PickupRequest, request: Request, event: Event = Depends(get_staff)):
    """Phát huy chương ở vạch đích: chỉ VĐV đăng ký có huy chương, mỗi BIB một lần (khoá chính chặn trùng)."""
    runner = staff_find(event, token=body.token)
    if not runners.has_medal(load_profile(runner).category):
        raise HTTPException(409, f"BIB {runner.bib} đăng ký KHÔNG có huy chương.")
    try:
        with database.SessionLocal.begin() as db:
            db.add(RunnerMedal(runner_id=runner.id, event_id=event.id, given_at=datetime.now(),
                               given_by=request.state.staff_user))
    except IntegrityError:
        medal = load_medal(runner)
        at = _time(medal.given_at).replace("T", " ") if medal else ""
        raise HTTPException(409, f"BIB {runner.bib} đã nhận huy chương lúc {at}"
                                 f"{f' (do {medal.given_by} phát)' if medal and medal.given_by else ''}.") from None
    admin.log_action(request.state.staff_user, "Phát huy chương", f"{event.slug} BIB {runner.bib} ({runner.distance})")
    if not runner.certificate_file:   # đã về đích: mở chứng nhận ngay, tạo theo mẫu nếu chưa có (luồng nền)
        certgen.queue_missing(event.id, runner.id)
    return staff_json(event, runner)


@api.post("/events/{slug}/staff/medal/undo")
def staff_medal_undo(body: PickupRequest, request: Request, event: Event = Depends(get_staff)):
    runner = staff_find(event, token=body.token)
    with database.SessionLocal.begin() as db:
        medal = db.get(RunnerMedal, runner.id)
        if medal:
            db.delete(medal)
    admin.log_action(request.state.staff_user, "Huỷ phát huy chương", f"{event.slug} BIB {runner.bib}")
    return staff_json(event, runner)


def _certificate_file(slug: str, token: str):
    """(VĐV, đường dẫn file) của chứng nhận theo token, đã kiểm tra chức năng bật và minh chứng được duyệt."""
    with database.SessionLocal() as db:
        row = db.execute(select(Event, Runner).join(Runner, Runner.event_id == Event.id)
                         .where(Event.slug == slug, Event.is_active, Runner.certificate_token == token)).first()
    if not row:
        raise HTTPException(404, "Không tìm thấy chứng nhận.")
    event, runner = row
    require_feature(event, "certificate")
    if not proofs.can_download(event.id, runner.id):
        raise HTTPException(403, "Chứng nhận chỉ mở sau khi minh chứng hoàn thành của bạn được ban tổ chức duyệt.")
    if not surveys.can_download(event.id, runner.id):
        raise HTTPException(403, "Hoàn thành khảo sát ở Không gian Runner để nhận chứng nhận.")
    path = runners.cert_path(event.id, runner.certificate_file)
    if not path.is_file():
        raise HTTPException(404, "Không tìm thấy chứng nhận.")
    return event, runner, path


@api.get("/events/{slug}/certificates/{token}")
def certificate(slug: str, token: str):
    # Mở bằng thẻ <a> nên không gửi được header; token ngẫu nhiên đóng vai trò chìa khoá (như ảnh gốc).
    _, runner, path = _certificate_file(slug, token)
    return FileResponse(path, filename=f"chung-nhan-{runner.bib}{path.suffix}")


@api.get("/events/{slug}/certificates/{token}/view")
def certificate_view(slug: str, token: str):
    """Ảnh JPEG của chứng nhận để xem ngay trên trang (không tải file). Cùng điều kiện với link tải."""
    event, runner, _ = _certificate_file(slug, token)
    try:
        path = certgen.thumbnail(event.id, runner.certificate_file, "l")
    except certgen.CertError as exc:
        raise HTTPException(404, str(exc)) from None
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})


app = create_app()
