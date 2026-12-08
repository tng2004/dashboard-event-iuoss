"""Gửi e-certificate cho VĐV qua email (SMTP dùng chung cấu hình với email báo BIB, mailer.smtp_config).

- Mẫu email riêng cho chứng nhận, theo từng sự kiện: `app_settings` khoá `certmail.<event_id>` (JSON: tiêu đề, nội dung,
  đính kèm file hay không). Chưa soạn thì dùng DEFAULT_SUBJECT / DEFAULT_BODY.
- Trạng thái đã gửi của từng VĐV: `event_options` khoá `certmail.<runner_id>` = JSON {"at", "file", "to"}; "file" là
  tên file chứng nhận lúc gửi, để biết VĐV đã nhận bản cũ (chứng nhận được tạo lại sau khi gửi). Không đổi schema.
- Gửi hàng loạt chạy nền bằng một luồng trong tiến trình web, mỗi lúc một đợt, trạng thái trong RAM (như mailer).
"""
from __future__ import annotations

import html
import json
import logging
import re
import smtplib
import threading
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from urllib.parse import quote

from sqlalchemy import select

from . import certgen
from . import db as database
from .config import settings
from .db import AppSetting, Event, EventOption, Runner, RunnerProfile
from .mailer import _connect, smtp_config
from .runners import RunnerDataError, cert_path

log = logging.getLogger("album.certmail")

FIELDS = {
    "ho_ten": "Họ tên VĐV", "bib": "Số BIB", "cu_ly": "Cự ly", "su_kien": "Tên giải",
    "link": "Link Không gian Runner (tải lại chứng nhận)", "link_chung_nhan": "Link tải thẳng file chứng nhận",
}
DEFAULT_SUBJECT = "[{su_kien}] Chứng nhận hoàn thành của {ho_ten}"
DEFAULT_BODY = """Chào {ho_ten},

Cảm ơn bạn đã đồng hành cùng {su_kien}! Chúc mừng bạn đã hoàn thành cự ly {cu_ly} (BIB {bib}).

Chứng nhận hoàn thành (e-certificate) của bạn được gửi kèm trong email này. Bạn cũng có thể tải lại bất cứ lúc nào tại Không gian Runner: {link}

Hẹn gặp lại bạn ở những mùa giải tiếp theo!

Ban Tổ chức {su_kien}"""
SENT_PREFIX = "certmail."
MIME = {".pdf": ("application", "pdf"), ".png": ("image", "png"), ".jpg": ("image", "jpeg"), ".jpeg": ("image", "jpeg")}
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
NO_REPLY_NOTE = "Đây là email tự động, vui lòng không trả lời email này."


# ---------- Mẫu email ----------

def _tpl_key(event_id: int) -> str:
    return f"certmail.{event_id}"


def load_template(event_id: int) -> dict:
    with database.SessionLocal() as db:
        row = db.get(AppSetting, _tpl_key(event_id))
    saved = {}
    if row and row.value:
        try:
            saved = json.loads(row.value)
        except ValueError:
            saved = {}
    return {"subject": saved.get("subject") or DEFAULT_SUBJECT, "body": saved.get("body") or DEFAULT_BODY,
            "attach": saved.get("attach", True), "no_reply": saved.get("no_reply", True),
            "no_reply_to": saved.get("no_reply_to", ""), "custom": bool(saved)}


def save_template(event_id: int, subject: str, body: str, attach: bool,
                  no_reply: bool = True, no_reply_to: str = "") -> dict:
    check_template(subject, body)
    no_reply_to = no_reply_to.strip()
    if no_reply_to and not EMAIL_RE.fullmatch(no_reply_to):
        raise RunnerDataError("Địa chỉ không nhận phản hồi không phải email hợp lệ (vd. no-reply@hcmiu.edu.vn).")
    with database.SessionLocal.begin() as db:
        db.merge(AppSetting(key=_tpl_key(event_id), value=json.dumps(
            {"subject": subject.strip(), "body": body.strip(), "attach": attach, "no_reply": no_reply,
             "no_reply_to": no_reply_to}, ensure_ascii=False)))
    return load_template(event_id)


def no_reply_address(conf: dict, tpl: dict) -> str:
    """Địa chỉ đặt vào Reply-To khi không nhận phản hồi: admin tự đặt, mặc định no-reply@<tên miền gửi>."""
    domain = conf.get("from", "").rpartition("@")[2]
    return tpl.get("no_reply_to") or (f"no-reply@{domain}" if domain else "")


def reset_template(event_id: int) -> dict:
    with database.SessionLocal.begin() as db:
        if row := db.get(AppSetting, _tpl_key(event_id)):
            db.delete(row)
    return load_template(event_id)


class _Fields(dict):
    def __missing__(self, key):
        raise RunnerDataError(f"Mẫu email dùng {{{key}}} nhưng không có trường này. "
                              "Các trường: " + ", ".join("{" + k + "}" for k in FIELDS))


def check_template(subject: str, body: str) -> None:
    if not subject.strip() or not body.strip():
        raise RunnerDataError("Tiêu đề và nội dung email không được để trống.")
    render(subject, body, sample_values())


def render(subject: str, body: str, values: dict) -> tuple[str, str]:
    fields = _Fields(values)
    try:
        return " ".join(subject.format_map(fields).split()), body.format_map(fields)
    except RunnerDataError:
        raise
    except (ValueError, IndexError, AttributeError) as exc:
        raise RunnerDataError("Mẫu email có dấu { } không hợp lệ. Trường viết dạng {ho_ten}; "
                              "muốn hiện dấu ngoặc nhọn thì viết {{ hoặc }}.") from exc


def _origin() -> str:
    return settings.public_url.rstrip("/") if settings.public_url else ""


def portal_link(slug: str) -> str:
    origin = _origin()
    if not origin:
        return ""
    return origin if slug == settings.landing_event else f"{origin}/runner?e={quote(slug)}"


def values_for(event: Event, runner: Runner) -> dict:
    origin = _origin()
    direct = (f"{origin}/api/events/{quote(event.slug)}/certificates/{runner.certificate_token}"
              if origin and runner.certificate_token else "")
    return {"ho_ten": runner.full_name, "bib": runner.bib, "cu_ly": runner.distance or "—", "su_kien": event.name,
            "link": portal_link(event.slug), "link_chung_nhan": direct}


def sample_values(event_name: str = "HCMIU Run 2026", slug: str = "") -> dict:
    origin = _origin() or "https://run.example.com"
    return {"ho_ten": "Nguyễn Thị Thanh Hương", "bib": "6001", "cu_ly": "6km", "su_kien": event_name,
            "link": portal_link(slug) if slug and _origin() else f"{origin}/runner",
            "link_chung_nhan": f"{origin}/api/events/mau/certificates/MAU"}


def to_html(text: str) -> str:
    """Nội dung thuần → HTML gọn: giữ đoạn, xuống dòng, biến đường dẫn thành link."""
    paras = []
    for para in re.split(r"\n\s*\n", text.strip()):
        safe = html.escape(para)
        safe = re.sub(r"(https?://[^\s<]+)", r'<a href="\1" style="color:#3b39d6">\1</a>', safe)
        paras.append(f'<p style="margin:0 0 14px">{safe.replace(chr(10), "<br>")}</p>')
    return ('<div style="font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.6;color:#1f2a44;'
            'max-width:600px">' + "".join(paras) + "</div>")


def build_message(conf: dict, event: Event, to: str, subject: str, text: str,
                  attachment: tuple[bytes, str] | None, tpl: dict | None = None) -> EmailMessage:
    """tpl["no_reply"]: người nhận bấm Trả lời sẽ gửi tới địa chỉ no-reply (không ai đọc), kèm header email tự động
    (chặn thư trả lời tự động / vắng mặt) và dòng nhắc cuối thư. Tắt thì dùng Reply-To của cấu hình SMTP."""
    tpl = tpl or {}
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((conf["from_name"] or event.name, conf["from"]))
    msg["To"] = to
    msg["Message-ID"] = make_msgid(domain=conf["from"].rpartition("@")[2] or None)
    if tpl.get("no_reply", True):
        if address := no_reply_address(conf, tpl):
            msg["Reply-To"] = formataddr(("Không trả lời", address))
        msg["Auto-Submitted"] = "auto-generated"
        msg["X-Auto-Response-Suppress"] = "All"
        text = text.rstrip() + "\n\n---\n" + NO_REPLY_NOTE
    elif conf["reply_to"]:
        msg["Reply-To"] = conf["reply_to"]
    msg.set_content(text)
    msg.add_alternative(to_html(text), subtype="html")
    if attachment:
        data, name = attachment
        maintype, subtype = MIME.get("." + name.rsplit(".", 1)[-1].lower(), ("application", "octet-stream"))
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg


# ---------- Trạng thái đã gửi ----------

def sent_map(event_id: int) -> dict[int, dict]:
    with database.SessionLocal() as db:
        rows = db.scalars(select(EventOption).where(EventOption.event_id == event_id,
                                                    EventOption.key.like(SENT_PREFIX + "%"))).all()
    out = {}
    for row in rows:
        try:
            out[int(row.key[len(SENT_PREFIX):])] = json.loads(row.value)
        except ValueError:
            continue
    return out


def _mark_sent(event_id: int, runner_id: int, file: str, to: str) -> None:
    value = json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "file": file, "to": to})
    with database.SessionLocal.begin() as db:
        db.merge(EventOption(event_id=event_id, key=f"{SENT_PREFIX}{runner_id}", value=value[:500]))


def sent_state(runner: Runner, info: dict | None) -> str:
    """none: chưa gửi; sent: đã gửi đúng bản hiện tại; old: đã gửi nhưng chứng nhận đã được tạo lại."""
    if not info:
        return "none"
    return "sent" if info.get("file") == runner.certificate_file else "old"


# ---------- Gửi ----------

def _locked(event_id: int) -> set[int]:
    """VĐV chưa được nhận chứng nhận: giải bắt buộc minh chứng mà minh chứng chưa được duyệt (VĐV đã nhận huy chương
    ở vạch đích thì không bị khoá), hoặc giải bắt buộc khảo sát mà VĐV chưa gửi khảo sát (app/surveys.py)."""
    from . import proofs, surveys
    locked = surveys.locked_ids(event_id)
    if not proofs.required(event_id):
        return locked
    with database.SessionLocal() as db:
        ids = db.scalars(select(Runner.id).where(Runner.event_id == event_id)).all()
    return (set(ids) - proofs.unlocked_ids(event_id)) | locked


def _prepare(event: Event, runner: Runner, profile: RunnerProfile | None, tpl: dict) -> tuple[str, str, str, tuple | None]:
    from . import proofs, surveys
    if not proofs.can_download(event.id, runner.id):
        raise RunnerDataError("Minh chứng của VĐV chưa được duyệt")
    if not surveys.can_download(event.id, runner.id):
        raise RunnerDataError("VĐV chưa làm khảo sát")
    email = (profile.email if profile else "") or ""
    if not EMAIL_RE.fullmatch(email.strip()):
        raise RunnerDataError("VĐV chưa có email hợp lệ")
    if not runner.certificate_file:
        raise RunnerDataError("VĐV chưa có chứng nhận")
    path = cert_path(event.id, runner.certificate_file)
    if not path.is_file():
        raise RunnerDataError("Không thấy file chứng nhận trên máy chủ: hãy tạo lại")
    subject, text = render(tpl["subject"], tpl["body"], values_for(event, runner))
    attachment = (path.read_bytes(), f"Chung-nhan-{runner.bib}{path.suffix.lower()}") if tpl["attach"] else None
    return email.strip(), subject, text, attachment


def send_one(event_id: int, runner_id: int) -> str:
    """Gửi chứng nhận cho một VĐV. Trả về địa chỉ đã gửi."""
    tpl = load_template(event_id)
    with database.SessionLocal() as db:
        event, runner = db.get(Event, event_id), db.get(Runner, runner_id)
        if not runner or runner.event_id != event_id:
            raise RunnerDataError("Không tìm thấy VĐV.")
        to, subject, text, attachment = _prepare(event, runner, db.get(RunnerProfile, runner_id), tpl)
        file = runner.certificate_file
        conf = smtp_config()
        msg = build_message(conf, event, to, subject, text, attachment, tpl)
    server = _connect(conf)
    try:
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass
    _mark_sent(event_id, runner_id, file, to)
    return to


def send_sample(event_id: int, to: str, subject: str, body: str, attach: bool,
                no_reply: bool = True, no_reply_to: str = "") -> None:
    """Gửi thử mẫu đang soạn (dữ liệu mẫu; đính kèm một chứng nhận dựng từ mẫu hiện tại nếu có)."""
    with database.SessionLocal() as db:
        event = db.get(Event, event_id)
    title, text = render(subject, body, sample_values(event.name, event.slug))
    attachment = None
    conf_cert = certgen.load_config(event_id)
    if attach and conf_cert:
        data = certgen.template_bytes(event_id, conf_cert)
        attachment = (certgen.render(conf_cert, data, {"ho_ten": "Nguyễn Thị Thanh Hương"}),
                      "Chung-nhan-MAU" + certgen.extension(conf_cert))
    conf = smtp_config()
    msg = build_message(conf, event, to, "[Thử] " + title, text, attachment,
                        {"no_reply": no_reply, "no_reply_to": no_reply_to.strip()})
    server = _connect(conf)
    try:
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


def pick(event_id: int, scope: str, bibs: list[str] | None = None) -> list[int]:
    """VĐV có chứng nhận và email. scope: unsent = chưa gửi hoặc đã gửi bản cũ; all = gửi lại tất cả."""
    sent = sent_map(event_id)
    query = (select(Runner, RunnerProfile.email).join(RunnerProfile, RunnerProfile.runner_id == Runner.id)
             .where(Runner.event_id == event_id, Runner.certificate_file.is_not(None), RunnerProfile.email != ""))
    if bibs:
        query = query.where(Runner.bib.in_(bibs))
    with database.SessionLocal() as db:
        rows = db.execute(query.order_by(Runner.bib)).all()
    locked = _locked(event_id)
    return [r.id for r, email in rows if EMAIL_RE.fullmatch((email or "").strip()) and r.id not in locked
            and (scope == "all" or bibs or sent_state(r, sent.get(r.id)) != "sent")]


def counts(event_id: int) -> dict:
    sent = sent_map(event_id)
    with database.SessionLocal() as db:
        rows = db.execute(select(Runner, RunnerProfile.email).outerjoin(RunnerProfile, RunnerProfile.runner_id == Runner.id)
                          .where(Runner.event_id == event_id)).all()
    out = {"with_cert": 0, "with_email": 0, "sent": 0, "old": 0, "unsent": 0, "no_email": 0, "locked": 0}
    locked = _locked(event_id)
    for runner, email in rows:
        if not runner.certificate_file:
            continue
        if runner.id in locked:   # chờ duyệt minh chứng / chưa làm khảo sát: chưa tính là cần gửi
            out["locked"] += 1
            continue
        out["with_cert"] += 1
        if not EMAIL_RE.fullmatch((email or "").strip()):
            out["no_email"] += 1
            continue
        out["with_email"] += 1
        out[{"sent": "sent", "old": "old", "none": "unsent"}[sent_state(runner, sent.get(runner.id))]] += 1
    return out


_job_lock = threading.Lock()
_job: dict = {}
_stop = threading.Event()


def job_status() -> dict:
    with _job_lock:
        return dict(_job, errors=list(_job.get("errors", [])))


def start_job(event_id: int, slug: str, username: str, runner_ids: list[int], delay: float = 1.0, on_done=None) -> dict:
    conf = smtp_config()
    if not (conf["host"] and conf["from"]):
        raise RunnerDataError("Chưa cấu hình SMTP (máy chủ và địa chỉ gửi): mở mục Cấu hình SMTP.")
    tpl = load_template(event_id)
    check_template(tpl["subject"], tpl["body"])
    with _job_lock:
        if _job.get("running"):
            raise RunnerDataError("Đang có một đợt gửi chứng nhận chưa xong.")
        _stop.clear()
        _job.clear()
        _job.update({"running": True, "event": slug, "by": username, "total": len(runner_ids), "sent": 0,
                     "failed": 0, "errors": [], "error": "", "stopped": False,
                     "started_at": datetime.now().isoformat(timespec="seconds"), "finished_at": None})

    def run():
        server = None
        try:
            with database.SessionLocal() as db:
                event = db.get(Event, event_id)
                db.expunge(event)
            for i, runner_id in enumerate(runner_ids):
                if _stop.is_set():
                    with _job_lock:
                        _job["stopped"] = True
                    break
                bib = "?"
                try:
                    with database.SessionLocal() as db:
                        runner = db.get(Runner, runner_id)
                        if runner is None:
                            raise RunnerDataError("VĐV không còn trong danh sách")
                        bib = runner.bib
                        to, subject, text, attachment = _prepare(event, runner, db.get(RunnerProfile, runner_id), tpl)
                        file = runner.certificate_file
                    msg = build_message(conf, event, to, subject, text, attachment, tpl)
                    if server is None:
                        server = _connect(conf)
                    try:
                        server.send_message(msg)
                    except smtplib.SMTPServerDisconnected:
                        server = _connect(conf)
                        server.send_message(msg)
                    _mark_sent(event_id, runner_id, file, to)
                    with _job_lock:
                        _job["sent"] += 1
                except smtplib.SMTPAuthenticationError:
                    raise
                except (RunnerDataError, smtplib.SMTPException, OSError) as exc:
                    with _job_lock:
                        _job["failed"] += 1
                        if len(_job["errors"]) < 50:
                            _job["errors"].append(f"BIB {bib}: {exc}")
                if delay and i + 1 < len(runner_ids):
                    time.sleep(delay)
        except smtplib.SMTPAuthenticationError:
            with _job_lock:
                _job["error"] = "Máy chủ SMTP từ chối đăng nhập: kiểm tra tài khoản và mật khẩu (Gmail cần App Password)."
        except Exception as exc:   # không để luồng nền chết im lặng
            log.exception("Lỗi khi gửi chứng nhận")
            with _job_lock:
                _job["error"] = f"Dừng giữa chừng: {exc}"
        finally:
            if server is not None:
                try:
                    server.quit()
                except (smtplib.SMTPException, OSError):
                    pass
            with _job_lock:
                _job["running"] = False
                _job["finished_at"] = datetime.now().isoformat(timespec="seconds")
            if on_done:
                try:
                    on_done(job_status())
                except Exception:
                    pass

    threading.Thread(target=run, name="send-certificates", daemon=True).start()
    return job_status()


def stop_job() -> None:
    _stop.set()
