"""Dữ liệu Yearbook (dự án yearbook.iuoss.com, Node.js, thư mục YB_DIR) cho dashboard /yb-admin.

- MySQL riêng của yearbook (YB_DB_*): photos, access_log, download_log, survey_tickets và photo_trash
  (bảng thùng rác do dashboard tạo). Yearbook đọc bảng photos để biết MSSV nào có ảnh.
- Ảnh gốc: YB_DIR/data/photos/<MSSV>/<file>; ảnh thu nhỏ: YB_DIR/data/cache (v<id>_<rộng>.jpg, m<id>_full.jpg,
  a<id>.jpg...). Thay/chuyển/xoá ảnh thì xoá cache của ảnh đó để trang yearbook tạo lại.
- Danh sách "họ tên, MSSV, mã 6 số": YB_DIR/data/refs.csv (không tiêu đề, CRLF); yearbook tự nạp lại khi file đổi.
  Mỗi lần ghi đều lưu bản cũ vào data/refs-history.
- Thùng rác: file chuyển vào YB_DIR/data/trash, khôi phục được.
"""
import csv
import io
import re
import secrets
import shutil
import threading
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import (BigInteger, Column, DateTime, Integer, MetaData, SmallInteger, String, Table, Text,
                        UniqueConstraint, or_, create_engine, delete, func, insert, select, update)

from .config import settings

Image.MAX_IMAGE_PIXELS = 200_000_000   # ảnh máy ảnh 60 MP vẫn đọc được, chặn ảnh "bom giải nén"

metadata = MetaData()
_ID = BigInteger().with_variant(Integer, "sqlite")
photos = Table(
    "photos", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("mssv", String(20), nullable=False, index=True),
    Column("file_name", String(255), nullable=False),
    Column("created_at", DateTime, server_default=func.now()),
    UniqueConstraint("mssv", "file_name", name="uq_photo"),
    mysql_charset="utf8mb4",
)
access_log = Table(
    "access_log", metadata,
    Column("id", _ID, primary_key=True, autoincrement=True),
    Column("mssv", String(20)), Column("ip", String(64), nullable=False),
    Column("ok", SmallInteger, nullable=False), Column("ts", DateTime, server_default=func.now()),
    mysql_charset="utf8mb4",
)
download_log = Table(
    "download_log", metadata,
    Column("id", _ID, primary_key=True, autoincrement=True),
    Column("mssv", String(20), nullable=False), Column("photo_id", Integer),
    Column("kind", String(16), nullable=False), Column("ip", String(64), nullable=False),
    Column("ts", DateTime, server_default=func.now()),
    mysql_charset="utf8mb4",
)
survey_tickets = Table(
    "survey_tickets", metadata,
    Column("id", String(32), primary_key=True), Column("ip", String(64), nullable=False),
    Column("created_at", DateTime, server_default=func.now()), Column("done_at", DateTime),
    mysql_charset="utf8mb4",
)
# Phiếu khảo sát buổi lễ (yearbook src/grad.js tạo bảng; mỗi MSSV một dòng, nộp lại thì ghi đè)
survey_responses = Table(
    "survey_responses", metadata,
    Column("mssv", String(20), primary_key=True), Column("ho_ten", String(120), nullable=False),
    Column("email", String(160), nullable=False), Column("phone", String(20), nullable=False),
    Column("viec_lam", String(20), nullable=False), Column("khu_vuc", String(40)), Column("linh_vuc", String(200)),
    Column("kenh", String(60)), Column("kenh_truong", String(200)), Column("don_vi", String(200)),
    Column("ly_do", String(120)), Column("hoc_tiep", String(40)), Column("ho_tro", String(500), nullable=False),
    Column("gop_y", Text, nullable=False), Column("ticket", String(32), nullable=False),
    Column("ip", String(64), nullable=False),
    Column("created_at", DateTime, server_default=func.now()), Column("updated_at", DateTime, server_default=func.now()),
    mysql_charset="utf8mb4",
)
photo_trash = Table(
    "photo_trash", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("photo_id", Integer), Column("mssv", String(20), nullable=False),
    Column("file_name", String(255), nullable=False), Column("trash_file", String(300), nullable=False),
    Column("size", BigInteger, default=0), Column("deleted_by", String(64), default=""),
    Column("deleted_at", DateTime, server_default=func.now()),
    mysql_charset="utf8mb4",
)

MSSV_RE = re.compile(r"^[A-Z0-9]{5,20}$")
# MSSV đọc từ tên file: chữ rồi số (ITITIU21001, MBAIU21008); "DSC00022.jpg" không bị nhận nhầm là MSSV
MSSV_IN_NAME = re.compile(r"^([A-Za-z]{4,8}[0-9]{4,6})(?=[_.\-])")
CH_RE = re.compile(r"^[MP][A-Z]{2}(IU|AG)[0-9]+$")   # cao học (giống src/level.js của yearbook)
EXTS = (".jpg", ".jpeg", ".png", ".webp")

_engine = None
_engine_lock = threading.Lock()
_files_lock = threading.RLock()   # mọi thao tác ghi file ảnh / refs.csv đi qua khoá này
_ready = False


class YbError(ValueError):
    """Lỗi hiển thị thẳng cho người dùng dashboard."""


def engine():
    global _engine, _ready
    with _engine_lock:
        if _engine is None:
            url = settings.yb_database_url
            if str(url).startswith("sqlite"):
                _engine = create_engine(url, connect_args={"check_same_thread": False})
            else:
                _engine = create_engine(url, pool_size=5, max_overflow=5, pool_pre_ping=True, pool_recycle=3600)
        if not _ready:
            metadata.create_all(_engine)   # bảng đã có thì giữ nguyên (thực tế chỉ tạo photo_trash)
            _ready = True
    return _engine


def reset_engine():
    """Cho test: đổi YB_DB_URL rồi tạo lại kết nối."""
    global _engine, _ready
    with _engine_lock:
        if _engine is not None:
            _engine.dispose()
        _engine, _ready = None, False


# ---------- Đường dẫn ----------

def data_dir() -> Path:
    return Path(settings.yb_dir) / "data"


def photo_dir() -> Path:
    return data_dir() / "photos"


def cache_dir() -> Path:
    return data_dir() / "cache"


def trash_dir() -> Path:
    return data_dir() / "trash"


def refs_file() -> Path:
    return data_dir() / "refs.csv"


def norm_mssv(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def check_mssv(value: str) -> str:
    mssv = norm_mssv(value)
    if not MSSV_RE.fullmatch(mssv):
        raise YbError("MSSV gồm 5-20 chữ cái/số, ví dụ ITITIU21001.")
    return mssv


def level_of(mssv: str) -> str:
    return "ch" if CH_RE.match(mssv) else "sv"


def safe_name(name: str) -> str:
    base = Path(str(name or "")).name
    base = unicodedata.normalize("NFC", base)
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "anh"
    stem, dot, ext = base.rpartition(".")
    if not dot or f".{ext.lower()}" not in EXTS:
        raise YbError("Chỉ nhận ảnh JPG, PNG, WEBP.")
    return f"{stem[:200]}.{ext.lower() if ext.lower() != 'jpeg' else 'jpg'}"


def original_path(mssv: str, file_name: str) -> Path:
    root = photo_dir().resolve()
    path = (root / mssv / Path(file_name).name).resolve()
    if not path.is_relative_to(root / mssv):
        raise YbError("Đường dẫn ảnh không hợp lệ.")
    return path


def clear_cache(photo_id: int) -> None:
    folder = cache_dir()
    if not folder.is_dir():
        return
    for pattern in (f"v{photo_id}_*", f"m{photo_id}_*", f"p{photo_id}_*", f"a{photo_id}.jpg", f"d{photo_id}_*"):
        for f in folder.glob(pattern):
            f.unlink(missing_ok=True)


def _remove_empty_dir(mssv: str) -> None:
    try:
        (photo_dir() / mssv).rmdir()
    except OSError:
        pass


# ---------- Ảnh: đọc, thu nhỏ ----------

def check_image(data: bytes) -> tuple[int, int]:
    if len(data) > settings.yb_max_photo_mb * 1024 * 1024:
        raise YbError(f"Ảnh lớn hơn {settings.yb_max_photo_mb} MB.")
    try:
        with Image.open(io.BytesIO(data)) as img:
            size = img.size
            img.verify()
        return size
    except YbError:
        raise
    except Exception:
        raise YbError("File không phải ảnh hợp lệ.") from None


def resized(photo_id: int, mssv: str, file_name: str, width: int) -> Path:
    """Ảnh thu nhỏ trong cache của yearbook. Rộng 1200 trùng tên với ảnh xem trước của trang yearbook."""
    cache_dir().mkdir(parents=True, exist_ok=True)
    out = cache_dir() / (f"v{photo_id}_{width}.jpg" if width in (480, 1200) else f"d{photo_id}_{width}.jpg")
    if out.exists():
        return out
    src = original_path(mssv, file_name)
    with Image.open(src) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        if img.width > width:
            img = img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)
        tmp = out.with_suffix(f".{secrets.token_hex(4)}.tmp")
        img.save(tmp, "JPEG", quality=80, optimize=True)
    tmp.replace(out)
    return out


# ---------- Ảnh: thêm, thay, chuyển, xoá ----------

def name_for_upload(original: str, forced: str = "", hint: str = "") -> tuple[str, str]:
    """(MSSV, tên file lưu). Thứ tự: MSSV chọn sẵn > MSSV đầu tên file > tên thư mục chứa file (zip/Drive)."""
    safe = safe_name(original)
    forced = norm_mssv(forced)
    if forced:
        check_mssv(forced)
        return forced, safe if safe.upper().startswith(forced) else f"{forced}_{safe}"
    m = MSSV_IN_NAME.match(safe)
    if m:
        return m.group(1).upper(), safe
    h = norm_mssv(hint)
    if MSSV_RE.fullmatch(h) and re.search(r"[A-Z]", h) and re.search(r"[0-9]{4}", h):
        return h, f"{h}_{safe}"
    raise YbError("Không xác định được MSSV: tên file cần bắt đầu bằng MSSV (vd ITITIU21001.jpg, "
                  "ITITIU21001_2.jpg) hoặc chọn MSSV trước khi tải lên.")


def _row(conn, photo_id: int):
    row = conn.execute(select(photos).where(photos.c.id == photo_id)).mappings().first()
    if not row:
        raise YbError("Không tìm thấy ảnh (có thể đã bị xoá).")
    return row


def get_photo(photo_id: int) -> dict:
    with engine().connect() as conn:
        return dict(_row(conn, photo_id))


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def save_photo(mssv: str, file_name: str, data: bytes, overwrite: bool = False) -> dict:
    """Lưu 1 ảnh. Trùng tên: overwrite=False thì bỏ qua, True thì thay nội dung (giữ id)."""
    check_image(data)
    mssv = check_mssv(mssv)
    path = original_path(mssv, file_name)
    with _files_lock, engine().begin() as conn:
        row = conn.execute(select(photos.c.id).where(photos.c.mssv == mssv, photos.c.file_name == file_name)).first()
        if row and path.exists() and not overwrite:
            return {"status": "skip", "id": row.id, "mssv": mssv, "name": file_name, "reason": "đã có ảnh trùng tên"}
        _write_atomic(path, data)
        if row:
            clear_cache(row.id)
            return {"status": "replaced", "id": row.id, "mssv": mssv, "name": file_name}
        pid = conn.execute(insert(photos).values(mssv=mssv, file_name=file_name)).inserted_primary_key[0]
        clear_cache(pid)
        return {"status": "new", "id": pid, "mssv": mssv, "name": file_name}


def replace_photo(photo_id: int, data: bytes) -> dict:
    check_image(data)
    with _files_lock, engine().begin() as conn:
        row = _row(conn, photo_id)
        _write_atomic(original_path(row["mssv"], row["file_name"]), data)
        clear_cache(photo_id)
        return {"id": photo_id, "mssv": row["mssv"], "name": row["file_name"]}


def move_photo(photo_id: int, new_mssv: str | None = None, new_name: str | None = None) -> dict:
    """Đổi tên và/hoặc chuyển ảnh sang MSSV khác (giữ id, xoá cache)."""
    with _files_lock, engine().begin() as conn:
        row = _row(conn, photo_id)
        mssv = check_mssv(new_mssv) if new_mssv else row["mssv"]
        name = safe_name(new_name) if new_name else row["file_name"]
        if mssv != row["mssv"] and not new_name and not name.upper().startswith(mssv):
            # ảnh chuyển sang MSSV khác: tên file mang MSSV mới cho dễ nhận ra (giống cách yearbook đặt tên)
            old = row["mssv"]
            name = (mssv + name[len(old):]) if name.upper().startswith(old) else f"{mssv}_{name}"
        if (mssv, name) == (row["mssv"], row["file_name"]):
            return {"id": photo_id, "mssv": mssv, "name": name, "changed": False}
        if conn.execute(select(photos.c.id).where(photos.c.mssv == mssv, photos.c.file_name == name)).first():
            raise YbError(f"{mssv} đã có ảnh tên {name}.")
        src, dst = original_path(row["mssv"], row["file_name"]), original_path(mssv, name)
        if dst.exists():
            raise YbError(f"Thư mục {mssv} đã có file {name} (chưa có trong danh sách ảnh). Hãy đổi tên khác.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.exists():
            shutil.move(str(src), str(dst))
        conn.execute(update(photos).where(photos.c.id == photo_id).values(mssv=mssv, file_name=name))
        clear_cache(photo_id)
    _remove_empty_dir(row["mssv"])
    return {"id": photo_id, "mssv": mssv, "name": name, "changed": True, "from": f"{row['mssv']}/{row['file_name']}"}


def trash_photo(photo_id: int, username: str) -> dict:
    with _files_lock, engine().begin() as conn:
        row = _row(conn, photo_id)
        src = original_path(row["mssv"], row["file_name"])
        trash_dir().mkdir(parents=True, exist_ok=True)
        stored = f"{datetime.now():%Y%m%d-%H%M%S}_{secrets.token_hex(3)}_{row['mssv']}_{row['file_name']}"
        size = src.stat().st_size if src.exists() else 0
        if src.exists():
            shutil.move(str(src), str(trash_dir() / stored))
        conn.execute(insert(photo_trash).values(photo_id=photo_id, mssv=row["mssv"], file_name=row["file_name"],
                                                trash_file=stored, size=size, deleted_by=username))
        conn.execute(delete(photos).where(photos.c.id == photo_id))
        clear_cache(photo_id)
    _remove_empty_dir(row["mssv"])
    return {"mssv": row["mssv"], "name": row["file_name"]}


def list_trash(limit: int = 500) -> list[dict]:
    with engine().connect() as conn:
        rows = conn.execute(select(photo_trash).order_by(photo_trash.c.id.desc()).limit(limit)).mappings().all()
    return [{"id": r["id"], "mssv": r["mssv"], "name": r["file_name"], "size": r["size"],
             "deleted_by": r["deleted_by"], "deleted_at": _iso(r["deleted_at"]),
             "missing": not (trash_dir() / r["trash_file"]).exists()} for r in rows]


def trash_path(trash_id: int) -> tuple[dict, Path]:
    with engine().connect() as conn:
        row = conn.execute(select(photo_trash).where(photo_trash.c.id == trash_id)).mappings().first()
    if not row:
        raise YbError("Không tìm thấy ảnh trong thùng rác.")
    path = (trash_dir() / Path(row["trash_file"]).name).resolve()
    return dict(row), path


def restore_photo(trash_id: int) -> dict:
    with _files_lock:
        row, src = trash_path(trash_id)
        if not src.exists():
            raise YbError("File trong thùng rác không còn trên ổ đĩa, không khôi phục được.")
        mssv, name = row["mssv"], row["file_name"]
        with engine().begin() as conn:
            stem, ext = name.rsplit(".", 1)
            n = 1
            while (conn.execute(select(photos.c.id).where(photos.c.mssv == mssv, photos.c.file_name == name)).first()
                   or original_path(mssv, name).exists()):
                n += 1
                name = f"{stem}_khoi-phuc{n if n > 2 else ''}.{ext}"
            dst = original_path(mssv, name)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            pid = conn.execute(insert(photos).values(mssv=mssv, file_name=name)).inserted_primary_key[0]
            conn.execute(delete(photo_trash).where(photo_trash.c.id == trash_id))
            clear_cache(pid)
    return {"id": pid, "mssv": mssv, "name": name}


def purge_trash(trash_id: int | None = None, older_than_days: int | None = None) -> int:
    """Xoá hẳn 1 ảnh (trash_id) hoặc mọi ảnh trong thùng rác (cũ hơn N ngày nếu có)."""
    with _files_lock, engine().begin() as conn:
        stmt = select(photo_trash)
        if trash_id is not None:
            stmt = stmt.where(photo_trash.c.id == trash_id)
        if older_than_days is not None:
            stmt = stmt.where(photo_trash.c.deleted_at < datetime.now() - timedelta(days=older_than_days))
        rows = conn.execute(stmt).mappings().all()
        for r in rows:
            (trash_dir() / Path(r["trash_file"]).name).unlink(missing_ok=True)
        if rows:
            conn.execute(delete(photo_trash).where(photo_trash.c.id.in_([r["id"] for r in rows])))
    return len(rows)


# ---------- Danh sách & mã 6 số (refs.csv) ----------

def _parse_refs(text: str) -> list[tuple[str, str, str]]:
    rows = []
    for rec in csv.reader(io.StringIO(text.lstrip("﻿"))):
        if len(rec) < 3:
            continue
        name, mssv, ref = rec[0].strip(), norm_mssv(rec[1]), re.sub(r"\s+", "", rec[2])
        if mssv and ref:
            rows.append((name, mssv, ref))
    return rows


def load_refs() -> list[tuple[str, str, str]]:
    try:
        return _parse_refs(refs_file().read_text("utf-8"))
    except FileNotFoundError:
        return []


def refs_map(rows=None) -> dict[str, dict]:
    """MSSV -> {name, codes[]} theo thứ tự trong file (giống cách yearbook đọc: tên lấy dòng đầu có tên)."""
    out: dict[str, dict] = {}
    for name, mssv, ref in load_refs() if rows is None else rows:
        e = out.setdefault(mssv, {"name": "", "codes": []})
        if ref not in e["codes"]:
            e["codes"].append(ref)
        if not e["name"] and name:
            e["name"] = name
    return out


def save_refs(rows: list[tuple[str, str, str]]) -> None:
    """Ghi đè refs.csv (an toàn: ghi file tạm rồi đổi tên), lưu bản cũ vào data/refs-history (giữ 100 bản)."""
    path = refs_file()
    with _files_lock:
        if path.exists():
            hist = data_dir() / "refs-history"
            hist.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, hist / f"refs-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}.csv")
            for old in sorted(hist.glob("refs-*.csv"))[:-100]:
                old.unlink(missing_ok=True)
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        for name, mssv, ref in rows:
            writer.writerow([name, mssv, ref])
        _write_atomic(path, buf.getvalue().encode("utf-8"))


def rows_from_map(data: dict[str, dict]) -> list[tuple[str, str, str]]:
    return [(e["name"], mssv, code) for mssv, e in data.items() for code in e["codes"]]


def new_code(used: set[str]) -> str:
    while True:
        code = str(100000 + secrets.randbelow(900000))
        if code not in used:
            used.add(code)
            return code


def parse_import(text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """CSV nhập: (họ tên, MSSV, mã) — có hoặc không có dòng tiêu đề, phân cách ',' hoặc ';' hoặc tab.
    Mã trống thì để trống (dashboard sẽ tạo mã)."""
    text = text.lstrip("﻿")
    sample = text[:4096]
    delim = max((",", ";", "\t"), key=sample.count)
    rows, problems = [], []
    for i, rec in enumerate(csv.reader(io.StringIO(text), delimiter=delim), 1):
        if not any(x.strip() for x in rec):
            continue
        rec = [x.strip() for x in rec] + ["", "", ""]
        name, mssv, ref = rec[0], norm_mssv(rec[1]), re.sub(r"\s+", "", rec[2])
        if i == 1 and not MSSV_RE.fullmatch(mssv):
            continue   # dòng tiêu đề
        if not MSSV_RE.fullmatch(mssv):
            problems.append(f"Dòng {i}: MSSV '{rec[1]}' không hợp lệ")
            continue
        if ref and not re.fullmatch(r"[0-9]{6}", ref):
            problems.append(f"Dòng {i}: mã '{rec[2]}' của {mssv} không phải 6 chữ số")
            continue
        rows.append((name, mssv, ref))
    return rows, problems


# ---------- Thống kê ----------

def _iso(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value[:16].replace(" ", "T")
    return value.isoformat(timespec="minutes")


def photo_summary() -> dict[str, dict]:
    """MSSV -> {photos, last_upload}."""
    with engine().connect() as conn:
        rows = conn.execute(select(photos.c.mssv, func.count(), func.max(photos.c.created_at))
                            .group_by(photos.c.mssv)).all()
    return {r[0]: {"photos": r[1], "last_upload": _iso(r[2])} for r in rows}


def activity_summary() -> tuple[dict, dict]:
    """(MSSV -> lần tra cứu thành công cuối, MSSV -> {downloads, last_download})."""
    with engine().connect() as conn:
        looks = conn.execute(select(access_log.c.mssv, func.count(), func.max(access_log.c.ts))
                             .where(access_log.c.ok == 1, access_log.c.mssv.is_not(None))
                             .group_by(access_log.c.mssv)).all()
        dls = conn.execute(select(download_log.c.mssv, func.count(), func.max(download_log.c.ts))
                           .group_by(download_log.c.mssv)).all()
    return ({r[0]: {"lookups": r[1], "last_lookup": _iso(r[2])} for r in looks},
            {r[0]: {"downloads": r[1], "last_download": _iso(r[2])} for r in dls})


_disk = {"at": 0.0, "bytes": 0, "files": 0}


def disk_usage() -> dict:
    """Dung lượng thư mục ảnh gốc (tính lại tối đa 1 phút/lần)."""
    import time
    if time.time() - _disk["at"] > 60:
        total = files = 0
        root = photo_dir()
        if root.is_dir():
            for f in root.rglob("*"):
                if f.is_file():
                    total += f.stat().st_size
                    files += 1
        _disk.update(at=time.time(), bytes=total, files=files)
    return {"bytes": _disk["bytes"], "files": _disk["files"]}


def window_counts() -> dict:
    since = datetime.now() - timedelta(hours=24)
    with engine().connect() as conn:
        def one(stmt):
            return conn.execute(stmt).scalar() or 0
        return {
            "lookups24h": one(select(func.count()).select_from(access_log).where(access_log.c.ts >= since)),
            "lookupsOk24h": one(select(func.count()).select_from(access_log)
                                .where(access_log.c.ts >= since, access_log.c.ok == 1)),
            "downloads": one(select(func.count()).select_from(download_log)),
            "downloads24h": one(select(func.count()).select_from(download_log).where(download_log.c.ts >= since)),
            "surveyTickets": one(select(func.count()).select_from(survey_tickets)),
            "surveyDone": one(select(func.count()).select_from(survey_tickets)
                              .where(survey_tickets.c.done_at.is_not(None))),
            "trash": one(select(func.count()).select_from(photo_trash)),
        }


def recent_activity(mssv: str = "", limit: int = 200) -> dict:
    with engine().connect() as conn:
        a = select(access_log).order_by(access_log.c.id.desc()).limit(limit)
        d = select(download_log).order_by(download_log.c.id.desc()).limit(limit)
        if mssv:
            a, d = a.where(access_log.c.mssv == mssv), d.where(download_log.c.mssv == mssv)
        look = conn.execute(a).mappings().all()
        dl = conn.execute(d).mappings().all()
    return {"lookups": [{"at": _iso(r["ts"]), "mssv": r["mssv"], "ip": r["ip"], "ok": bool(r["ok"])} for r in look],
            "downloads": [{"at": _iso(r["ts"]), "mssv": r["mssv"], "photo_id": r["photo_id"], "kind": r["kind"],
                           "ip": r["ip"]} for r in dl]}


def photos_of(mssv: str) -> list[dict]:
    with engine().connect() as conn:
        rows = conn.execute(select(photos).where(photos.c.mssv == mssv).order_by(photos.c.id)).mappings().all()
    out = []
    for r in rows:
        path = original_path(r["mssv"], r["file_name"])
        exists = path.exists()
        out.append({"id": r["id"], "name": r["file_name"], "created_at": _iso(r["created_at"]),
                    "size": path.stat().st_size if exists else 0, "missing": not exists})
    return out


def search_photos(q: str = "", page: int = 1, size: int = 48) -> dict:
    """Tất cả ảnh, mới nhất trước; q lọc theo MSSV hoặc tên file."""
    stmt = select(photos)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(photos.c.mssv.like(like) | photos.c.file_name.like(like))
    with engine().connect() as conn:
        total = conn.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0
        rows = conn.execute(stmt.order_by(photos.c.id.desc()).offset((page - 1) * size).limit(size)).mappings().all()
    return {"total": total, "page": page, "pages": max(1, -(-total // size)),
            "results": [{"id": r["id"], "mssv": r["mssv"], "name": r["file_name"],
                         "created_at": _iso(r["created_at"])} for r in rows]}


def orphan_check() -> dict:
    """Đối chiếu DB với ổ đĩa: dòng có trong DB mà mất file, file có trên đĩa mà chưa có trong DB."""
    with engine().connect() as conn:
        rows = conn.execute(select(photos.c.id, photos.c.mssv, photos.c.file_name)).all()
    known = set()
    missing = []
    for pid, mssv, name in rows:
        known.add((mssv, name))
        if not (photo_dir() / mssv / name).exists():
            missing.append({"id": pid, "mssv": mssv, "name": name})
    extra = []
    if photo_dir().is_dir():
        for folder in photo_dir().iterdir():
            if folder.is_dir():
                for f in folder.iterdir():
                    if f.is_file() and f.suffix.lower() in EXTS and (folder.name, f.name) not in known:
                        extra.append({"mssv": folder.name, "name": f.name, "size": f.stat().st_size})
    return {"missing": missing[:500], "extra": extra[:500], "missing_total": len(missing), "extra_total": len(extra)}


def register_extra(mssv: str, name: str) -> dict:
    """Ghi vào DB một file đã có sẵn trên đĩa nhưng chưa có trong danh sách ảnh."""
    mssv = check_mssv(mssv)
    path = original_path(mssv, name)
    if not path.exists():
        raise YbError("Không còn file này trên ổ đĩa.")
    check_image(path.read_bytes())
    with _files_lock, engine().begin() as conn:
        if conn.execute(select(photos.c.id).where(photos.c.mssv == mssv, photos.c.file_name == path.name)).first():
            raise YbError("Ảnh này đã có trong danh sách.")
        pid = conn.execute(insert(photos).values(mssv=mssv, file_name=path.name)).inserted_primary_key[0]
    return {"id": pid, "mssv": mssv, "name": path.name}


def forget_missing(photo_id: int) -> None:
    """Bỏ khỏi DB một ảnh mà file đã mất trên đĩa (không còn gì để đưa vào thùng rác)."""
    with _files_lock, engine().begin() as conn:
        row = _row(conn, photo_id)
        if original_path(row["mssv"], row["file_name"]).exists():
            raise YbError("File ảnh vẫn còn, hãy dùng Xoá (vào thùng rác).")
        conn.execute(delete(photos).where(photos.c.id == photo_id))
        clear_cache(photo_id)


# ---------- Khối "Ảnh buổi lễ" và phiếu khảo sát ----------
# Cài đặt nằm ở YB_DIR/data/grad-settings.json; yearbook (src/grad.js) đọc lại khi file đổi.
#   open: hiện khối Ảnh buổi lễ (không có khoá thì yearbook dùng GRAD_OPEN trong .env)
#   required: bắt buộc nộp phiếu trước khi tìm ảnh (mặc định có)
#   accepting: còn nhận phiếu mới / sửa phiếu (mặc định có; tắt thì người đã nộp vẫn xem được ảnh)

GRAD_DEFAULTS = {"open": None, "required": True, "accepting": True}
SURVEY_COLS = ["mssv", "ho_ten", "email", "phone", "viec_lam", "khu_vuc", "linh_vuc", "kenh", "kenh_truong",
               "don_vi", "ly_do", "hoc_tiep", "ho_tro", "gop_y"]
SURVEY_LABELS = ["MSSV", "Họ và tên", "Email", "Số điện thoại", "Tình hình việc làm", "Khu vực làm việc",
                 "Lĩnh vực", "Kênh tìm việc", "Kênh của Trường", "Đơn vị công tác", "Lý do chưa có việc",
                 "Hình thức học tiếp", "Mong muốn Nhà trường hỗ trợ", "Góp ý"]


def grad_settings_file() -> Path:
    return data_dir() / "grad-settings.json"


def grad_settings() -> dict:
    import json
    out = dict(GRAD_DEFAULTS)
    try:
        raw = json.loads(grad_settings_file().read_text("utf-8"))
    except (OSError, ValueError):
        raw = {}
    for key in GRAD_DEFAULTS:
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    out["updated_at"], out["updated_by"] = raw.get("updated_at"), raw.get("updated_by")
    return out


def save_grad_settings(changes: dict, by: str) -> dict:
    import json
    with _files_lock:
        cur = grad_settings()
        data = {k: cur[k] for k in GRAD_DEFAULTS if cur[k] is not None}
        data.update({k: bool(v) for k, v in changes.items() if k in GRAD_DEFAULTS and v is not None})
        data["updated_at"], data["updated_by"] = datetime.now().isoformat(timespec="seconds"), by
        path = grad_settings_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(path)
    return grad_settings()


def _survey_filter(stmt, q: str = "", viec_lam: str = ""):
    if viec_lam == "co":
        stmt = stmt.where(survey_responses.c.viec_lam == "Đã có việc làm")
    elif viec_lam == "chua":
        stmt = stmt.where(survey_responses.c.viec_lam == "Chưa có việc làm")
    text = q.strip()
    if text:
        like = f"%{text}%"
        conds = [survey_responses.c.ho_ten.like(like), survey_responses.c.email.like(like),
                 survey_responses.c.phone.like(like)]
        if norm_mssv(text):
            conds.append(survey_responses.c.mssv.like(f"%{norm_mssv(text)}%"))
        stmt = stmt.where(or_(*conds))
    return stmt


def survey_rows(q: str = "", viec_lam: str = "") -> list[dict]:
    stmt = _survey_filter(select(survey_responses), q, viec_lam).order_by(survey_responses.c.updated_at.desc())
    with engine().connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    return [{**{c: r[c] for c in SURVEY_COLS}, "created_at": _iso(r["created_at"]),
             "updated_at": _iso(r["updated_at"])} for r in rows]


def survey_stats() -> dict:
    """Thống kê câu trả lời (không có thông tin cá nhân)."""
    from collections import Counter
    with engine().connect() as conn:
        rows = conn.execute(select(survey_responses.c.mssv, survey_responses.c.viec_lam, survey_responses.c.khu_vuc,
                                   survey_responses.c.linh_vuc, survey_responses.c.kenh,
                                   survey_responses.c.kenh_truong, survey_responses.c.ly_do,
                                   survey_responses.c.hoc_tiep, survey_responses.c.ho_tro,
                                   survey_responses.c.created_at)).mappings().all()
        tickets = conn.execute(select(func.count()).select_from(survey_tickets)).scalar() or 0
        done = conn.execute(select(func.count()).select_from(survey_tickets)
                            .where(survey_tickets.c.done_at.is_not(None))).scalar() or 0

    def count(key, split=False):
        c = Counter()
        for r in rows:
            v = r[key]
            if not v:
                continue
            for part in (v.split(" | ") if split else [v]):
                c["Khác" if part.startswith("Khác: ") else part] += 1
        return [{"label": k, "n": n} for k, n in c.most_common()]

    days = Counter(str(r["created_at"])[:10] for r in rows if r["created_at"])
    refs = refs_map()
    return {
        "total": len(rows), "students": len(refs), "inList": sum(1 for r in rows if r["mssv"] in refs),
        "tickets": tickets, "ticketsDone": done,
        "byDay": [{"day": d, "n": n} for d, n in sorted(days.items())],
        "charts": {"viec_lam": count("viec_lam"), "khu_vuc": count("khu_vuc"), "linh_vuc": count("linh_vuc"),
                   "kenh": count("kenh"), "kenh_truong": count("kenh_truong"), "ly_do": count("ly_do"),
                   "hoc_tiep": count("hoc_tiep"), "ho_tro": count("ho_tro", split=True)},
    }


def survey_get(mssv: str) -> dict | None:
    with engine().connect() as conn:
        r = conn.execute(select(survey_responses).where(survey_responses.c.mssv == norm_mssv(mssv))).mappings().first()
    if not r:
        return None
    return {**{c: r[c] for c in SURVEY_COLS}, "created_at": _iso(r["created_at"]),
            "updated_at": _iso(r["updated_at"])}


def survey_delete(mssv: str, reset_ticket: bool) -> bool:
    """Xoá phiếu của một MSSV. reset_ticket: trình duyệt đã nộp phiếu này phải làm lại mới tìm được ảnh."""
    mssv = norm_mssv(mssv)
    with engine().begin() as conn:
        ticket = conn.execute(select(survey_responses.c.ticket).where(survey_responses.c.mssv == mssv)).scalar()
        if ticket is None:
            return False
        conn.execute(delete(survey_responses).where(survey_responses.c.mssv == mssv))
        if reset_ticket:
            conn.execute(update(survey_tickets).where(survey_tickets.c.id == ticket).values(done_at=None))
    return True
