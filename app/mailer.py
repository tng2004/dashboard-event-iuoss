"""Email cho VĐV: báo số BIB và mời đăng nhập Không gian Runner. Gửi qua SMTP hoặc xuất CSV để tự gửi."""
import csv
import logging
import smtplib
import ssl
import threading
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import select

from . import db as database
from .config import settings
from .db import AppSetting, Event, Runner, RunnerProfile
from .runners import medal_badge, qr_caption
from .runners import RunnerDataError
from .mailpass import build_html
from .security import seal, unseal

log = logging.getLogger("album.mail")

DEFAULT_TEMPLATE = """Tiêu đề: [{su_kien}] Số BIB của bạn: {bib}

Chào {ho_ten},

Cảm ơn bạn đã đăng ký tham gia {su_kien}. Thông tin của bạn:

  • Số BIB: {bib}
  • Tên in trên BIB: {ten_bib}
  • Cự ly: {cu_ly}
  • Size áo: {size_ao}

Nhận BIB và Race Kit:
  • Thời gian: 08:30 – 16:00, ngày 02 – 03.12.2026 (thứ Tư, thứ Năm)
  • Địa điểm: Sảnh A1, Trường Đại học Quốc tế
  • Không đến nhận được: VĐV vui lòng đăng ký thông tin người nhận thay tại Không gian Runner trước ngày nhận BIB và Race Kit.

Thân mời VĐV truy cập Không gian Runner để:
  1. Đọc và xác nhận đơn miễn trừ trách nhiệm (bắt buộc trước khi nhận đồ và thi đấu)
  2. Lấy thẻ VĐV có mã QR để nhận racekit và check-in ngày Raceday 04/12/2026 (thứ Sáu).

Đăng nhập tại: {link}
Dùng số CCCD, hoặc số điện thoại đã đăng ký kèm ngày sinh.

Hẹn gặp bạn ở vạch xuất phát!
Ban tổ chức {su_kien}
Phòng Công tác Sinh viên · Đoàn Thanh niên · Hội Sinh viên Trường Đại học Quốc tế - Đại học Quốc Gia Thành phố Hồ Chí Minh
"""


# Các trường dùng được trong mẫu: {mã} -> mô tả (hiện trên trang quản trị).
FIELDS = {
    "ho_ten": "Họ tên VĐV", "bib": "Số BIB", "ten_bib": "Tên in trên BIB", "cu_ly": "Cự ly",
    "size_ao": "Size áo", "doi_tuong": "Đối tượng", "email": "Email VĐV", "su_kien": "Tên giải",
    "link": "Link đăng nhập Không gian Runner",
}
TEMPLATE_SUBJECT, TEMPLATE_BODY = "mail.subject", "mail.body"


def parse_template(text: str) -> tuple[str, str]:
    """Văn bản mẫu: dòng đầu "Tiêu đề: ..." (hoặc "Subject: ...") là tiêu đề, còn lại là nội dung."""
    first, _, body = text.lstrip().partition("\n")
    for prefix in ("Tiêu đề:", "Subject:"):
        if first.startswith(prefix):
            return first[len(prefix):].strip(), body.strip() + "\n"
    raise RunnerDataError('Dòng đầu của mẫu email phải là "Tiêu đề: ..."')


def saved_template() -> tuple[str, str] | None:
    """Mẫu đã soạn trên trang quản trị (bảng app_settings), chưa có thì None."""
    with database.SessionLocal() as db:
        subject, body = db.get(AppSetting, TEMPLATE_SUBJECT), db.get(AppSetting, TEMPLATE_BODY)
    return (subject.value, body.value) if subject and body else None


def load_template(path: Path | None) -> tuple[str, str]:
    """Mẫu dùng để gửi: file truyền vào (--template), không có thì mẫu trên trang quản trị, rồi mẫu mặc định."""
    if path:
        return parse_template(path.read_text("utf-8-sig"))
    return saved_template() or parse_template(DEFAULT_TEMPLATE)


def sample_fields(event_name: str = "HCMIU Run 2026", slug: str = "") -> "_Fields":
    """Dữ liệu mẫu để xem trước / gửi thử, không dùng thông tin VĐV thật."""
    try:
        link = portal_link(slug or settings.landing_event or "su-kien")
    except RunnerDataError:
        link = "https://.../runner?e=" + (slug or "su-kien")
    return _Fields(ho_ten="Nguyễn Văn An", bib="3001", ten_bib="AN NGUYEN", cu_ly="6 km", size_ao="M",
                   doi_tuong="Sinh viên", email="vandong.vien@example.com", su_kien=event_name, link=link)


def check_template(subject: str, body: str) -> tuple[str, str]:
    """Chuẩn hoá và thử điền dữ liệu mẫu; lỗi (trường lạ, ngoặc {} lẻ) báo bằng RunnerDataError."""
    subject, body = " ".join(subject.split()), body.replace("\r\n", "\n").strip() + "\n"
    if not subject or not body.strip():
        raise RunnerDataError("Mẫu email cần có tiêu đề và nội dung.")
    render(subject, body, sample_fields())
    return subject, body


def save_template(subject: str, body: str) -> tuple[str, str]:
    subject, body = check_template(subject, body)
    with database.SessionLocal.begin() as db:
        db.merge(AppSetting(key=TEMPLATE_SUBJECT, value=subject))
        db.merge(AppSetting(key=TEMPLATE_BODY, value=body))
    return subject, body


def reset_template() -> None:
    """Bỏ mẫu đã soạn, quay về mẫu mặc định."""
    with database.SessionLocal.begin() as db:
        for key in (TEMPLATE_SUBJECT, TEMPLATE_BODY):
            row = db.get(AppSetting, key)
            if row:
                db.delete(row)


def portal_link(slug: str) -> str:
    if not settings.public_url:
        raise RunnerDataError("Chưa đặt PUBLIC_URL trong .env (vd. https://run.iuoss.com) để tạo link đăng nhập.")
    origin = settings.public_url.rstrip("/")
    if slug == settings.landing_event:   # sự kiện của trang chủ: đăng nhập Không gian Runner ngay trên trang chủ
        return origin
    return f"{origin}/runner?e={quote(slug)}"


class _Fields(dict):
    def __missing__(self, key):
        raise RunnerDataError(f"Mẫu email dùng {{{key}}} nhưng không có trường này. "
                              "Các trường: " + ", ".join("{" + k + "}" for k in self))


def fields(event: Event, runner: Runner, profile: RunnerProfile, link: str) -> _Fields:
    return _Fields(ho_ten=runner.full_name, bib=runner.bib, ten_bib=runner.bib_name or "—",
                   cu_ly=runner.distance or "—", size_ao=runner.shirt_size or "—",
                   doi_tuong=profile.category or "—", email=profile.email, su_kien=event.name, link=link)


def recipients(slug: str, resend: bool = False, bibs: list[str] | None = None, limit: int = 0):
    """(event, [(runner, profile)]) của VĐV có email; mặc định bỏ qua người đã được gửi."""
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == slug))
        if not event:
            raise RunnerDataError(f"Không có sự kiện '{slug}'")
        stmt = (select(Runner, RunnerProfile).join(RunnerProfile, RunnerProfile.runner_id == Runner.id)
                .where(Runner.event_id == event.id, RunnerProfile.email != ""))
        if not resend:
            stmt = stmt.where(RunnerProfile.email_sent_at.is_(None))
        if bibs:
            stmt = stmt.where(Runner.bib.in_(bibs))
        stmt = stmt.order_by(Runner.bib)
        if limit:
            stmt = stmt.limit(limit)
        return event, [tuple(row) for row in db.execute(stmt).all()]


def render(subject: str, body: str, values: _Fields) -> tuple[str, str]:
    try:
        return subject.format_map(values), body.format_map(values)
    except RunnerDataError:   # trường lạ: _Fields đã báo rõ tên trường
        raise
    except (ValueError, IndexError, AttributeError) as exc:
        raise RunnerDataError("Mẫu email có dấu { } không hợp lệ. Trường viết dạng {ho_ten}; "
                              "muốn hiện dấu ngoặc nhọn thì viết {{ hoặc }}.") from exc


def export_csv(slug: str, out: Path) -> int:
    """Danh sách để tự gửi bằng công cụ mail merge (Gmail, YAMM...). Gồm mọi VĐV có email."""
    event, rows = recipients(slug, resend=True)
    link = portal_link(slug)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Email", "Họ tên", "Số BIB", "Tên BIB", "Cự ly", "Size áo", "Đối tượng", "Link đăng nhập",
                         "Đã gửi email lúc"])
        for runner, profile in rows:
            writer.writerow([profile.email, runner.full_name, runner.bib, runner.bib_name, runner.distance,
                             runner.shirt_size, profile.category, link,
                             profile.email_sent_at.strftime("%Y-%m-%d %H:%M") if profile.email_sent_at else ""])
    return len(rows)


# ---------- Cấu hình SMTP: khai báo trên trang quản trị (bảng app_settings), không có thì lấy từ .env ----------
SMTP_FIELDS = ("host", "port", "ssl", "user", "password", "from", "from_name", "reply_to")
PREFIX = "smtp."


def smtp_config() -> dict:
    """Cấu hình đang dùng. Mật khẩu lưu trong DB đã mã hoá bằng SECRET_KEY."""
    env = {"host": settings.smtp_host, "port": settings.smtp_port, "ssl": settings.smtp_ssl,
           "user": settings.smtp_user, "password": settings.smtp_password, "from": settings.smtp_from,
           "from_name": settings.smtp_from_name, "reply_to": settings.smtp_reply_to}
    with database.SessionLocal() as db:
        rows = {r.key[len(PREFIX):]: r.value for r in db.scalars(
            select(AppSetting).where(AppSetting.key.like(PREFIX + "%")))}
    if not rows:
        return {**env, "source": "env"}
    conf = {
        "host": rows.get("host", ""), "port": int(rows.get("port") or 587), "ssl": rows.get("ssl") == "1",
        "user": rows.get("user", ""), "password": unseal(rows.get("password", ""), settings.secret_key),
        "from": rows.get("from", ""), "from_name": rows.get("from_name", ""), "reply_to": rows.get("reply_to", ""),
    }
    return {**conf, "source": "web"}


def save_smtp(values: dict, keep_password: bool) -> dict:
    """Lưu cấu hình từ trang quản trị. keep_password: giữ mật khẩu cũ khi ô mật khẩu để trống."""
    current = smtp_config()
    password = current["password"] if keep_password else values.get("password", "")
    if password and not settings.secret_key:
        raise RunnerDataError("Chưa có SECRET_KEY để mã hoá mật khẩu. Chạy: python manage.py ensure-secret")
    stored = {
        "host": values["host"].strip(), "port": str(int(values["port"])), "ssl": "1" if values["ssl"] else "0",
        "user": values["user"].strip(), "password": seal(password, settings.secret_key) if password else "",
        "from": values["from"].strip(), "from_name": values["from_name"].strip(),
        "reply_to": values["reply_to"].strip(),
    }
    with database.SessionLocal.begin() as db:
        for key, value in stored.items():
            db.merge(AppSetting(key=PREFIX + key, value=value))
    return smtp_config()


def _connect(conf: dict | None = None) -> smtplib.SMTP:
    conf = conf or smtp_config()
    if not (conf["host"] and conf["from"]):
        raise RunnerDataError("Chưa khai báo máy chủ SMTP và địa chỉ gửi (trang quản trị > Email (SMTP)).")
    context = ssl.create_default_context()
    if conf["ssl"]:
        server = smtplib.SMTP_SSL(conf["host"], conf["port"], timeout=30, context=context)
    else:
        server = smtplib.SMTP(conf["host"], conf["port"], timeout=30)
        server.starttls(context=context)
    if conf["user"]:
        server.login(conf["user"], conf["password"])
    return server


def send_test(to: str, conf: dict | None = None) -> None:
    """Gửi một email thử để kiểm tra cấu hình."""
    conf = conf or smtp_config()
    msg = EmailMessage()
    msg["Subject"] = "Email thử từ Dashboard HCMIU Run Data"
    msg["From"] = formataddr((conf["from_name"] or "HCMIU Run", conf["from"]))
    msg["To"] = to
    msg.set_content("Cấu hình SMTP hoạt động. Hệ thống đã sẵn sàng gửi email cho vận động viên.\n")
    server = _connect(conf)
    try:
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


def staff_link(slug: str, runner_id: int, event_id: int) -> str:
    """Nội dung mã QR: đường dẫn trang quầy (giống mã QR trên Không gian Runner)."""
    from .runners import pickup_token
    if settings.admin_host:
        origin = f"https://{settings.admin_host}"
    elif settings.public_url:
        origin = settings.public_url.rstrip("/")
    else:
        raise RunnerDataError("Chưa đặt ADMIN_HOST hoặc PUBLIC_URL để tạo mã QR.")
    from .runners import staff_query
    return origin + staff_query(slug, pickup_token(event_id, runner_id))


def attach_pass(msg: EmailMessage, values: dict, text: str, qr: bytes | None) -> None:
    """Thêm bản HTML thẻ pass; có QR thì nhúng vào thẻ (cid) và đính kèm PNG để tải về."""
    from .vision import normalize_bib
    cid = make_msgid(domain="hcmiu-run")[1:-1] if qr else ""
    msg.add_alternative(build_html(values, text, cid), subtype="html")
    if qr:
        msg.get_payload()[1].add_related(qr, "image", "png", cid=f"<{cid}>", filename="ma-qr.png")
        bib = normalize_bib(str(values.get("bib") or "")) or "VDV"
        msg.add_attachment(qr, maintype="image", subtype="png", filename=f"QR-BIB-{bib}.png")


def send_sample(to: str, subject: str, body: str) -> None:
    """Gửi thử mẫu email (điền dữ liệu mẫu) tới một địa chỉ."""
    values = sample_fields()
    title, text = render(*check_template(subject, body), values)
    conf = smtp_config()
    msg = EmailMessage()
    msg["Subject"] = "[Thử] " + title
    msg["From"] = formataddr((conf["from_name"] or "HCMIU Run", conf["from"]))
    msg["To"] = to
    if conf["reply_to"]:
        msg["Reply-To"] = conf["reply_to"]
    msg.set_content(text)
    from .vision import qr_png
    attach_pass(msg, values, text, qr_png("MA QR MAU - HCMIU Run 2026", caption="BIB 3001 (MAU)", badge="HC"))
    server = _connect(conf)
    try:
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


def send(slug: str, template: Path | None = None, resend: bool = False, bibs: list[str] | None = None,
         limit: int = 0, delay: float = 1.0, progress=print, stop=None, with_qr: bool = True) -> dict:
    """Gửi từng email, ghi email_sent_at ngay sau mỗi lần gửi được (dừng giữa chừng thì chạy lại là gửi tiếp)."""
    subject, body = load_template(template)
    link = portal_link(slug)
    event, rows = recipients(slug, resend, bibs, limit)
    stats = {"sent": 0, "failed": []}
    if not rows:
        return stats
    for runner, profile in rows[:1]:   # kiểm tra mẫu trước khi kết nối
        render(subject, body, fields(event, runner, profile, link))
    from .vision import qr_png
    if with_qr:
        if not settings.secret_key:
            raise RunnerDataError("Chưa có SECRET_KEY để tạo mã QR. Chạy: python manage.py ensure-secret")
        staff_link(slug, rows[0][0].id, event.id)   # báo lỗi cấu hình trước khi kết nối
    conf = smtp_config()
    sender = formataddr((conf["from_name"] or event.name, conf["from"]))
    server = _connect(conf)
    try:
        for i, (runner, profile) in enumerate(rows):
            if stop is not None and stop.is_set():
                break
            values = fields(event, runner, profile, link)
            title, text = render(subject, body, values)
            msg = EmailMessage()
            msg["Subject"], msg["From"], msg["To"] = title, sender, profile.email
            msg["Message-ID"] = make_msgid(domain=conf["from"].rpartition("@")[2] or None)
            if conf["reply_to"]:
                msg["Reply-To"] = conf["reply_to"]
            msg.set_content(text)
            qr = qr_png(staff_link(slug, runner.id, event.id), caption=qr_caption(runner.bib, profile.category),
                        badge=medal_badge(runner.distance, profile.category)) if with_qr else None
            attach_pass(msg, values, text, qr)
            try:
                try:
                    server.send_message(msg)
                except smtplib.SMTPServerDisconnected:
                    server = _connect(conf)
                    server.send_message(msg)
            except smtplib.SMTPAuthenticationError:
                raise
            except smtplib.SMTPException as exc:
                log.warning("Không gửi được cho BIB %s: %s", runner.bib, exc)
                stats["failed"].append(f"{runner.bib} <{profile.email}>: {exc}")
                continue
            with database.SessionLocal.begin() as db:
                db.get(RunnerProfile, runner.id).email_sent_at = datetime.now()
            stats["sent"] += 1
            progress(f"[{i + 1}/{len(rows)}] Đã gửi BIB {runner.bib} → {profile.email}")
            if delay and i + 1 < len(rows):
                time.sleep(delay)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass
    return stats


# ---------- Gửi từ trang quản trị: chạy nền trong tiến trình web, mỗi lúc một đợt ----------
_job_lock = threading.Lock()
JOB: dict = {"running": False}
_stop = threading.Event()


def job_status() -> dict:
    with _job_lock:
        return dict(JOB, failed=list(JOB.get("failed", [])))


def start_job(slug: str, username: str, resend: bool = False, delay: float = 1.0, on_done=None) -> dict:
    """Bắt đầu gửi cho VĐV chưa nhận email (resend: gửi lại cho tất cả). Đang có đợt chạy thì báo lỗi."""
    portal_link(slug)
    conf = smtp_config()
    if not (conf["host"] and conf["from"]):
        raise RunnerDataError("Chưa khai báo máy chủ SMTP và địa chỉ gửi.")
    _, rows = recipients(slug, resend)
    with _job_lock:
        if JOB.get("running"):
            raise RunnerDataError("Đang có một đợt gửi email chưa xong.")
        JOB.clear()
        JOB.update(running=True, slug=slug, by=username, total=len(rows), sent=0, failed=[], error="",
                   started_at=datetime.now().isoformat(timespec="seconds"), finished_at=None, stopped=False)
    _stop.clear()

    def progress(_line: str) -> None:
        with _job_lock:
            JOB["sent"] += 1

    def run() -> None:
        stats = {"sent": 0, "failed": []}
        try:
            stats = send(slug, resend=resend, delay=delay, progress=progress, stop=_stop)
        except smtplib.SMTPAuthenticationError:
            JOB["error"] = "Máy chủ SMTP từ chối đăng nhập: kiểm tra tài khoản và mật khẩu (Gmail cần App Password)."
        except (RunnerDataError, smtplib.SMTPException, OSError) as exc:
            JOB["error"] = f"Dừng giữa chừng: {exc}"
        except Exception as exc:   # không để luồng nền chết im lặng
            log.exception("Lỗi khi gửi email")
            JOB["error"] = f"Lỗi: {exc}"
        finally:
            with _job_lock:
                JOB.update(running=False, failed=stats["failed"][:200], stopped=_stop.is_set(),
                           finished_at=datetime.now().isoformat(timespec="seconds"))
            if on_done:
                on_done(job_status())

    threading.Thread(target=run, name="send-emails", daemon=True).start()
    return job_status()


def stop_job() -> None:
    _stop.set()


def email_counts(slug: str) -> dict:
    """Số VĐV có email, đã gửi, chưa gửi."""
    _, everyone = recipients(slug, resend=True)
    sent = sum(1 for _, p in everyone if p.email_sent_at)
    return {"with_email": len(everyone), "sent": sent, "unsent": len(everyone) - sent}
