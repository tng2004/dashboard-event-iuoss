"""Minh chứng hoàn thành của VĐV: gửi 1–3 ảnh ở Không gian Runner, admin duyệt rồi mới nhận được e-certificate.

- Công tắc theo sự kiện: `event_options` khoá `proof.required` = "1" (bật trên dashboard > E-certificate). Khi bật, mọi VĐV
  (kể cả chứng nhận gán tay) chỉ tải được chứng nhận sau khi minh chứng được duyệt; chặn ở máy chủ, không chỉ ẩn nút.
- Mỗi VĐV một dòng `event_options` khoá `proof.<runner_id>` = JSON {"s": pending|approved|rejected, "f": [token...],
  "at": lúc gửi, "rv": lúc duyệt/từ chối, "by": người duyệt, "r": lý do từ chối}. Không đổi schema.
- Ảnh lưu ở UPLOAD_DIR/<event_id>/proof/<token>.jpg, đã nén lại và bỏ EXIF (vision.normalize_photo); chỉ chủ nhân
  đã đăng nhập và admin có quyền "certs" xem được. Gửi lại thì ảnh cũ bị xoá.
- Duyệt: tạo chứng nhận theo mẫu (nếu chưa có bản gán tay) rồi gửi email kèm chứng nhận (nền). Từ chối: email báo lý do.
- VĐV đã nhận huy chương ở vạch đích (bảng `runner_medals`) coi như đã hoàn thành: mở chứng nhận ngay, không cần gửi
  minh chứng; phát huy chương thì tự tạo chứng nhận theo mẫu nếu chưa có (`certgen.queue_missing`). Huỷ phát huy
  chương thì chứng nhận lại bị khoá cho tới khi có minh chứng được duyệt.
"""
from __future__ import annotations

import json
import logging
import smtplib
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from . import db as database
from .config import settings
from .db import Event, EventOption, Runner, RunnerMedal, RunnerProfile

log = logging.getLogger("album.proofs")

MAX_FILES = 3
REQUIRED_KEY = "proof.required"
PREFIX = "proof."
STATUSES = ("pending", "approved", "rejected")
REASONS = ("Ảnh mờ, không nhìn rõ", "Không thấy số BIB của bạn", "Không phải ảnh tại giải chạy",
           "Không thấy bạn trong ảnh", "Thiếu ảnh về đích / kết quả chạy")
MAX_REASON = 200


class ProofError(Exception):
    """Lỗi hiển thị thẳng cho người dùng."""


def _key(runner_id: int) -> str:
    return f"{PREFIX}{runner_id}"


def proof_path(event_id: int, token: str) -> Path:
    return settings.upload_dir / str(event_id) / "proof" / f"{token}.jpg"


# ---------- Công tắc ----------

def required(event_id: int) -> bool:
    with database.SessionLocal() as db:
        row = db.get(EventOption, (event_id, REQUIRED_KEY))
    return bool(row and row.value == "1")


def set_required(event_id: int, on: bool) -> None:
    with database.SessionLocal.begin() as db:
        db.merge(EventOption(event_id=event_id, key=REQUIRED_KEY, value="1" if on else "0"))


# ---------- Bản ghi ----------

def _parse(value: str | None) -> dict | None:
    if not value:
        return None
    try:
        data = json.loads(value)
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("s") in STATUSES else None


def get(event_id: int, runner_id: int) -> dict | None:
    with database.SessionLocal() as db:
        row = db.get(EventOption, (event_id, _key(runner_id)))
    return _parse(row.value if row else None)


def for_runner(event_id: int, runner_id: int) -> tuple[bool, dict | None]:
    """(bắt buộc minh chứng?, bản ghi của VĐV) trong một câu truy vấn: dùng cho Không gian Runner."""
    with database.SessionLocal() as db:
        rows = {r.key: r.value for r in db.scalars(select(EventOption).where(
            EventOption.event_id == event_id, EventOption.key.in_((REQUIRED_KEY, _key(runner_id)))))}
    return rows.get(REQUIRED_KEY) == "1", _parse(rows.get(_key(runner_id)))


def all_for_event(event_id: int) -> dict[int, dict]:
    with database.SessionLocal() as db:
        rows = db.scalars(select(EventOption).where(EventOption.event_id == event_id,
                                                    EventOption.key.like(PREFIX + "%"))).all()
    out = {}
    for row in rows:
        suffix = row.key[len(PREFIX):]
        if suffix.isdigit() and (data := _parse(row.value)):
            out[int(suffix)] = data
    return out


def _save(event_id: int, runner_id: int, data: dict) -> None:
    value = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    with database.SessionLocal.begin() as db:
        db.merge(EventOption(event_id=event_id, key=_key(runner_id), value=value))


def has_medal(runner_id: int) -> bool:
    """Đã nhận huy chương ở vạch đích: thay cho minh chứng hoàn thành."""
    with database.SessionLocal() as db:
        return db.get(RunnerMedal, runner_id) is not None


def medal_ids(event_id: int) -> set[int]:
    with database.SessionLocal() as db:
        return set(db.scalars(select(RunnerMedal.runner_id).where(RunnerMedal.event_id == event_id)))


def unlocked_ids(event_id: int) -> set[int]:
    """VĐV được nhận chứng nhận khi giải bắt buộc minh chứng: minh chứng đã duyệt hoặc đã nhận huy chương."""
    approved = {rid for rid, p in all_for_event(event_id).items() if p["s"] == "approved"}
    return approved | medal_ids(event_id)


def can_download(event_id: int, runner_id: int) -> bool:
    is_required, proof = for_runner(event_id, runner_id)
    return not is_required or bool(proof and proof["s"] == "approved") or has_medal(runner_id)


def public(proof: dict | None, medal: bool = False) -> dict:
    """Phần trả cho VĐV / dashboard. medal: đã nhận huy chương nên không cần minh chứng."""
    if not proof:
        return {"status": "none", "count": 0, "submitted_at": None, "reviewed_at": None, "reason": "", "medal": medal}
    return {"status": proof["s"], "count": len(proof.get("f") or []), "submitted_at": proof.get("at"),
            "reviewed_at": proof.get("rv"), "reason": proof.get("r") or "", "by": proof.get("by") or "",
            "medal": medal}


# ---------- VĐV gửi ----------

def submit(event_id: int, runner_id: int, jpegs: list[bytes]) -> dict:
    """Lưu bộ ảnh mới (thay bộ cũ) và chuyển sang chờ duyệt. Đã được duyệt thì không gửi lại."""
    import secrets
    if not 1 <= len(jpegs) <= MAX_FILES:
        raise ProofError(f"Gửi từ 1 đến {MAX_FILES} ảnh.")
    old = get(event_id, runner_id)
    if old and old["s"] == "approved":
        raise ProofError("Minh chứng của bạn đã được duyệt, không cần gửi lại.")
    if has_medal(runner_id):
        raise ProofError("Bạn đã nhận huy chương ở vạch đích nên chứng nhận đã được mở, không cần gửi minh chứng.")
    tokens = []
    for data in jpegs:
        token = secrets.token_urlsafe(12)
        path = proof_path(event_id, token)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        tokens.append(token)
    _save(event_id, runner_id, {"s": "pending", "f": tokens, "at": datetime.now().isoformat(timespec="seconds")})
    for token in (old or {}).get("f") or []:
        proof_path(event_id, token).unlink(missing_ok=True)
    return get(event_id, runner_id)


def file_of(event_id: int, runner_id: int, index: int) -> Path:
    proof = get(event_id, runner_id)
    files = (proof or {}).get("f") or []
    if not 0 <= index < len(files):
        raise ProofError("Không có ảnh này.")
    path = proof_path(event_id, files[index])
    if not path.is_file():
        raise ProofError("Không có ảnh này.")
    return path


def remove(event_id: int, runner_id: int) -> None:
    """Xoá minh chứng của VĐV (khi xoá VĐV)."""
    proof = get(event_id, runner_id)
    for token in (proof or {}).get("f") or []:
        proof_path(event_id, token).unlink(missing_ok=True)
    with database.SessionLocal.begin() as db:
        if row := db.get(EventOption, (event_id, _key(runner_id))):
            db.delete(row)


# ---------- Admin duyệt ----------

def review(event_id: int, runner_id: int, status: str, username: str, reason: str = "") -> dict:
    proof = get(event_id, runner_id)
    if not proof:
        raise ProofError("VĐV này chưa gửi minh chứng.")
    reason = " ".join(reason.split())[:MAX_REASON]
    if status == "rejected" and not reason:
        raise ProofError("Nhập lý do từ chối để VĐV biết cần gửi lại gì.")
    if status == "pending":
        proof = {"s": "pending", "f": proof.get("f") or [], "at": proof.get("at")}
    else:
        proof.update(s=status, rv=datetime.now().isoformat(timespec="seconds"), by=username[:40],
                     r=reason if status == "rejected" else "")
    _save(event_id, runner_id, proof)
    return proof


def make_certificate(event_id: int, runner_id: int) -> str:
    """Sau khi duyệt: tạo chứng nhận theo mẫu nếu VĐV chưa có (bản gán tay / đã có thì giữ). Trả về thông báo."""
    from . import certgen
    with database.SessionLocal() as db:
        runner = db.get(Runner, runner_id)
        has = bool(runner and runner.certificate_file)
    if has:
        return "đã có chứng nhận"
    if not certgen.load_config(event_id):
        return "chưa có mẫu chứng nhận nên chưa tạo được"
    certgen.generate_one(event_id, runner_id)
    return "đã tạo chứng nhận"


def notify_async(event_id: int, runner_id: int, approved: bool, reason: str = "", on_done=None) -> bool:
    """Gửi email báo kết quả trong luồng nền (không giữ request). Trả False nếu chưa cấu hình SMTP / VĐV không có email."""
    from . import certmail, mailer
    conf = mailer.smtp_config()
    with database.SessionLocal() as db:
        profile = db.get(RunnerProfile, runner_id)
    email = (profile.email if profile else "") or ""
    if not (conf["host"] and conf["from"]) or not certmail.EMAIL_RE.fullmatch(email.strip()):
        return False

    def run():
        try:
            if approved:
                to = certmail.send_one(event_id, runner_id)
            else:
                to = send_rejection(event_id, runner_id, reason)
            if on_done:
                on_done(True, to)
        except (certmail.RunnerDataError, smtplib.SMTPException, OSError) as exc:
            log.warning("Không gửi được email minh chứng cho VĐV %s: %s", runner_id, exc)
            if on_done:
                on_done(False, str(exc))
        except Exception:
            log.exception("Lỗi gửi email minh chứng")

    threading.Thread(target=run, name="proof-mail", daemon=True).start()
    return True


REJECT_SUBJECT = "[{su_kien}] Minh chứng hoàn thành của bạn cần gửi lại"
REJECT_BODY = """Chào {ho_ten},

Ban Tổ chức {su_kien} đã xem minh chứng hoàn thành bạn gửi (BIB {bib}) nhưng chưa thể duyệt.

Lý do: {ly_do}

Vui lòng gửi lại minh chứng tại Không gian Runner{link_text}. Sau khi minh chứng được duyệt, bạn sẽ nhận được chứng nhận hoàn thành qua email.

Ban Tổ chức {su_kien}"""


def send_rejection(event_id: int, runner_id: int, reason: str) -> str:
    from . import certmail, mailer
    tpl = certmail.load_template(event_id)
    with database.SessionLocal() as db:
        event, runner = db.get(Event, event_id), db.get(Runner, runner_id)
        to = (db.get(RunnerProfile, runner_id).email or "").strip()
        values = certmail.values_for(event, runner)
    fields = {**values, "ly_do": reason, "link_text": f": {values['link']}" if values["link"] else ""}
    subject, text = REJECT_SUBJECT.format_map(fields), REJECT_BODY.format_map(fields)
    conf = mailer.smtp_config()
    msg = certmail.build_message(conf, event, to, subject, text, None, tpl)
    server = mailer._connect(conf)
    try:
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass
    return to
