"""Vận động viên: nhập danh sách đăng ký, điều khoản, mã nhận áo, chứng nhận, xuất ảnh VĐV gửi lên."""
import base64
import csv
import hashlib
import hmac
import io
import re
import secrets
import shutil
import unicodedata
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import db as database
from .config import settings
from .db import Event, EventOption, EventSettings, Runner, RunnerProfile
from .vision import normalize_bib

# tên cột (đã bỏ dấu, chữ thường) -> trường dữ liệu
COLUMNS = {
    "bib": {"bib", "so bib", "bib number", "ma bib", "so bib vdv"},
    "bib_name": {"ten bib", "bib name", "ten tren bib", "ten in tren bib"},
    "full_name": {"ho ten", "ho va ten", "full name", "ten vdv", "ho ten vdv", "ho va ten vdv"},
    "distance": {"cu ly", "distance", "cu ly chay", "cu ly dang ky"},
    "shirt_size": {"size ao", "size", "shirt size", "co ao", "kich co ao"},
    "phone": {"so dien thoai", "sdt", "dien thoai", "phone", "so dt", "phone number"},
    # thông tin thêm, lưu ở bảng runner_profiles
    "id_number": {"cccd", "so cccd", "can cuoc", "can cuoc cong dan", "so can cuoc", "cmnd", "so cmnd",
                  "cccd/cmnd", "so cccd/cmnd", "cmnd/cccd", "so dinh danh", "id number", "so cccd/ho chieu"},
    "birth_date": {"ngay sinh", "ngay thang nam sinh", "ngay/thang/nam sinh", "dob", "birth date", "date of birth",
                   "birthday"},
    "email": {"email", "e-mail", "dia chi email", "gmail", "mail"},
    "category": {"doi tuong", "nhom", "phan loai", "loai", "category", "doi tuong tham gia", "loai vdv"},
    # người liên hệ khẩn cấp, lưu ở event_options (app/emergency.py), chỉ mở khi người có quyền bấm xem
    "emergency_name": {"nguoi lien he khan cap", "ho ten nguoi lien he khan cap", "ten nguoi lien he khan cap",
                       "lien he khan cap", "nguoi lien he", "ho ten nguoi lien he", "ten nguoi lien he", "nguoi than",
                       "ho ten nguoi than", "emergency contact", "emergency contact name"},
    "emergency_phone": {"sdt khan cap", "so dien thoai khan cap", "sdt nguoi lien he khan cap",
                        "so dien thoai nguoi lien he khan cap", "sdt nguoi lien he", "so dien thoai nguoi lien he",
                        "sdt nguoi than", "so dien thoai nguoi than", "emergency phone", "emergency contact phone"},
    "emergency_relation": {"quan he", "moi quan he", "quan he voi vdv", "moi quan he voi vdv",
                           "quan he voi nguoi lien he", "relationship", "quan he nguoi lien he khan cap"},
}
REQUIRED = ("bib", "full_name", "phone")
CERT_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
LIMITS = {"bib_name": 100, "full_name": 200, "distance": 50, "shirt_size": 20}


class RunnerDataError(ValueError):
    """Lỗi trong file đăng ký; nội dung hiển thị cho người vận hành."""


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text).strip().lower()


def normalize_phone(text: str) -> str:
    """Chỉ giữ chữ số, đổi đầu số +84/84 thành 0."""
    digits = re.sub(r"\D", "", text or "")
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    elif len(digits) == 9:  # Excel làm mất số 0 ở đầu
        digits = "0" + digits
    return digits


def name_like(text: str) -> str:
    """Mẫu LIKE tìm theo tên: các từ nối bằng %, nên tên lưu có 2 dấu cách liền nhau
    ("Đỗ Quang  Long") vẫn khớp khi gõ "Đỗ Quang Long". Dùng với escape="\\"."""
    words = unicodedata.normalize("NFC", text or "").split()
    escaped = [w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for w in words]
    return "%" + "%".join(escaped) + "%"


def fold_name(text: str) -> str:
    """Tên để so khớp: bỏ dấu, chữ thường, bỏ mọi dấu cách ("Chí  Huy" -> "chihuy")."""
    text = unicodedata.normalize("NFD", (text or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if not unicodedata.combining(c) and not c.isspace()).lower()


def normalize_id_number(text: str) -> str:
    """Số giấy tờ để đăng nhập: CCCD 12 số, CMND 9 số (Excel hay làm mất số 0 ở đầu nên bù lại),
    hoặc hộ chiếu / số giấy tờ khác 6-20 ký tự chữ và số. Trả "" nếu không dùng được."""
    text = (text or "").strip()
    if re.search(r"[A-Za-z]", text):   # hộ chiếu: giữ chữ hoa và số
        value = re.sub(r"[^0-9A-Z]", "", text.upper())
        return value if 6 <= len(value) <= 20 else ""
    digits = re.sub(r"\D", "", text)
    if len(digits) in (8, 11):
        digits = "0" + digits
    return digits if 6 <= len(digits) <= 20 else ""


def known_bibs(event_id: int) -> set[str]:
    """Các số BIB đã đăng ký của sự kiện (để sửa số BIB OCR đọc sai, vision.snap_bib)."""
    with database.SessionLocal() as db:
        return set(db.scalars(select(Runner.bib).where(Runner.event_id == event_id)))


def fix_photo_bibs(event_id: int) -> dict:
    """Sửa số BIB đã đọc trong ảnh theo danh sách VĐV hiện tại (chạy lại sau khi nhập/sửa danh sách VĐV).
    Chỉ đổi bảng bibs (sửa số, gộp trùng trong cùng ảnh, bỏ số không khớp BIB đã đăng ký nào); không đụng ảnh hay
    khuôn mặt. Chưa có danh sách VĐV thì không bỏ gì."""
    from sqlalchemy import delete

    from .db import Bib
    from .vision import snap_bib
    known = known_bibs(event_id)
    changed = merged = dropped = 0
    with database.SessionLocal.begin() as db:
        rows = db.scalars(select(Bib).where(Bib.event_id == event_id).order_by(Bib.photo_id, Bib.confidence.desc())).all()
        seen: set[tuple[int, str]] = set()
        drop = []
        for row in rows:
            fixed = snap_bib(row.number, known)
            if known and fixed not in known:
                drop.append(row.id)
                dropped += 1
                continue
            if (row.photo_id, fixed) in seen:
                drop.append(row.id)
                merged += 1
                continue
            seen.add((row.photo_id, fixed))
            if fixed != row.number:
                row.number = fixed
                changed += 1
        if drop:
            db.execute(delete(Bib).where(Bib.id.in_(drop)))
    return {"checked": len(rows), "changed": changed, "merged": merged, "dropped": dropped}


def staff_query(slug: str, token: str) -> str:
    """Phần đuôi đường dẫn trong mã QR. Sự kiện của trang chủ bỏ ?e= cho mã ngắn, thưa, dễ quét
    (trang quầy tự lấy sự kiện của trang chủ); mã cũ có ?e= vẫn dùng được."""
    from urllib.parse import quote
    return f"/staff?t={token}" if slug == settings.landing_event else f"/staff?e={quote(slug)}&t={token}"


def has_medal(category: str) -> bool:
    """Đối tượng ghi "... · Có huy chương" / "... · Không huy chương" (theo gói đăng ký)."""
    text = unicodedata.normalize("NFC", category or "").lower()
    return "huy chương" in text and "không huy chương" not in text


def medal_badge(distance: str, category: str) -> str:
    """Có huy chương thì giữa mã QR có hình huy chương (không ghi cự ly); trống nếu không đăng ký huy chương."""
    return "HC" if has_medal(category) else ""


def qr_caption(bib: str, category: str) -> str:
    """Dòng chữ (ASCII) dưới ảnh mã QR để nhìn là biết có huy chương hay không."""
    return f"BIB {bib} - {'CO' if has_medal(category) else 'KHONG'} HUY CHUONG"


def id_hash(digits: str) -> str:
    """Không lưu số CCCD nguyên văn: lưu HMAC bằng SECRET_KEY, đủ để so khi đăng nhập."""
    if not settings.secret_key:
        raise RunnerDataError("Chưa cấu hình SECRET_KEY. Chạy: python manage.py ensure-secret")
    return hmac.new(settings.secret_key.encode(), f"cccd:{digits}".encode(), hashlib.sha256).hexdigest()


def parse_birth_date(text: str) -> date | None:
    """Ngày sinh kiểu Việt Nam: ngày/tháng/năm (dấu / - .), hoặc năm-tháng-ngày như Excel và ô nhập ngày."""
    text = (text or "").strip()
    if not text:
        return None
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?", text):
        year, month, day = map(int, m.groups())
    elif m := re.fullmatch(r"(\d{1,2})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{4})", text):
        day, month, year = map(int, m.groups())
    elif m := re.fullmatch(r"(\d{2})(\d{2})(\d{4})", text):   # 31122000
        day, month, year = map(int, m.groups())
    else:
        return None
    try:
        value = date(year, month, day)
    except ValueError:
        return None
    return value if 1900 <= value.year <= datetime.now().year else None


def read_rows(raw: bytes) -> list[dict]:
    """Đọc file CSV (UTF-8, dấu phẩy hoặc chấm phẩy) thành danh sách VĐV đã chuẩn hoá.
    Thông tin thêm (CCCD, ngày sinh, email, đối tượng) nằm trong row["profile"], chỉ gồm các cột có trong file."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RunnerDataError("File không phải UTF-8. Trong Excel chọn Lưu thành > CSV UTF-8.") from None
    first = text.splitlines()[0] if text.strip() else ""
    reader = csv.reader(io.StringIO(text), delimiter=";" if first.count(";") > first.count(",") else ",")
    header = next(reader, None)
    if not header:
        raise RunnerDataError("File trống.")
    index = {}
    for i, name in enumerate(header):
        for field, aliases in COLUMNS.items():
            if _plain(name) in aliases and field not in index:
                index[field] = i
    if missing := [f for f in REQUIRED if f not in index]:
        raise RunnerDataError(f"Thiếu cột {', '.join(missing)}. Các cột đọc được: {', '.join(header)}")

    rows, seen = [], {}
    for line, values in enumerate(reader, start=2):
        if not any(v.strip() for v in values):
            continue
        get = lambda f: values[index[f]].strip() if f in index and index[f] < len(values) else ""  # noqa: E731
        row = {f: get(f)[:LIMITS[f]] for f in LIMITS}
        row["bib"], row["phone"] = normalize_bib(get("bib")), normalize_phone(get("phone"))
        if not re.fullmatch(r"[0-9A-Z]{1,16}", row["bib"]):
            raise RunnerDataError(f"Dòng {line}: số BIB không hợp lệ '{get('bib')}'")
        if not row["full_name"]:
            raise RunnerDataError(f"Dòng {line}: thiếu họ tên")
        row["warnings"] = []
        if not re.fullmatch(r"0\d{9,10}", row["phone"]):
            # không dừng cả file vì một số sai; VĐV vẫn đăng nhập được bằng CCCD
            row["warnings"].append(f"Dòng {line} (BIB {row['bib']}): số điện thoại '{get('phone')}' không hợp lệ, để trống")
            row["phone"] = ""
        if row["bib"] in seen:
            raise RunnerDataError(f"Dòng {line}: BIB {row['bib']} trùng với dòng {seen[row['bib']]}")
        seen[row["bib"]] = line
        profile = {}
        if "id_number" in index:
            number = normalize_id_number(get("id_number"))
            if get("id_number") and not number:
                row["warnings"].append(f"Dòng {line} (BIB {row['bib']}): số giấy tờ '{get('id_number')}' không hợp lệ, "
                                       "VĐV đăng nhập bằng SĐT + ngày sinh")
            profile["id_hash"] = id_hash(number) if number else None
        if "birth_date" in index:
            birth = parse_birth_date(get("birth_date"))
            if get("birth_date") and not birth:
                raise RunnerDataError(f"Dòng {line}: ngày sinh không hợp lệ '{get('birth_date')}' (dạng 31/12/2000)")
            profile["birth_date"] = birth
        if "email" in index:
            email = get("email").lower()[:200]
            if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise RunnerDataError(f"Dòng {line}: email không hợp lệ '{get('email')}'")
            profile["email"] = email
        if "category" in index:
            profile["category"] = get("category")[:50]
        row["profile"] = profile
        row["emergency"] = None
        if {"emergency_name", "emergency_phone"} & index.keys() and (get("emergency_name") or get("emergency_phone")):
            phone = normalize_phone(get("emergency_phone"))
            if get("emergency_phone") and not re.fullmatch(r"0\d{9,10}", phone):
                row["warnings"].append(f"Dòng {line} (BIB {row['bib']}): SĐT người liên hệ khẩn cấp "
                                       f"'{get('emergency_phone')}' không đúng dạng, vẫn lưu nguyên văn")
                phone = get("emergency_phone")[:20]
            row["emergency"] = (" ".join(get("emergency_name").split()), phone,
                                " ".join(get("emergency_relation").split()))
        rows.append(row)
    bad_phones = sum(1 for r in rows if not r["phone"])
    if rows and bad_phones > max(3, len(rows) // 5):
        raise RunnerDataError(f"{bad_phones}/{len(rows)} dòng có số điện thoại không hợp lệ. Kiểm tra lại cột Số điện thoại.")
    return rows


def _event(db, slug: str) -> Event:
    event = db.scalar(select(Event).where(Event.slug == slug))
    if not event:
        raise RunnerDataError(f"Không có sự kiện '{slug}'")
    return event


def import_runners(slug: str, raw: bytes) -> dict:
    """Thêm VĐV mới, cập nhật VĐV đã có (theo BIB). Giữ nguyên ảnh, chứng nhận và trạng thái đã có."""
    from . import emergency
    rows = read_rows(raw)
    stats = {"new": 0, "updated": 0, "not_in_file": 0, "warnings": []}
    with database.SessionLocal.begin() as db:
        event = _event(db, slug)
        contacts = emergency.all_for_event(db, event.id)
        existing = {r.bib: r for r in db.scalars(select(Runner).where(Runner.event_id == event.id))}
        profiles = {p.runner_id: p for p in db.scalars(select(RunnerProfile).where(RunnerProfile.event_id == event.id))}
        for row in rows:
            extra = row.pop("profile")
            contact = row.pop("emergency")
            stats["warnings"].extend(row.pop("warnings"))
            if runner := existing.pop(row["bib"], None):
                for field, value in row.items():
                    setattr(runner, field, value)
                stats["updated"] += 1
            else:
                runner = Runner(event_id=event.id, **row)
                db.add(runner)
                db.flush()   # cần runner.id cho bảng runner_profiles
                stats["new"] += 1
            profile = profiles.get(runner.id)
            if not profile:
                profile = RunnerProfile(runner_id=runner.id, event_id=event.id)
                db.add(profile)
            for field, value in extra.items():
                setattr(profile, field, value)
            # ô trống không xoá; thông tin VĐV tự sửa ở Không gian Runner được giữ
            if contact and (contacts.get(runner.id) or {}).get("src") != "runner":
                db.merge(EventOption(event_id=event.id, key=emergency.key(runner.id),
                                     value=emergency.dump(*contact, source="import")))
        stats["not_in_file"] = len(existing)  # không xoá, vì có thể đã gửi ảnh hoặc có chứng nhận
    return stats


def get_profile(db, runner: Runner) -> RunnerProfile:
    """Thông tin thêm của VĐV; VĐV nhập từ trước khi có bảng runner_profiles thì tạo dòng trống."""
    profile = db.get(RunnerProfile, runner.id)
    if not profile:
        profile = RunnerProfile(runner_id=runner.id, event_id=runner.event_id)
        db.add(profile)
        db.flush()
    return profile


def find_for_login(db, event_id: int, id_number: str = "", phone: str = "",
                   birth: date | None = None) -> list[Runner]:
    """VĐV khớp số CCCD, hoặc khớp cả số điện thoại lẫn ngày sinh."""
    stmt = (select(Runner).join(RunnerProfile, RunnerProfile.runner_id == Runner.id)
            .where(Runner.event_id == event_id))
    if id_number:
        if not settings.secret_key:
            return []
        stmt = stmt.where(RunnerProfile.event_id == event_id, RunnerProfile.id_hash == id_hash(id_number))
    elif phone and birth:
        stmt = stmt.where(Runner.phone == phone, RunnerProfile.birth_date == birth)
    else:
        return []
    return list(db.scalars(stmt.order_by(Runner.bib)))


def pickup_token(event_id: int, runner_id: int) -> str:
    """Mã nhận áo trong QR: ký bằng SECRET_KEY nên không đoán hay sửa được, không cần lưu vào DB."""
    if not settings.secret_key:
        raise RunnerDataError("Chưa cấu hình SECRET_KEY. Chạy: python manage.py ensure-secret")
    mac = hmac.new(settings.secret_key.encode(), f"shirt:{event_id}:{runner_id}".encode(), hashlib.sha256)
    return f"{runner_id}.{base64.urlsafe_b64encode(mac.digest()[:15]).decode()}"


def runner_id_from_token(event_id: int, token: str) -> int | None:
    head, _, _ = token.partition(".")
    if not head.isdigit() or len(token) > 64:
        return None
    try:
        expected = pickup_token(event_id, int(head))
    except RunnerDataError:
        return None
    return int(head) if hmac.compare_digest(expected, token) else None


def event_settings(db, event_id: int) -> EventSettings:
    return db.get(EventSettings, event_id) or EventSettings(event_id=event_id)


def set_terms(slug: str, text: str) -> None:
    """Đặt điều khoản cam kết. VĐV đã xác nhận bản cũ sẽ phải xác nhận lại."""
    text = text.strip()
    if not text:
        raise RunnerDataError("Điều khoản trống.")
    with database.SessionLocal.begin() as db:
        saved = event_settings(db, _event(db, slug).id)
        saved.terms, saved.terms_updated_at = text, datetime.now()
        db.merge(saved)


def set_pickup(slug: str, on: bool) -> None:
    """Mở/đóng nhận racekit: VĐV thấy mã QR, tài khoản có quyền phát áo đăng nhập được trang quầy."""
    from . import features
    if on and not settings.secret_key:
        raise RunnerDataError("Chưa cấu hình SECRET_KEY để ký mã QR. Chạy: python manage.py ensure-secret")
    with database.SessionLocal() as db:
        event_id = _event(db, slug).id
    features.set_pickup_open(event_id, on)


def photo_path(event_id: int, token: str) -> Path:
    return settings.upload_dir / str(event_id) / f"{token}.jpg"


def cert_path(event_id: int, name: str) -> Path:
    return settings.cert_dir / str(event_id) / name


def assign_certificates(slug: str, folder: Path) -> dict:
    """Gán file chứng nhận đặt tên theo số BIB (vd 1234.pdf) cho VĐV tương ứng. File cũ được thay thế."""
    folder = folder.resolve()
    if not folder.is_dir():
        raise RunnerDataError(f"Không thấy thư mục: {folder}")
    files = {}
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.lower() in CERT_EXTENSIONS:
            files.setdefault(normalize_bib(path.stem), path)
    stats = {"assigned": 0, "no_runner": [], "no_certificate": 0}
    with database.SessionLocal.begin() as db:
        event = _event(db, slug)
        runners = {r.bib: r for r in db.scalars(select(Runner).where(Runner.event_id == event.id))}
        target = settings.cert_dir / str(event.id)
        target.mkdir(parents=True, exist_ok=True)
        for bib, source in files.items():
            runner = runners.get(bib)
            if not runner:
                stats["no_runner"].append(source.name)
                continue
            old = runner.certificate_file
            # token mới mỗi lần để đường dẫn tải cũ không còn trả về file cũ
            runner.certificate_token = secrets.token_urlsafe(16)
            runner.certificate_file = runner.certificate_token + source.suffix.lower()
            shutil.copyfile(source, target / runner.certificate_file)
            if old:
                cert_path(event.id, old).unlink(missing_ok=True)
                for thumb in (target / "_thumbs").glob(f"{old}.*.jpg"):   # ảnh xem lại của bản cũ
                    thumb.unlink(missing_ok=True)
            stats["assigned"] += 1
        stats["no_certificate"] = sum(1 for r in runners.values() if not r.certificate_file)
    return stats


def export_photos(slug: str, out: Path) -> int:
    """Chép ảnh VĐV đã gửi ra thư mục `out`, đặt tên theo số BIB, để làm chứng nhận."""
    out.mkdir(parents=True, exist_ok=True)
    count = 0
    with database.SessionLocal() as db:
        event = _event(db, slug)
        runners = db.scalars(select(Runner).where(Runner.event_id == event.id, Runner.photo_token.is_not(None)))
        rows = [(r.bib, r.full_name, r.distance, r.photo_token) for r in runners]
    with (out / "danh-sach.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Số BIB", "Họ tên", "Cự ly", "File ảnh"])
        for bib, name, distance, token in rows:
            source = photo_path(event.id, token)
            if source.is_file():
                shutil.copyfile(source, out / f"{bib}.jpg")
                writer.writerow([bib, name, distance, f"{bib}.jpg"])
                count += 1
    return count


def ensure_profile(runner: Runner) -> None:
    """Tạo dòng runner_profiles nếu chưa có (2 máy cùng tạo thì máy sau bỏ qua lỗi trùng khoá)."""
    try:
        with database.SessionLocal.begin() as db:
            get_profile(db, runner)
    except IntegrityError:
        pass
