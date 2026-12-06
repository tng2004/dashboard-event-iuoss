"""API của module Chứng nhận (đợt chứng nhận cho workshop / sự kiện khác, app/certbatch.py).

- Quản trị: /api/admin/cert-batches/* (cùng tài khoản, phiên, nhật ký với /admin; quyền `cert.batches`).
  Trang quản trị /cert-admin (app/static/certs/), mở từ dashboard tổng.
- Công khai: /api/certs/* cho trang tra cứu /chung-nhan/<slug> và link xem/tải trong email (token là chìa khoá).
"""
from __future__ import annotations

import time
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import certbatch, certgen
from .admin import get_admin, log_action, need
from .certgen import CertError
from .db import AdminUser
from .limits import RateLimiter
from .mailer import smtp_config

router = APIRouter(prefix="/api/admin/cert-batches", dependencies=[Depends(need("cert.batches"))])
public = APIRouter(prefix="/api/certs")
_lookup_limit = RateLimiter(20)
_layout_logged: dict[tuple[str, int], float] = {}
MEDIA = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}


def _err(exc: CertError) -> HTTPException:
    text = str(exc)
    return HTTPException(404 if text.startswith("Không tìm thấy") else 400, text)


def _batch(batch_id: int):
    try:
        return certbatch.get(batch_id)
    except CertError as exc:
        raise _err(exc) from None


def _job_for(batch_id: int) -> tuple[dict | None, bool]:
    job = certbatch.job_status()
    if not job:
        return None, False
    if job.get("batch_id") == batch_id:
        return job, False
    return None, bool(job.get("running"))


def _state(batch_id: int, request: Request | None = None) -> dict:
    batch = _batch(batch_id)
    conf = certbatch.config_of(batch)
    job, busy = _job_for(batch_id)
    stats = certbatch.counts([batch_id]).get(batch_id)
    smtp = smtp_config()
    base = certbatch.origin() or (str(request.base_url).rstrip("/") if request else "")
    return {"batch": certbatch.batch_json(batch, stats), "config": conf, "fonts": certgen.list_fonts(),
            "font_groups": certgen.FONT_GROUPS, "pdf_supported": certgen.pdf_supported(),
            "builtin": certbatch.BUILTIN, "unknown": certbatch.unknown_fields(batch, conf) if conf else [],
            "job": job, "busy": busy, "mail": certbatch.mail_of(batch), "mail_fields": certbatch.mail_fields(batch),
            "smtp": {"ready": bool(smtp["host"] and smtp["from"]), "from": smtp["from"], "from_name": smtp["from_name"]},
            "lookup_url": certbatch.lookup_link(base, batch.slug), "public_url_set": bool(certbatch.origin()),
            "lookups": certbatch.LOOKUPS}


# ---------- Đợt ----------

class BatchCreate(BaseModel):
    name: str = Field(max_length=200)
    description: str = Field("", max_length=2000)
    copy_from: int | None = None


class BatchEdit(BaseModel):
    name: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=2000)
    is_public: bool | None = None
    lookup: str | None = Field(None, max_length=16)


@router.get("")
def batches():
    return {"batches": certbatch.list_batches(), "job": certbatch.job_status() or None}


@router.post("")
def create_batch(body: BatchCreate, request: Request, admin: AdminUser = Depends(get_admin)):
    try:
        batch = certbatch.create(body.name, body.description, admin.username, body.copy_from)
    except CertError as exc:
        raise _err(exc) from None
    log_action(admin.username, "Chứng nhận: tạo đợt", f"{batch.name} ({batch.slug})"
               + (f", nhân bản từ đợt #{body.copy_from}" if body.copy_from else ""))
    return _state(batch.id, request)


@router.get("/{batch_id}")
def batch_state(batch_id: int, request: Request):
    return _state(batch_id, request)


@router.patch("/{batch_id}")
def edit_batch(batch_id: int, body: BatchEdit, request: Request, admin: AdminUser = Depends(get_admin)):
    old = _batch(batch_id)
    try:
        batch = certbatch.update(batch_id, body.name, body.description, body.is_public, body.lookup)
    except CertError as exc:
        raise _err(exc) from None
    if body.is_public is not None and body.is_public != old.is_public:
        log_action(admin.username, "Chứng nhận: " + ("mở" if body.is_public else "đóng") + " trang tra cứu", batch.name)
    elif body.name is not None or body.description is not None or body.lookup is not None:
        log_action(admin.username, "Chứng nhận: sửa đợt", batch.name)
    return _state(batch_id, request)


@router.delete("/{batch_id}")
def delete_batch(batch_id: int, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    try:
        certbatch.remove(batch_id)
    except CertError as exc:
        raise _err(exc) from None
    log_action(admin.username, "Chứng nhận: xoá đợt", f"{batch.name} ({batch.slug})")
    return {"ok": True}


class Columns(BaseModel):
    columns: list[dict] = Field(max_length=certbatch.MAX_COLUMNS + 5)


@router.put("/{batch_id}/columns")
def save_columns(batch_id: int, body: Columns, request: Request, admin: AdminUser = Depends(get_admin)):
    _batch(batch_id)
    try:
        certbatch.set_columns(batch_id, body.columns)
    except CertError as exc:
        raise _err(exc) from None
    log_action(admin.username, "Chứng nhận: sửa cột", _batch(batch_id).name)
    return _state(batch_id, request)


# ---------- Mẫu & bố cục ----------

@router.post("/{batch_id}/certificates/template")
async def upload_template(batch_id: int, request: Request, file: UploadFile = File(), relocate: bool = Form(True),
                          admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    data = await file.read()
    try:
        result = await run_in_threadpool(certbatch.set_template, batch_id, data, file.filename or "", relocate)
    except CertError as exc:
        raise _err(exc) from None
    conf = result["config"]
    log_action(admin.username, "Chứng nhận: tải mẫu", f"{batch.name}: {conf['name']} "
               f"({'PDF' if conf['kind'] == 'pdf' else 'ảnh'} {round(conf['width'])}×{round(conf['height'])}, "
               f"định vị: {result['located']['method']})")
    return {**_state(batch_id, request), "located": result["located"]}


class Layout(BaseModel):
    fields: list[dict] = Field(max_length=certbatch.MAX_FIELDS)
    output: str = Field("pdf", pattern="^(pdf|png|jpg)$")


class Preview(Layout):
    recipient: int | None = None
    longest: bool = False
    download: bool = False


@router.put("/{batch_id}/certificates/template")
def save_layout(batch_id: int, body: Layout, request: Request, admin: AdminUser = Depends(get_admin)):
    try:
        certbatch.save_layout(batch_id, body.fields, body.output)
    except CertError as exc:
        raise _err(exc) from None
    key = (admin.username, batch_id)   # tự lưu liên tục: nhật ký tối đa 10 phút một lần
    if time.monotonic() - _layout_logged.get(key, -1e9) > 600:
        _layout_logged[key] = time.monotonic()
        log_action(admin.username, "Chứng nhận: chỉnh bố cục", _batch(batch_id).name)
    return _state(batch_id, request)


@router.delete("/{batch_id}/certificates/template")
def delete_template(batch_id: int, request: Request, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    certbatch.delete_template(batch_id)
    log_action(admin.username, "Chứng nhận: xoá mẫu", batch.name)
    return _state(batch_id, request)


@router.get("/{batch_id}/certificates/background")
def background(batch_id: int):
    batch = _batch(batch_id)
    conf = certbatch.config_of(batch)
    if not conf:
        raise HTTPException(404, "Chưa có mẫu chứng nhận.")
    try:
        png = certgen.background(conf, certbatch.template_bytes(batch_id, conf))
    except CertError as exc:
        raise _err(exc) from None
    return Response(png, media_type="image/png")


@router.get("/{batch_id}/sample")
def sample(batch_id: int, recipient: int | None = None, longest: bool = False):
    return certbatch.sample_values(_batch(batch_id), recipient, longest)


@router.post("/{batch_id}/certificates/preview")
def preview(batch_id: int, body: Preview):
    batch = _batch(batch_id)
    conf = certbatch.config_of(batch)
    if not conf:
        raise HTTPException(400, "Chưa có mẫu chứng nhận: hãy tải mẫu lên trước.")
    try:
        conf = {**conf, "fields": certbatch.clean_fields(body.fields), "output": body.output}
        picked = certbatch.sample_values(batch, body.recipient, body.longest)
        data = certbatch.template_bytes(batch_id, conf)
        if body.download:
            content = certgen.render(conf, data, picked["values"])
            name = f"Chung nhan mau - {certbatch.safe_name(picked['values'].get('ho_ten', ''))}.{body.output}"
            return Response(content, media_type=MEDIA[body.output],
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
        return Response(certgen.preview(conf, data, picked["values"]), media_type="image/png",
                        headers={"Cache-Control": "no-store"})
    except CertError as exc:
        raise _err(exc) from None


# ---------- Người nhận ----------

class RecipientBody(BaseModel):
    data: dict


class Ids(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=certbatch.MAX_ROWS)


@router.get("/{batch_id}/recipients")
def recipients(batch_id: int, q: str = "", status: str = "all", page: int = 1, size: int = 50):
    _batch(batch_id)
    return certbatch.list_recipients(batch_id, q[:100], status, max(1, page), max(10, min(size, 200)))


@router.post("/{batch_id}/recipients")
def add_recipient(batch_id: int, body: RecipientBody, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    try:
        r = certbatch.save_recipient(batch_id, body.data)
    except CertError as exc:
        raise _err(exc) from None
    log_action(admin.username, "Chứng nhận: thêm người nhận", f"{batch.name}: {r['name']}")
    return r


@router.put("/{batch_id}/recipients/{rid}")
def edit_recipient(batch_id: int, rid: int, body: RecipientBody, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    try:
        r = certbatch.save_recipient(batch_id, body.data, rid)
    except CertError as exc:
        raise _err(exc) from None
    log_action(admin.username, "Chứng nhận: sửa người nhận", f"{batch.name}: {r['name']}")
    return r


@router.post("/{batch_id}/recipients/delete")
def delete_recipients(batch_id: int, body: Ids, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    n = certbatch.delete_recipients(batch_id, body.ids)
    log_action(admin.username, "Chứng nhận: xoá người nhận", f"{batch.name}: {n} người")
    return {"deleted": n}


@router.post("/{batch_id}/recipients/import")
async def import_recipients(batch_id: int, request: Request, file: UploadFile = File(), replace: bool = Form(False),
                            dry_run: bool = Form(False), admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    data = await file.read()
    try:
        rows = certbatch.parse_table(data, file.filename or "")
        result = await run_in_threadpool(certbatch.import_table, batch_id, rows, replace, dry_run)
    except CertError as exc:
        raise _err(exc) from None
    if not dry_run:
        log_action(admin.username, "Chứng nhận: nhập danh sách",
                   f"{batch.name}: {file.filename} – thêm {result['added']}, cập nhật {result['updated']}"
                   + (", thay toàn bộ" if replace else "") + (f", {result['error_count']} dòng lỗi" if result["error_count"] else ""))
        result["state"] = _state(batch_id, request)
    return result


@router.get("/{batch_id}/recipients.csv")
def export_recipients(batch_id: int, request: Request, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    text = certbatch.export_csv(batch_id, certbatch.origin() or str(request.base_url).rstrip("/"))
    log_action(admin.username, "Chứng nhận: xuất CSV", batch.name)
    name = f"nguoi-nhan-{batch.slug}-{date.today():%Y%m%d}.csv"
    return Response(text.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------- Tạo, xem, tải ----------

class Generate(BaseModel):
    scope: str = Field("missing", pattern="^(missing|all)$")
    ids: list[int] = Field(default_factory=list, max_length=certbatch.MAX_ROWS)


@router.post("/{batch_id}/generate")
def generate(batch_id: int, body: Generate, request: Request, admin: AdminUser = Depends(get_admin)):
    try:
        certbatch.start_generate(batch_id, admin.username, body.scope, body.ids or None)
    except CertError as exc:
        raise _err(exc) from None
    return _state(batch_id, request)


@router.post("/{batch_id}/recipients/{rid}/generate")
def generate_one(batch_id: int, rid: int, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    try:
        r = certbatch.generate_one(batch_id, rid)
    except CertError as exc:
        raise _err(exc) from None
    log_action(admin.username, "Chứng nhận: tạo", f"{batch.name}: {r['name']}")
    return r


@router.post("/job/stop")
def stop():
    certbatch.stop_job()
    return {"job": certbatch.job_status()}


@router.get("/job/status")
def job():
    return {"job": certbatch.job_status() or None}


@router.delete("/{batch_id}/made")
def remove_made(batch_id: int, request: Request, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    job, _ = _job_for(batch_id)
    if job and job.get("running"):
        raise HTTPException(409, "Đợt này đang tạo hoặc gửi chứng nhận: hãy dừng trước.")
    n = certbatch.remove_made(batch_id)
    log_action(admin.username, "Chứng nhận: gỡ toàn bộ chứng nhận đã tạo", f"{batch.name}: {n}")
    return {**_state(batch_id, request), "removed": n}


def _recipient(batch_id: int, rid: int):
    from . import db as database
    from .db import CertRecipient
    with database.SessionLocal() as db:
        r = db.get(CertRecipient, rid)
        if not r or r.batch_id != batch_id:
            raise HTTPException(404, "Không tìm thấy người nhận.")
        db.expunge(r)
    return r


@router.get("/{batch_id}/recipients/{rid}/view")
def view_one(batch_id: int, rid: int, size: str = "l"):
    try:
        path = certbatch.thumbnail(batch_id, _recipient(batch_id, rid), size)
    except CertError as exc:
        raise _err(exc) from None
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{batch_id}/recipients/{rid}/file")
def file_one(batch_id: int, rid: int):
    r = _recipient(batch_id, rid)
    try:
        path = certbatch.file_path(batch_id, r)
    except CertError as exc:
        raise _err(exc) from None
    return FileResponse(path, filename=certbatch.download_name(r))


@router.post("/{batch_id}/zip")
async def download_zip(batch_id: int, body: Ids, background: BackgroundTasks, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    try:
        path, count = await run_in_threadpool(certbatch.build_zip, batch_id, body.ids or None)
    except CertError as exc:
        raise _err(exc) from None
    background.add_task(Path(path).unlink, missing_ok=True)
    log_action(admin.username, "Chứng nhận: tải ZIP", f"{batch.name}: {count} file")
    return FileResponse(path, media_type="application/zip", filename=f"chung-nhan-{batch.slug}.zip",
                        background=background)


# ---------- Email ----------

class MailTemplate(BaseModel):
    subject: str = Field(max_length=300)
    body: str = Field(max_length=20000)
    attach: bool = True
    no_reply: bool = True
    no_reply_to: str = Field("", max_length=200)


class MailTest(MailTemplate):
    to: str = Field(max_length=200)


class MailSend(BaseModel):
    scope: str = Field("unsent", pattern="^(unsent|all)$")
    ids: list[int] = Field(default_factory=list, max_length=certbatch.MAX_ROWS)


@router.put("/{batch_id}/mail")
def save_mail(batch_id: int, body: MailTemplate, request: Request, admin: AdminUser = Depends(get_admin)):
    try:
        certbatch.save_mail(batch_id, body.model_dump())
    except CertError as exc:
        raise _err(exc) from None
    log_action(admin.username, "Chứng nhận: sửa mẫu email", _batch(batch_id).name)
    return _state(batch_id, request)


@router.post("/{batch_id}/mail/preview")
def mail_preview(batch_id: int, body: MailTemplate):
    batch = _batch(batch_id)
    try:
        subject, text = certbatch.render_mail(batch, body.subject, body.body, certbatch.mail_values(batch, None))
    except CertError as exc:
        raise _err(exc) from None
    return {"subject": subject, "text": text}


@router.post("/{batch_id}/mail/test")
async def mail_test(batch_id: int, body: MailTest, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    tpl = body.model_dump(exclude={"to"})
    try:
        await run_in_threadpool(certbatch.send_sample, batch_id, body.to.strip(), tpl)
    except CertError as exc:
        raise _err(exc) from None
    except Exception as exc:   # lỗi SMTP: báo nguyên văn cho người cấu hình
        raise HTTPException(400, f"Gửi thử không được: {exc}") from None
    log_action(admin.username, "Chứng nhận: gửi email thử", f"{batch.name} → {body.to.strip()}")
    return {"ok": True}


@router.post("/{batch_id}/mail/send")
def mail_send(batch_id: int, body: MailSend, request: Request, admin: AdminUser = Depends(get_admin)):
    try:
        certbatch.start_mail(batch_id, admin.username, body.scope, body.ids or None)
    except CertError as exc:
        raise _err(exc) from None
    return _state(batch_id, request)


@router.post("/{batch_id}/recipients/{rid}/mail")
async def mail_one(batch_id: int, rid: int, admin: AdminUser = Depends(get_admin)):
    batch = _batch(batch_id)
    try:
        r = await run_in_threadpool(certbatch.send_one, batch_id, rid)
    except CertError as exc:
        raise _err(exc) from None
    except Exception as exc:
        raise HTTPException(400, f"Gửi không được: {exc}") from None
    log_action(admin.username, "Chứng nhận: gửi email", f"{batch.name}: {r['name']} → {r['mailed_to']}")
    return r


# ---------- Công khai: trang tra cứu /chung-nhan/<slug>, link trong email ----------

class Lookup(BaseModel):
    q: str = Field(max_length=200)


@public.get("/b/{slug}")
def public_info(slug: str):
    try:
        batch = certbatch.public_batch(slug[:64])
    except CertError as exc:
        raise HTTPException(404, str(exc)) from None
    return {"name": batch.name, "description": batch.description or "", "lookup": batch.lookup,
            "lookup_label": certbatch.LOOKUPS[batch.lookup]}


@public.post("/b/{slug}/lookup")
def public_lookup(slug: str, body: Lookup, request: Request):
    from .main import client_ip   # tránh import vòng
    wait = _lookup_limit.retry_after(client_ip(request))
    if wait:
        raise HTTPException(429, f"Bạn tra cứu quá nhanh, hãy thử lại sau {wait} giây.", headers={"Retry-After": str(wait)})
    try:
        found = certbatch.lookup(slug[:64], body.q)
    except CertError as exc:
        raise HTTPException(400 if "Hãy nhập" in str(exc) or "tra cứu bằng" in str(exc) else 404, str(exc)) from None
    if not found:
        raise HTTPException(404, "Không tìm thấy chứng nhận. Hãy kiểm tra lại email hoặc mã tra cứu.")
    return {"items": found}


@public.get("/file/{token}")
def public_file(token: str):
    try:
        batch, r = certbatch.by_token(token)
        path = certbatch.file_path(batch.id, r)
    except CertError as exc:
        raise HTTPException(404, str(exc)) from None
    return FileResponse(path, filename=certbatch.download_name(r), headers={"Cache-Control": "private, max-age=300"})


@public.get("/view/{token}")
def public_view(token: str, size: str = "l"):
    try:
        batch, r = certbatch.by_token(token)
        path = certbatch.thumbnail(batch.id, r, size)
    except CertError as exc:
        raise HTTPException(404, str(exc)) from None
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})
