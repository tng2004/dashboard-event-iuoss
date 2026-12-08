"""Dashboard Tuyển sinh IU (/ts-admin, API /api/ts): mini game "Chơi game, nhận quà" và chatbot Zalo OA.

Game và chatbot là hai server Node riêng (D:\\tuyensinhiu-zalo\\server, D:\\tuyensinhiu-bot), dữ liệu ở MySQL của game.
Album không đọc DB đó: kiểm tra tài khoản + quyền ts.* rồi chuyển tiếp tới API quản trị của game
(`/api/admin/*`, header x-admin-pin = TS_GAME_ADMIN_PIN), nên trang /admin cũ của game vẫn chạy song song.
Thao tác ghi được ghi vào nhật ký chung (action bắt đầu bằng "Tuyển sinh:").
"""
import json
import re
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from . import db as database
from . import permissions
from .admin import _ip, log_action, need
from .admin import is_hub as admin_is_hub
from .config import settings
from .db import AdminUser

router = APIRouter(prefix="/api/ts")
zalo = APIRouter()   # /zalo/webhook, /zalo/oauth/callback trên HUB_HOST: chuyển tiếp sang chatbot
ROUTE = re.compile(r"[a-z][a-z0-9.-]{0,40}")
TIMEOUT = httpx.Timeout(15.0, connect=3.0)
# Mô tả thao tác ghi cho nhật ký (route POST của game -> chữ hiển thị)
WRITES = {
    "stock": "Sửa kho quà / tỉ lệ", "settings": "Sửa cài đặt Bắt quà rơi", "school": "Thêm / sửa trường",
    "school-verify": "Xác minh trường", "school-delete": "Xoá trường", "school-adopt": "Nhận trường học sinh tự nhập",
    "schools-import": "Nhập danh sách trường (CSV)", "test-player": "Tạo người chơi thử",
    "grant": "Cấp lượt cho người chơi thử", "clean-test": "Xoá dữ liệu thử",
}


def enabled() -> bool:
    return bool(settings.ts_game_url)


def _base(url: str) -> str:
    return url.rstrip("/")


def game_call(method: str, path: str, *, query: str = "", body: bytes | None = None,
              ip: str = "", staff: bool = False) -> httpx.Response:
    """Gọi API của game (quản trị: x-admin-pin; quầy: x-staff-pin). Lỗi kết nối thành 502 có lời nhắn dễ hiểu.
    `ip` (IP thật của người dùng) gửi kèm để game giới hạn tần suất theo từng người, không gộp chung IP của Album."""
    if not enabled():
        raise HTTPException(503, "Chưa cấu hình TS_GAME_URL nên dashboard Tuyển sinh đang tắt.")
    url = f"{_base(settings.ts_game_url)}{path}" + (f"?{query}" if query else "")
    headers = {"content-type": "application/json"}
    if staff:
        headers["x-staff-pin"] = settings.ts_game_staff_pin
    else:
        headers["x-admin-pin"] = settings.ts_game_admin_pin
    if ip:
        headers["cf-connecting-ip"] = ip
    try:
        return httpx.request(method, url, content=body, headers=headers, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Không kết nối được server mini game ({exc.__class__.__name__}).") from exc


def _error_of(res: httpx.Response) -> str:
    try:
        data = res.json()
    except ValueError:
        data = {}
    return str(data.get("error") or data.get("detail") or f"Server mini game báo lỗi {res.status_code}.")


def _relay(res: httpx.Response, staff: bool = False) -> Response:
    """Trả nguyên kết quả của game; lỗi đổi sang {"detail": ...} như các API khác của Album.
    401 của game (sai ADMIN_PIN / STAFF_PIN) không được trả 401, vì trang sẽ tưởng phiên Album hết hạn."""
    if res.status_code >= 400:
        code = 502 if res.status_code == 401 else res.status_code
        wrong = ("Mã quầy của game (TS_GAME_STAFF_PIN) không khớp STAFF_PIN của game." if staff else
                 "Mã quản trị của game (TS_GAME_ADMIN_PIN) không khớp ADMIN_PIN của game.")
        detail = wrong if res.status_code == 401 else _error_of(res)
        return Response(json.dumps({"detail": detail}, ensure_ascii=False), status_code=code,
                        media_type="application/json")
    headers = {k: v for k, v in res.headers.items() if k.lower() in ("content-disposition",)}
    return Response(res.content, status_code=res.status_code, headers=headers,
                    media_type=res.headers.get("content-type", "application/json"))


def _check_route(name: str) -> str:
    if not ROUTE.fullmatch(name):
        raise HTTPException(404, "Không có chức năng này.")
    return name


@router.get("/info")
def info(_admin: AdminUser = Depends(need("ts.view", "ts.redeem", "admins"))):
    """Địa chỉ trang học sinh (để dẫn link: trang quầy, link người chơi thử) và quyền của tài khoản."""
    with database.SessionLocal() as db:
        have = permissions.permissions_of(db, _admin)
    return {"public_url": _base(settings.ts_public_url) or None, "can_view": bool(have & {"ts.view", "admins"}),
            "bot": bool(settings.ts_bot_url or settings.ts_bot_dir), "bot_files": bool(settings.ts_bot_dir),
            "can_manage": bool(have & {"ts.manage", "admins"}), "can_export": bool(have & {"ts.export", "admins"}),
            "can_redeem": bool(settings.ts_game_staff_pin) and bool(have & {"ts.redeem", "ts.manage", "admins"})}


@router.get("/provinces")
def provinces(_admin: AdminUser = Depends(need("ts.view", "admins"))):
    return _relay(game_call("GET", "/api/provinces"))


@router.get("/game/export.csv")
def export_csv(admin: AdminUser = Depends(need("ts.export", "admins"))):
    res = game_call("GET", "/api/admin/export.csv")
    if res.status_code < 400:
        log_action(admin.username, "Tuyển sinh: Xuất CSV người chơi")
    return _relay(res)


@router.get("/game/{name}")
def game_get(name: str, request: Request, _admin: AdminUser = Depends(need("ts.view", "admins"))):
    return _relay(game_call("GET", f"/api/admin/{_check_route(name)}", query=request.url.query, ip=_ip(request)))


@router.post("/game/{name}")
async def game_post(name: str, request: Request, admin: AdminUser = Depends(need("ts.manage", "admins"))):
    _check_route(name)
    body = await request.body()
    res = await run_in_threadpool(game_call, "POST", f"/api/admin/{name}", body=body or b"{}", ip=_ip(request))
    if res.status_code < 400:
        detail = ""
        try:
            sent = json.loads(body or b"{}")
            detail = str(sent.get("name") or sent.get("finalName") or sent.get("prizeId") or "")[:200]
        except ValueError:
            pass
        log_action(admin.username, f"Tuyển sinh: {WRITES.get(name, name)}", detail)
    return _relay(res)


# ---------- Quầy đổi quà (API /api/staff/* của game, thay cho trang /quay + mã quầy) ----------
STAFF_ACTIONS = {"lookup": None, "redeem": "Trao quà tại quầy", "undo": "Hoàn tác trao quà"}
GIFT_CODE = re.compile(r"[0-9]{6}")


def _staff_enabled() -> None:
    if not settings.ts_game_staff_pin:
        raise HTTPException(404, "Chưa cấu hình TS_GAME_STAFF_PIN nên quầy đổi quà trên dashboard đang tắt.")


@router.get("/staff/recent")
def staff_recent(request: Request, _admin: AdminUser = Depends(need("ts.redeem", "ts.manage", "admins"))):
    _staff_enabled()
    return _relay(game_call("GET", "/api/staff/recent", ip=_ip(request), staff=True), staff=True)


@router.post("/staff/{action}")
async def staff_action(action: str, request: Request,
                       admin: AdminUser = Depends(need("ts.redeem", "ts.manage", "admins"))):
    _staff_enabled()
    if action not in STAFF_ACTIONS:
        raise HTTPException(404, "Không có chức năng này.")
    try:
        code = str(json.loads(await request.body() or b"{}").get("code") or "").strip()
    except (ValueError, AttributeError):
        code = ""
    if not GIFT_CODE.fullmatch(code):
        raise HTTPException(400, "Mã quà gồm 6 chữ số.")
    body = json.dumps({"code": code}).encode()
    res = await run_in_threadpool(game_call, "POST", f"/api/staff/{action}", body=body, ip=_ip(request), staff=True)
    if res.status_code < 400 and STAFF_ACTIONS[action]:
        log_action(admin.username, f"Tuyển sinh: {STAFF_ACTIONS[action]}", code)
    return _relay(res, staff=True)


def bot_status() -> dict | None:
    """Tình trạng chatbot qua /health của nó: có AI không, số đoạn tài liệu. None khi chưa cấu hình."""
    if not settings.ts_bot_url:
        return None
    try:
        res = httpx.get(f"{_base(settings.ts_bot_url)}/health", timeout=httpx.Timeout(3.0))
        data = res.json() if res.status_code == 200 else {}
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "error": f"Không kết nối được chatbot ({exc.__class__.__name__})."}
    if not data.get("ok"):
        return {"ok": False, "error": f"Chatbot trả lời bất thường (mã {res.status_code})."}
    return {"ok": True, "llm": bool(data.get("llm")), "kb": data.get("kb"), "zalo": data.get("zalo")}


def zalo_urls() -> dict:
    """Địa chỉ điền vào developers.zalo.me (Webhook, Callback URL của Official Account)."""
    base = f"https://{settings.hub_host}" if settings.hub_host else ""
    return {"webhook": f"{base}/zalo/webhook" if base else None, "callback": f"{base}/zalo/oauth/callback" if base else None}


@router.get("/bot")
def bot(_admin: AdminUser = Depends(need("ts.view", "admins"))):
    status = bot_status()
    if status is None:
        raise HTTPException(404, "Chưa cấu hình TS_BOT_URL.")
    return {**status, "urls": zalo_urls()}


@router.post("/bot/zalo/connect")
def bot_zalo_connect(admin: AdminUser = Depends(need("ts.manage", "admins"))):
    """Lấy link cấp quyền Zalo OA (OAuth v4 + PKCE) từ chatbot; mở bằng tài khoản Zalo quản trị OA."""
    if not settings.ts_bot_url:
        raise HTTPException(404, "Chưa cấu hình TS_BOT_URL.")
    try:
        res = httpx.post(f"{_base(settings.ts_bot_url)}/oauth/start", timeout=httpx.Timeout(5.0))
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Chatbot không chạy nên chưa lấy được link cấp quyền.") from exc
    if res.status_code != 200:
        raise HTTPException(502 if res.status_code >= 500 or res.status_code == 404 else 400, _error_of(res))
    log_action(admin.username, "Tuyển sinh: Bắt đầu kết nối Zalo OA")
    return {"url": res.json().get("url")}


def _zalo_host_ok(request: Request) -> None:
    if not settings.ts_bot_url or (settings.hub_host and not admin_is_hub(request)):
        raise HTTPException(404, "Not Found")


@zalo.post("/zalo/webhook")
async def zalo_webhook(request: Request):
    """Zalo gửi sự kiện OA tới đây; chuyển nguyên văn (body + chữ ký) sang chatbot, chatbot tự kiểm tra chữ ký."""
    _zalo_host_ok(request)
    body = await request.body()
    headers = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "x-zevent-signature")}
    try:
        res = await run_in_threadpool(httpx.post, f"{_base(settings.ts_bot_url)}/zalo/webhook", content=body,
                                      headers=headers, timeout=httpx.Timeout(10.0, connect=3.0))
    except httpx.HTTPError:
        return Response('{"error":"bot unavailable"}', status_code=503, media_type="application/json")
    return Response(res.content, status_code=res.status_code, media_type="application/json")


@zalo.get("/zalo/oauth/callback")
def zalo_oauth_callback(request: Request):
    """Zalo chuyển trình duyệt về đây sau khi quản trị OA đồng ý; chatbot đổi code lấy token (kiểm tra state)."""
    _zalo_host_ok(request)
    try:
        res = httpx.get(f"{_base(settings.ts_bot_url)}/zalo/oauth/callback", params=dict(request.query_params),
                        timeout=httpx.Timeout(30.0, connect=3.0))
    except httpx.HTTPError:
        return HTMLResponse("<!doctype html><meta charset=utf-8><h2>Chatbot không chạy</h2><p>Bật chatbot rồi kết nối lại.</p>",
                            status_code=503, headers={"Cache-Control": "no-store"})
    return HTMLResponse(res.text, status_code=res.status_code, headers={"Cache-Control": "no-store"})


# ---------- Chatbot: đọc thẳng thư mục của bot (cùng máy) ----------
# logs/YYYY-MM-DD.jsonl do bot ghi (đã ẩn danh: u là hash, tên/trường thay bằng [TEN]...), kb/*.md là tài liệu tư vấn.
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
KB_PATH = re.compile(r"(_mau/)?[a-z0-9][a-z0-9-]{0,60}\.md")
KB_MAX = 300_000
REASONS = {"ok": "Đã trả lời", "nguy-co": "Nguy cơ (khẩn cấp)", "yeu-cau-nguoi-that": "Muốn gặp người thật",
           "nhay-cam": "Nhạy cảm / khiếu nại", "khong-co-du-lieu": "Không có dữ liệu", "mo-hinh-yeu-cau": "AI tự chuyển người",
           "game": "Hỏi mini game", "ma-sai": "Mã tư vấn sai", "lien-ket-hoc-sinh": "Nhập mã tư vấn", "loi": "Lỗi"}


def _bot_dir() -> Path:
    if not settings.ts_bot_dir:
        raise HTTPException(404, "Chưa cấu hình TS_BOT_DIR.")
    path = Path(settings.ts_bot_dir)
    if not path.is_dir():
        raise HTTPException(503, "Không thấy thư mục chatbot (TS_BOT_DIR).")
    return path


def _read_log(file: Path) -> list[dict]:
    out = []
    try:
        lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def _reason(item: dict) -> str:
    return "loi" if item.get("error") else str(item.get("reason") or ("ok" if not item.get("handoff") else "?"))


@router.get("/bot/stats")
def bot_stats(days: int = 14, _admin: AdminUser = Depends(need("ts.view", "admins"))):
    """Số câu hỏi theo ngày, tỉ lệ chuyển người, lý do, tài liệu được dùng nhiều nhất."""
    logs = _bot_dir() / "logs"
    days = max(1, min(days, 90))
    today = date.today()
    out_days, reasons, docs, users = [], Counter(), Counter(), set()
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        items = _read_log(logs / f"{d}.jsonl")
        row = {"date": d, "total": len(items), "handoff": 0, "errors": 0, "llm": 0, "linked": 0, "users": 0}
        day_users = set()
        for it in items:
            reasons[_reason(it)] += 1
            row["handoff"] += bool(it.get("handoff"))
            row["errors"] += bool(it.get("error"))
            row["llm"] += bool(it.get("llm"))
            row["linked"] += bool(it.get("linked"))
            if it.get("u"):
                day_users.add(it["u"])
            for chunk in (it.get("top") or [])[:1]:
                docs[str(chunk).split("#")[0]] += 1
        row["users"] = len(day_users)
        users |= day_users
        out_days.append(row)
    total = sum(r["total"] for r in out_days)
    handoff = sum(r["handoff"] for r in out_days)
    return {"days": out_days, "total": total, "handoff": handoff, "users": len(users),
            "errors": sum(r["errors"] for r in out_days), "linked": sum(r["linked"] for r in out_days),
            "reasons": [{"id": k, "label": REASONS.get(k, k), "n": n} for k, n in reasons.most_common()],
            "docs": [{"name": k, "n": n} for k, n in docs.most_common(10)]}


@router.get("/bot/logs")
def bot_logs(day: str = "", only: str = "", q: str = "", _admin: AdminUser = Depends(need("ts.view", "admins"))):
    """Hỏi đáp của một ngày (mới nhất trước). only: handoff | answered | error."""
    logs = _bot_dir() / "logs"
    dates = sorted((f.stem for f in logs.glob("*.jsonl") if DAY.fullmatch(f.stem)), reverse=True) if logs.is_dir() else []
    day = day if DAY.fullmatch(day or "") else (dates[0] if dates else date.today().isoformat())
    items = _read_log(logs / f"{day}.jsonl")
    needle = q.strip().lower()
    rows = []
    for it in reversed(items):
        if only == "handoff" and not it.get("handoff"):
            continue
        if only == "answered" and (it.get("handoff") or it.get("error")):
            continue
        if only == "error" and not it.get("error"):
            continue
        if needle and needle not in f"{it.get('q', '')} {it.get('a', '')}".lower():
            continue
        rows.append({"t": it.get("t"), "u": it.get("u"), "q": it.get("q", ""), "a": it.get("a", ""),
                     "error": it.get("error"), "handoff": bool(it.get("handoff")), "reason": _reason(it),
                     "reason_label": REASONS.get(_reason(it), _reason(it)), "top": it.get("top") or [],
                     "llm": bool(it.get("llm")), "linked": bool(it.get("linked"))})
        if len(rows) >= 300:
            break
    return {"day": day, "dates": dates[:120], "total": len(items), "items": rows}


def _front(text: str) -> dict:
    m = re.match(r"---\r?\n([\s\S]*?)\r?\n---", text)
    meta = {}
    for line in (m.group(1).splitlines() if m else []):
        k = re.match(r"([\w-]+):\s*(.*)$", line)
        if k:
            meta[k.group(1)] = k.group(2).strip()
    return meta


def _kb_info(rel: str, text: str) -> dict:
    meta = _front(text)
    sections = len(re.findall(r"^## ", text, re.M))
    warn = []
    if meta.get("trang_thai") != "cho-du-lieu":
        if not meta.get("nam") or not meta.get("nguon") or meta.get("nguon", "").startswith("("):
            warn.append("Thiếu 'nam' hoặc 'nguon' (văn bản chính thức).")
        if "(nội dung)" in text or "(tiêu đề mục" in text:
            warn.append("Còn mục mẫu chưa điền.")
    return {"path": rel, "nam": meta.get("nam", ""), "nguon": meta.get("nguon", ""),
            "trang_thai": meta.get("trang_thai", ""), "sample": rel.startswith("_mau/"),
            "active": meta.get("trang_thai") != "cho-du-lieu" and not rel.startswith("_mau/"),
            "sections": sections, "warnings": warn}


def _kb_file(rel: str) -> Path:
    kb = _bot_dir() / "kb"
    if not KB_PATH.fullmatch(rel or ""):
        raise HTTPException(400, "Tên file tài liệu chỉ gồm chữ thường không dấu, số, gạch nối, đuôi .md.")
    path = (kb / rel).resolve()
    if kb.resolve() not in path.parents:
        raise HTTPException(400, "Đường dẫn không hợp lệ.")
    return path


@router.get("/bot/kb")
def bot_kb(_admin: AdminUser = Depends(need("ts.view", "admins"))):
    kb = _bot_dir() / "kb"
    files = []
    for f in sorted(kb.rglob("*.md")) if kb.is_dir() else []:
        rel = f.relative_to(kb).as_posix()
        if not KB_PATH.fullmatch(rel):
            continue
        info = _kb_info(rel, f.read_text(encoding="utf-8", errors="replace"))
        info.update(size=f.stat().st_size, mtime=int(f.stat().st_mtime * 1000))
        files.append(info)
    return {"files": files}


@router.get("/bot/kb/file")
def bot_kb_read(path: str, _admin: AdminUser = Depends(need("ts.view", "admins"))):
    f = _kb_file(path)
    if not f.is_file():
        raise HTTPException(404, "Không có file này.")
    return {"path": path, "content": f.read_text(encoding="utf-8", errors="replace"), "mtime": int(f.stat().st_mtime * 1000)}


def _reload_bot_kb() -> bool:
    """Bot chỉ có /reload-kb khi chạy DEV=1; không có thì cần khởi động lại bot."""
    if not settings.ts_bot_url:
        return False
    try:
        return httpx.post(f"{_base(settings.ts_bot_url)}/reload-kb", timeout=httpx.Timeout(5.0)).status_code == 200
    except httpx.HTTPError:
        return False


@router.post("/bot/kb/file")
async def bot_kb_save(request: Request, admin: AdminUser = Depends(need("ts.manage", "admins"))):
    try:
        data = json.loads(await request.body() or b"{}")
    except ValueError as exc:
        raise HTTPException(400, "Dữ liệu không hợp lệ.") from exc
    rel, content = str(data.get("path") or ""), data.get("content")
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(400, "Nội dung trống.")
    if len(content.encode("utf-8")) > KB_MAX:
        raise HTTPException(413, "Tài liệu quá dài (tối đa 300 KB một file).")
    f = _kb_file(rel)
    if data.get("create"):
        if f.exists():
            raise HTTPException(409, "Đã có file trùng tên.")
    else:
        if not f.is_file():
            raise HTTPException(404, "Không có file này.")
        if data.get("mtime") is not None and int(f.stat().st_mtime * 1000) != int(data["mtime"]):
            raise HTTPException(409, "File vừa được người khác sửa. Tải lại rồi sửa tiếp.")
        # bản sao trước khi ghi đè (đuôi .bak nên bot không nạp)
        f.with_name(f"{f.name}.{time.strftime('%Y%m%d-%H%M%S')}.bak").write_bytes(f.read_bytes())
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    log_action(admin.username, "Tuyển sinh: " + ("Thêm" if data.get("create") else "Sửa") + " tài liệu chatbot", rel)
    reloaded = await run_in_threadpool(_reload_bot_kb)
    return {"ok": True, "mtime": int(f.stat().st_mtime * 1000), "reloaded": reloaded,
            "info": _kb_info(rel, content)}


def hub_summary() -> dict:
    """Thẻ Tuyển sinh trên dashboard tổng: số liệu nhanh của game + tình trạng chatbot. Không ném lỗi."""
    out = {"url": "/ts-admin", "public_url": _base(settings.ts_public_url) or None, "bot": None}
    try:
        res = httpx.get(f"{_base(settings.ts_game_url)}/api/admin/overview",
                        headers={"x-admin-pin": settings.ts_game_admin_pin}, timeout=httpx.Timeout(4.0))
        if res.status_code != 200:
            raise RuntimeError("sai TS_GAME_ADMIN_PIN" if res.status_code == 401 else _error_of(res))
        data = res.json()
        players, gifts = data.get("players", {}), data.get("gifts", {})
        out.update(ok=True, players=players.get("total", 0), today=players.get("today", 0),
                   tests=players.get("tests", 0), gifts=gifts.get("total", 0), redeemed=gifts.get("redeemed", 0))
    except Exception as exc:   # game tắt / sai mã: thẻ vẫn hiện, báo lỗi
        out.update(ok=False, error=str(exc)[:200] or exc.__class__.__name__)
    out["bot"] = bot_status()
    if settings.ts_bot_dir:
        out["bot_today"] = len(_read_log(Path(settings.ts_bot_dir) / "logs" / f"{date.today().isoformat()}.jsonl"))
    return out
