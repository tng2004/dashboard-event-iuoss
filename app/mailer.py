"""Email cho VĐV: báo số BIB và mời đăng nhập Cổng vận động viên. Gửi qua SMTP hoặc xuất CSV để tự gửi."""
import csv
import logging
import smtplib
import ssl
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
from .runners import RunnerDataError
from .security import seal, unseal

log = logging.getLogger("album.mail")

DEFAULT_TEMPLATE = """Tiêu đề: [{su_kien}] Số BIB của bạn: {bib}

Chào {ho_ten},

Cảm ơn bạn đã đăng ký tham gia {su_kien}. Thông tin của bạn:

  • Số BIB: {bib}
  • Tên in trên BIB: {ten_bib}
  • Cự ly: {cu_ly}
  • Size áo: {size_ao}

Mời bạn đăng nhập Cổng vận động viên để:
  1. Đọc và xác nhận đơn miễn trừ trách nhiệm (bắt buộc trước khi nhận đồ và thi đấu)
  2. Lấy thẻ VĐV có mã QR để nhận racekit và check-in ngày Raceday

Đăng nhập tại: {link}
Dùng số CCCD, hoặc số điện thoại đã đăng ký kèm ngày sinh.

Hẹn gặp bạn ở vạch xuất phát!
Ban tổ chức {su_kien}
"""


def load_template(path: Path | None) -> tuple[str, str]:
    """Mẫu email là văn bản UTF-8; dòng đầu "Tiêu đề: ..." (hoặc "Subject: ...") là tiêu đề."""
    text = path.read_text("utf-8-sig") if path else DEFAULT_TEMPLATE
    first, _, body = text.lstrip().partition("\n")
    for prefix in ("Tiêu đề:", "Subject:"):
        if first.startswith(prefix):
            return first[len(prefix):].strip(), body.strip() + "\n"
    raise RunnerDataError('Dòng đầu của mẫu email phải là "Tiêu đề: ..."')


def portal_link(slug: str) -> str:
    if not settings.public_url:
        raise RunnerDataError("Chưa đặt PUBLIC_URL trong .env (vd. https://run.iuoss.com) để tạo link đăng nhập.")
    return f"{settings.public_url.rstrip('/')}/runner?e={quote(slug)}"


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
    return subject.format_map(values), body.format_map(values)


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


def send(slug: str, template: Path | None = None, resend: bool = False, bibs: list[str] | None = None,
         limit: int = 0, delay: float = 1.0, progress=print) -> dict:
    """Gửi từng email, ghi email_sent_at ngay sau mỗi lần gửi được (dừng giữa chừng thì chạy lại là gửi tiếp)."""
    subject, body = load_template(template)
    link = portal_link(slug)
    event, rows = recipients(slug, resend, bibs, limit)
    stats = {"sent": 0, "failed": []}
    if not rows:
        return stats
    for runner, profile in rows[:1]:   # kiểm tra mẫu trước khi kết nối
        render(subject, body, fields(event, runner, profile, link))
    conf = smtp_config()
    sender = formataddr((conf["from_name"] or event.name, conf["from"]))
    server = _connect(conf)
    try:
        for i, (runner, profile) in enumerate(rows):
            title, text = render(subject, body, fields(event, runner, profile, link))
            msg = EmailMessage()
            msg["Subject"], msg["From"], msg["To"] = title, sender, profile.email
            msg["Message-ID"] = make_msgid(domain=conf["from"].rpartition("@")[2] or None)
            if conf["reply_to"]:
                msg["Reply-To"] = conf["reply_to"]
            msg.set_content(text)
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
