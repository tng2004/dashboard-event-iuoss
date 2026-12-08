"""Công cụ quản trị. Xem hướng dẫn: python manage.py --help"""
import argparse
import getpass
import logging
import re
import secrets
import shutil
import sys
import time
from pathlib import Path

from app.config import ROOT, settings


def watch_data(args):
    """Xuất nhật ký + tình trạng VĐV + tổng hợp ra thư mục, cập nhật mỗi --every giây (--once: một lần)."""
    from app import datawatch
    from app import db

    db.init_db()
    out = Path(args.out)
    if args.once:
        r = datawatch.export_once(args.slug, out)
        print(f"Đã xuất vào {out}: nhật ký {r['logs']} dòng, VĐV {r['runners']} dòng")
        return
    print(f"Chạy ngầm: cập nhật {out} mỗi {args.every:g} giây (Ctrl+C để dừng)", flush=True)
    datawatch.watch(args.slug, out, args.every)


def setup_mysql(args):
    """Tạo database + user riêng cho app bằng tài khoản root, rồi ghi vào .env."""
    import pymysql

    for value in (settings.db_name, settings.db_user):
        if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", value):
            sys.exit("DB_NAME và DB_USER chỉ được chứa chữ, số và dấu _")
    root_password = getpass.getpass(f"Mật khẩu MySQL của '{args.admin_user}': ")
    password = settings.db_password or secrets.token_urlsafe(24)
    conn = pymysql.connect(host=settings.db_host, port=settings.db_port,
                           user=args.admin_user, password=root_password, charset="utf8mb4")
    with conn, conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{settings.db_name}` CHARACTER SET utf8mb4")
        for host in ("localhost", "127.0.0.1"):
            cur.execute("SELECT COUNT(*) FROM mysql.user WHERE user=%s AND host=%s", (settings.db_user, host))
            if cur.fetchone()[0] and not settings.db_password:
                sys.exit(f"User '{settings.db_user}' đã tồn tại. Điền DB_PASSWORD vào .env hoặc đổi DB_USER.")
            cur.execute("CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (settings.db_user, host, password))
            cur.execute(f"GRANT ALL PRIVILEGES ON `{settings.db_name}`.* TO %s@%s", (settings.db_user, host))
    env = ROOT / ".env"
    lines = env.read_text("utf-8").splitlines() if env.exists() else []
    lines = [line for line in lines if not line.startswith("DB_PASSWORD=")]
    env.write_text("\n".join([*lines, f"DB_PASSWORD={password}"]) + "\n", "utf-8")
    settings.db_password = password

    from app import db
    db.init_db()
    print(f"Xong. Database '{settings.db_name}' đã sẵn sàng, mật khẩu app lưu trong .env")


def add_event(args):
    from app.db import DEFAULT_BIB_PATTERN, Event, SessionLocal, init_db
    from app.security import hash_code

    if not re.fullmatch(r"[a-z0-9-]{1,64}", args.slug):
        sys.exit("slug chỉ gồm chữ thường, số và dấu gạch ngang")
    source = Path(args.source).resolve()
    if not source.is_dir():
        sys.exit(f"Không thấy thư mục: {source}")
    if source.is_relative_to(settings.media_dir.resolve()):
        sys.exit("Thư mục ảnh gốc không được nằm trong thư mục media")
    pattern = args.bib_pattern or DEFAULT_BIB_PATTERN
    re.compile(pattern)
    init_db()
    with SessionLocal.begin() as db:
        db.add(Event(slug=args.slug, name=args.name, kind=args.kind, source_dir=str(source),
                     bib_enabled=args.bib, bib_pattern=pattern, allow_original=args.allow_original,
                     access_code_hash=hash_code(args.code) if args.code else None))
    print(f"Đã tạo sự kiện '{args.slug}'. Tiếp theo: python manage.py index {args.slug}")


def download_models(_args):
    from app import face_models

    face_models.download()
    print(f"Mô hình đã sẵn sàng trong {settings.model_dir}")


def import_runners(args):
    from app import db
    from app.runners import RunnerDataError, import_runners as run

    db.init_db()
    try:
        stats = run(args.slug, Path(args.file).read_bytes())
    except RunnerDataError as exc:
        sys.exit(str(exc))
    print(f"Thêm {stats['new']} VĐV, cập nhật {stats['updated']}.")
    if stats["not_in_file"]:
        print(f"{stats['not_in_file']} VĐV đã có trong hệ thống nhưng không có trong file (giữ nguyên).")
    if stats["warnings"]:
        print(f"{len(stats['warnings'])} cảnh báo (vẫn đã nhập):")
        for line in stats["warnings"]:
            print("  " + line)


def assign_certs(args):
    from app.runners import RunnerDataError, assign_certificates

    try:
        stats = assign_certificates(args.slug, Path(args.dir))
    except RunnerDataError as exc:
        sys.exit(str(exc))
    print(f"Đã gán {stats['assigned']} chứng nhận. Còn {stats['no_certificate']} VĐV chưa có chứng nhận.")
    if stats["no_runner"]:
        print("Không có VĐV với số BIB của các file:", ", ".join(stats["no_runner"]))


def export_photos(args):
    from app.runners import RunnerDataError, export_photos as run

    try:
        count = run(args.slug, Path(args.out))
    except RunnerDataError as exc:
        sys.exit(str(exc))
    print(f"Đã chép {count} ảnh VĐV vào {args.out} (kèm danh-sach.csv)")


def send_emails(args):
    from app import db, mailer
    from app.runners import RunnerDataError
    from app.vision import normalize_bib

    db.init_db()
    template = Path(args.template) if args.template else None
    bibs = [normalize_bib(b) for b in args.bib] if args.bib else None
    try:
        if args.dry_run:
            subject, body = mailer.load_template(template)
            event, rows = mailer.recipients(args.slug, args.resend, bibs, args.limit)
            print(f"Sẽ gửi {len(rows)} email (chưa gửi gì).")
            if rows:
                runner, profile = rows[0]
                title, text = mailer.render(subject, body, mailer.fields(event, runner, profile,
                                                                          mailer.portal_link(args.slug)))
                print(f"\n--- Mẫu cho BIB {runner.bib} <{profile.email}> ---\nTiêu đề: {title}\n\n{text}")
            return
        stats = mailer.send(args.slug, template, args.resend, bibs, args.limit, args.delay)
    except RunnerDataError as exc:
        sys.exit(str(exc))
    print(f"Đã gửi {stats['sent']} email.")
    if stats["failed"]:
        print(f"{len(stats['failed'])} email lỗi (chạy lại lệnh để gửi lại những email này):")
        for line in stats["failed"]:
            print("  " + line)


def export_mail(args):
    from app import db, mailer
    from app.runners import RunnerDataError

    db.init_db()
    try:
        count = mailer.export_csv(args.slug, Path(args.out))
    except RunnerDataError as exc:
        sys.exit(str(exc))
    print(f"Đã xuất {count} VĐV có email vào {args.out}")


def ensure_secret(_args):
    """Tạo SECRET_KEY ngẫu nhiên trong .env nếu chưa có (không in ra màn hình)."""
    if settings.secret_key:
        print("SECRET_KEY đã có.")
        return
    env = ROOT / ".env"
    lines = env.read_text("utf-8").splitlines() if env.exists() else []
    env.write_text("\n".join([*lines, f"SECRET_KEY={secrets.token_urlsafe(48)}"]) + "\n", "utf-8")
    print("Đã tạo SECRET_KEY trong .env. Khởi động lại server để áp dụng.")


def set_terms(args):
    from app import db
    from app.runners import RunnerDataError, set_terms as run

    db.init_db()
    try:
        run(args.slug, Path(args.file).read_text("utf-8-sig"))
    except RunnerDataError as exc:
        sys.exit(str(exc))
    print("Đã cập nhật điều khoản. VĐV đã xác nhận bản cũ sẽ phải xác nhận lại.")


def fix_bibs(args):
    from sqlalchemy import select

    from app import db
    from app.runners import fix_photo_bibs

    db.init_db()
    with db.SessionLocal() as s:
        event_id = s.scalar(select(db.Event.id).where(db.Event.slug == args.slug))
    if not event_id:
        sys.exit(f"Không có sự kiện '{args.slug}'.")
    r = fix_photo_bibs(event_id)
    print(f"Đã kiểm tra {r['checked']} số BIB trong ảnh: sửa {r['changed']}, gộp trùng {r['merged']}, "
          f"bỏ {r['dropped']} số không khớp VĐV đã đăng ký.")


def reread_bibs(args):
    from app import db
    from app.indexer import lower_priority, reread_bibs as run

    db.init_db()
    lower_priority()
    stats = run(args.slug, jobs=args.jobs,
                progress=lambda i, n: print(f"{i}/{n}", flush=True) if i % 20 == 0 or i == n else None)
    print(f"Đã đọc lại số BIB của {stats['photos']} ảnh: {stats['bibs']} số BIB khớp VĐV đã đăng ký"
          + (f", {stats['missing']} ảnh không còn file gốc" if stats["missing"] else "") + ".")


def pickup(args):
    from app import db
    from app.runners import RunnerDataError, set_pickup

    db.init_db()
    try:
        set_pickup(args.slug, args.state == "on")
    except RunnerDataError as exc:
        sys.exit(str(exc))
    if args.state == "on":
        print(f"Đã mở nhận racekit. Nhân viên đăng nhập /staff?e={args.slug} bằng tài khoản có quyền phát áo.")
    else:
        print("Đã đóng nhận racekit.")


def add_admin(args):
    """Tạo tài khoản trang quản trị, hoặc đặt lại mật khẩu nếu tài khoản đã có (mở khoá luôn)."""
    from sqlalchemy import select
    from app import db
    from app.db import AdminLog, AdminUser
    from app.security import hash_code

    username = args.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,64}", username):
        sys.exit("Tên đăng nhập 3-64 ký tự: chữ thường không dấu, số, dấu chấm, gạch ngang, gạch dưới")
    token = None
    if args.link:
        from app.admin import new_setup_link
        token, stored = new_setup_link(args.minutes)
    else:
        password = getpass.getpass(f"Mật khẩu cho '{username}' (ít nhất 8 ký tự): ")
        if len(password) < 8:
            sys.exit("Mật khẩu cần ít nhất 8 ký tự")
        if getpass.getpass("Nhập lại mật khẩu: ") != password:
            sys.exit("Hai lần nhập không khớp")
        stored = hash_code(password)
    db.init_db()
    with db.SessionLocal.begin() as s:
        user = s.scalar(select(AdminUser).where(AdminUser.username == username))
        if user:
            user.password_hash, user.is_active = stored, True
            if args.name:
                user.full_name = args.name
            action = "Đặt lại mật khẩu (dòng lệnh)"
        else:
            s.add(AdminUser(username=username, full_name=args.name or "", password_hash=stored))
            action = "Tạo tài khoản admin (dòng lệnh)"
        s.add(AdminLog(username="manage.py", action=action + (" - gửi link đặt mật khẩu" if token else ""),
                       detail=username))
    if token:
        base = f"https://{settings.admin_host}" if settings.admin_host else "http://127.0.0.1:8100"
        print(f"Link đặt mật khẩu cho '{username}' (dùng 1 lần, hết hạn sau {args.minutes} phút):")
        print(f"{base}/admin#setup={token}")
        return
    print(f"Xong. Đăng nhập tại /admin bằng '{username}'."
          + (" Phiên đang mở của tài khoản này vẫn dùng được đến khi hết hạn hoặc server khởi động lại." if user else ""))


def list_admins(_args):
    from sqlalchemy import select
    from app.db import AdminUser, SessionLocal

    with SessionLocal() as s:
        for a in s.scalars(select(AdminUser).order_by(AdminUser.username)):
            last = a.last_login_at.strftime("%Y-%m-%d %H:%M") if a.last_login_at else "chưa đăng nhập"
            print(f"{a.username:24} {'hoạt động' if a.is_active else 'đã khoá  '}  {last}  {a.full_name}")


def show_visits(args):
    from sqlalchemy import select
    from app.db import Event, SessionLocal
    from app.visits import read_file

    report = read_file(settings.visits_file).report(args.days)
    with SessionLocal() as db:
        slugs = dict(db.execute(select(Event.id, Event.slug)).all())
    print(f"Đếm từ {report['since']} (file {settings.visits_file}, cập nhật mỗi {settings.visits_save_every:g} giây)")
    print(f"{'Ngày':12}{'Người truy cập':>16}{'Lượt xem':>10}{'VĐV vào Runner':>16}{'Đăng nhập':>11}")
    for d in report["days"]:
        print(f"{d['date']:12}{d['visitors']:>16}{d['views']:>10}{d['runners']:>16}{d['logins']:>11}")
    for event_id, count in report["runners_ever"].items():
        print(f"VĐV đã từng vào Không gian Runner ({slugs.get(event_id, event_id)}): {count}")


def list_events(_args):
    from sqlalchemy import func, select
    from app.db import Bib, Event, Face, Photo, SessionLocal

    with SessionLocal() as db:
        for e in db.scalars(select(Event).order_by(Event.id)):
            count = lambda model, *extra: db.scalar(
                select(func.count()).select_from(model).where(model.event_id == e.id, *extra))
            print(f"{e.slug:24} {'mở ' if e.is_active else 'đóng'} ảnh={count(Photo)} "
                  f"lỗi={count(Photo, Photo.status == 'error')} mặt={count(Face)} bib={count(Bib)}  "
                  f"{e.name}  <- {e.source_dir}")


def _event(db, slug):
    from sqlalchemy import select
    from app.db import Event

    event = db.scalar(select(Event).where(Event.slug == slug))
    if not event:
        sys.exit(f"Không có sự kiện '{slug}'")
    return event


def set_active(args, active):
    from app.db import SessionLocal

    with SessionLocal.begin() as db:
        _event(db, args.slug).is_active = active
    print("Đã mở sự kiện." if active else "Đã đóng sự kiện.")


def delete_event(args):
    from app.db import SessionLocal

    if input(f"Xoá toàn bộ dữ liệu của '{args.slug}', kể cả danh sách VĐV, ảnh VĐV đã gửi và chứng nhận "
             "(ảnh gốc được giữ lại)? Gõ lại slug: ") != args.slug:
        sys.exit("Đã huỷ.")
    with SessionLocal.begin() as db:
        event = _event(db, args.slug)
        event_id = event.id
        db.delete(event)
    for folder in (settings.media_dir, settings.upload_dir, settings.cert_dir):
        shutil.rmtree(folder / str(event_id), ignore_errors=True)
    print("Đã xoá.")


def index(args):
    from app import db
    from app.indexer import index_event, lower_priority

    db.init_db()
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    lower_priority()
    while True:
        stats = index_event(args.slug, jobs=args.jobs, retry_errors=args.retry_errors,
                            reindex=args.reindex,
                            settle_seconds=10 if args.watch else 0)
        if not args.watch or any(stats.values()):
            print("Kết quả:", stats, flush=True)
        if not args.watch:
            break
        args.retry_errors = args.reindex = False
        time.sleep(args.interval)


def main():
    parser = argparse.ArgumentParser(description="Quản trị album sự kiện")
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("setup-mysql", help="tạo database và user MySQL")
    p.add_argument("--admin-user", default="root")
    p.set_defaults(func=setup_mysql)

    p = sub.add_parser("add-event", help="tạo sự kiện")
    p.add_argument("slug")
    p.add_argument("--name", required=True)
    p.add_argument("--source", required=True, help="thư mục chứa ảnh gốc")
    p.add_argument("--kind", choices=["run", "graduation", "other"], default="other")
    p.add_argument("--bib", action="store_true", help="bật đọc và tìm số BIB")
    p.add_argument("--bib-pattern", help=r"regex của số BIB, ví dụ ^\d{4}$")
    p.add_argument("--code", help="mã truy cập sự kiện (bỏ trống = công khai)")
    p.add_argument("--allow-original", action="store_true", help="cho tải ảnh gốc")
    p.set_defaults(func=add_event)

    sub.add_parser("download-models", help="tải mô hình khuôn mặt YuNet + SFace").set_defaults(
        func=download_models)

    p = sub.add_parser("import-runners", help="nhập danh sách VĐV từ file CSV UTF-8")
    p.add_argument("slug")
    p.add_argument("file", help="cột cần có: Số BIB, Họ tên, Số điện thoại; tuỳ chọn: Tên BIB, Cự ly, Size áo, "
                                "CCCD, Ngày sinh, Email, Đối tượng")
    p.set_defaults(func=import_runners)

    p = sub.add_parser("send-emails", help="gửi email báo số BIB và link Không gian Runner (SMTP và mẫu email khai báo trên dashboard)")
    p.add_argument("slug")
    p.add_argument("--template", help='bỏ trống: dùng mẫu soạn trên dashboard (chưa soạn thì mẫu mặc định); '
                                      'hoặc file văn bản UTF-8, dòng đầu "Tiêu đề: ...", trường {ho_ten} {bib} '
                                      '{ten_bib} {cu_ly} {size_ao} {doi_tuong} {su_kien} {link}')
    p.add_argument("--dry-run", action="store_true", help="chỉ đếm và in thử email đầu tiên, không gửi")
    p.add_argument("--resend", action="store_true", help="gửi cả cho người đã được gửi trước đó")
    p.add_argument("--bib", nargs="+", help="chỉ gửi cho các số BIB này")
    p.add_argument("--limit", type=int, default=0, help="gửi tối đa N email lần này (Gmail ~500/ngày)")
    p.add_argument("--delay", type=float, default=1.0, help="giây nghỉ giữa 2 email (mặc định 1)")
    p.set_defaults(func=send_emails)

    p = sub.add_parser("export-mail", help="xuất CSV (email, tên, BIB, link) để tự gửi bằng mail merge")
    p.add_argument("slug")
    p.add_argument("--out", required=True)
    p.set_defaults(func=export_mail)

    p = sub.add_parser("watch-data", help="chạy ngầm: xuất nhật ký, tình trạng VĐV và tổng hợp ra CSV, cập nhật định kỳ")
    p.add_argument("slug")
    p.add_argument("--out", default=r"D:\HCMIU-Run-Data", help=r"thư mục ghi file (mặc định D:\HCMIU-Run-Data)")
    p.add_argument("--every", type=float, default=60, help="số giây giữa 2 lần cập nhật (mặc định 60)")
    p.add_argument("--once", action="store_true", help="xuất một lần rồi thoát")
    p.set_defaults(func=watch_data)

    p = sub.add_parser("set-terms", help="đặt điều khoản cam kết từ file văn bản UTF-8")
    p.add_argument("slug")
    p.add_argument("file")
    p.set_defaults(func=set_terms)

    p = sub.add_parser("fix-bibs", help="sửa số BIB đọc sai trong ảnh theo danh sách VĐV (vd. 130120 -> I30120)")
    p.add_argument("slug")
    p.set_defaults(func=fix_bibs)

    p = sub.add_parser("reread-bibs", help="đọc lại số BIB của ảnh đã xử lý (không xử lý lại khuôn mặt)")
    p.add_argument("slug")
    p.add_argument("--jobs", type=int, default=1, help="số tiến trình đọc song song")
    p.set_defaults(func=reread_bibs)

    p = sub.add_parser("pickup", help="mở/đóng nhận racekit (mã QR của VĐV, đăng nhập trang quầy)")
    p.add_argument("slug")
    p.add_argument("state", choices=["on", "off"])
    p.set_defaults(func=pickup)

    sub.add_parser("ensure-secret", help="tạo SECRET_KEY trong .env nếu chưa có").set_defaults(func=ensure_secret)

    p = sub.add_parser("export-photos", help="chép ảnh VĐV đã gửi, đặt tên theo số BIB")
    p.add_argument("slug")
    p.add_argument("--out", required=True)
    p.set_defaults(func=export_photos)

    p = sub.add_parser("assign-certs", help="gán chứng nhận (file đặt tên theo số BIB, vd 1234.pdf)")
    p.add_argument("slug")
    p.add_argument("--dir", required=True)
    p.set_defaults(func=assign_certs)

    sub.add_parser("list-events", help="xem các sự kiện").set_defaults(func=list_events)

    p = sub.add_parser("visits", help="xem bộ đếm lượt truy cập theo ngày")
    p.add_argument("--days", type=int, default=14)
    p.set_defaults(func=show_visits)

    p = sub.add_parser("add-admin", help="tạo tài khoản /admin hoặc đặt lại mật khẩu (nhập ẩn)")
    p.add_argument("username")
    p.add_argument("--name", help="họ tên hiển thị")
    p.add_argument("--link", action="store_true",
                   help="không hỏi mật khẩu; in link dùng 1 lần để người dùng tự đặt mật khẩu trên trình duyệt")
    p.add_argument("--minutes", type=int, default=30, help="thời hạn của link (phút)")
    p.set_defaults(func=add_admin)

    sub.add_parser("list-admins", help="xem các tài khoản /admin").set_defaults(func=list_admins)

    for name, active in (("open-event", True), ("close-event", False)):
        p = sub.add_parser(name)
        p.add_argument("slug")
        p.set_defaults(func=lambda a, v=active: set_active(a, v))

    p = sub.add_parser("delete-event", help="xoá dữ liệu sự kiện")
    p.add_argument("slug")
    p.set_defaults(func=delete_event)

    p = sub.add_parser("index", help="xử lý ảnh trong thư mục của sự kiện")
    p.add_argument("slug")
    p.add_argument("--jobs", type=int, default=1, help="số ảnh xử lý song song (tốn RAM)")
    p.add_argument("--watch", action="store_true", help="theo dõi liên tục ảnh mới")
    p.add_argument("--interval", type=int, default=20)
    p.add_argument("--retry-errors", action="store_true")
    p.add_argument("--reindex", action="store_true", help="xử lý lại toàn bộ ảnh (khi đổi bộ nhận diện)")
    p.set_defaults(func=index)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # logging ghi ra stderr
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    main()
