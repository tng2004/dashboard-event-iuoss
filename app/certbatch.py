"""Đợt chứng nhận (workshop, hội thảo, sự kiện khác): không gắn với VĐV hay số BIB.

- Mỗi đợt (bảng `cert_batches`) có một mẫu (PNG/JPG/PDF) và các dòng chữ tuỳ ý: mỗi dòng là một đoạn chữ có thể chứa
  trường {cot} lấy từ danh sách người nhận (vd. "{ho_ten}", "Đơn vị: {don_vi}") hoặc chữ cố định. Vẽ chữ dùng chung
  lõi với e-certificate của giải chạy (certgen.render / preview: font, hiệu ứng, PDF vector, ảnh tối thiểu 4K).
- Nạp mẫu thì tự định vị chỗ ghi chữ (app/certlocate.py): mã giữ chỗ {Họ tên} trong PDF, dòng chấm, câu dẫn, đường kẻ,
  dải trống; mã giữ chỗ mới thì tự thêm cột.
- Người nhận (bảng `cert_recipients`) nhập từ CSV / Excel (.xlsx) với cột tuỳ ý, hoặc thêm tay. Cột "ho_ten" luôn có.
- File: CERT_DIR/_batches/<id>/ (mẫu trong templates/, chứng nhận <token>.<đuôi>, ảnh xem _thumbs/ như certgen).
- Tạo hàng loạt và gửi email chạy nền bằng một luồng trong tiến trình web, mỗi lúc một việc, trạng thái trong RAM.
- Phát hành: tải ZIP, gửi email (SMTP chung mailer.smtp_config), trang tra cứu công khai /chung-nhan/<slug>
  (bằng email hoặc mã tra cứu). Link xem/tải dùng `cert_token` ngẫu nhiên làm chìa khoá (như chứng nhận VĐV).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import secrets
import shutil
import smtplib
import tempfile
import threading
import time
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote
from xml.etree import ElementTree

from PIL import Image
from sqlalchemy import delete, func, or_, select

from . import certgen, certlocate, certmail
from . import db as database
from .certgen import CertError
from .config import settings
from .db import CertBatch, CertRecipient
from .mailer import _connect, smtp_config

log = logging.getLogger("album.certbatch")

MAX_FIELDS = 20
MAX_COLUMNS = 40
MAX_ROWS = 20000
BUILTIN = {"ma": "Mã tra cứu", "ten_dot": "Tên đợt / sự kiện"}
MAIL_EXTRA = {"link": "Link trang tra cứu chứng nhận", "link_tai": "Link tải thẳng file chứng nhận"}
LOOKUPS = {"email": "Email", "code": "Mã tra cứu", "any": "Email hoặc mã tra cứu"}
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # bỏ 0/O, 1/I dễ nhầm
DEFAULT_COLUMNS = [{"key": "ho_ten", "label": "Họ tên"}, {"key": "email", "label": "Email"}]
SAMPLE = {"ho_ten": "Nguyễn Thị Thanh Hương", "email": "huong@example.com", "ma": "K7M2Q9XA"}
DEFAULT_MAIL = {
    "subject": "[{ten_dot}] Chứng nhận của {ho_ten}",
    "body": "Chào {ho_ten},\n\nCảm ơn bạn đã tham gia {ten_dot}. Chứng nhận của bạn được gửi kèm trong email này.\n\n"
            "Bạn cũng có thể xem và tải lại bất cứ lúc nào tại: {link}\n(mã tra cứu: {ma})\n\nTrân trọng,\nBan Tổ chức",
    "attach": True, "no_reply": True, "no_reply_to": "",
}
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_FIELD_ID = re.compile(r"^[a-z0-9_]{1,40}$")
_PLACE = re.compile(r"\{([a-z][a-z0-9_]{0,31})\}")


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _loads(text: str | None, default):
    try:
        value = json.loads(text) if text else default
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def folder_key(batch_id: int) -> str:
    """Thư mục của đợt, tương đối với CERT_DIR (dùng chung certgen.thumbnail / drop_thumbs)."""
    return f"_batches/{batch_id}"


def folder(batch_id: int) -> Path:
    return settings.cert_dir / "_batches" / str(batch_id)


def template_dir(batch_id: int) -> Path:
    return folder(batch_id) / "templates"


# ---------- Đợt ----------

def slugify(text: str) -> str:
    return certlocate.column_key(text).replace("_", "-")[:48] or "dot"


def columns_of(batch: CertBatch) -> list[dict]:
    cols = [c for c in _loads(batch.columns, []) if isinstance(c, dict) and _KEY.match(str(c.get("key", "")))]
    if not any(c["key"] == "ho_ten" for c in cols):
        cols.insert(0, dict(DEFAULT_COLUMNS[0]))
    return cols


def config_of(batch: CertBatch) -> dict | None:
    conf = _loads(batch.config, {})
    return conf if conf.get("template") else None


def mail_of(batch: CertBatch) -> dict:
    return {**DEFAULT_MAIL, **_loads(batch.mail, {})}


def get(batch_id: int) -> CertBatch:
    with database.SessionLocal() as db:
        batch = db.get(CertBatch, batch_id)
        if batch is None:
            raise CertError("Không tìm thấy đợt chứng nhận.")
        db.expunge(batch)
    return batch


def counts(batch_ids: list[int] | None = None) -> dict[int, dict]:
    query = select(CertRecipient.batch_id, func.count(), func.count(CertRecipient.cert_file),
                   func.count(CertRecipient.mailed_at)).group_by(CertRecipient.batch_id)
    if batch_ids is not None:
        query = query.where(CertRecipient.batch_id.in_(batch_ids))
    with database.SessionLocal() as db:
        rows = db.execute(query).all()
    return {b: {"recipients": n, "made": m, "mailed": s} for b, n, m, s in rows}


def batch_json(batch: CertBatch, stats: dict | None = None) -> dict:
    conf = config_of(batch)
    return {"id": batch.id, "slug": batch.slug, "name": batch.name, "description": batch.description or "",
            "is_public": batch.is_public, "lookup": batch.lookup, "columns": columns_of(batch),
            "has_template": bool(conf), "template_name": conf.get("name") if conf else None,
            "created_by": batch.created_by, "created_at": batch.created_at.isoformat(timespec="minutes") if batch.created_at else None,
            "updated_at": batch.updated_at.isoformat(timespec="minutes") if batch.updated_at else None,
            **(stats or {"recipients": 0, "made": 0, "mailed": 0})}


def list_batches() -> list[dict]:
    with database.SessionLocal() as db:
        batches = db.scalars(select(CertBatch).order_by(CertBatch.id.desc())).all()
    stats = counts()
    return [batch_json(b, stats.get(b.id)) for b in batches]


def create(name: str, description: str, username: str, copy_from: int | None = None) -> CertBatch:
    name = " ".join((name or "").split())[:200]
    if not name:
        raise CertError("Hãy đặt tên cho đợt chứng nhận.")
    source = get(copy_from) if copy_from else None
    with database.SessionLocal.begin() as db:
        base = slug = slugify(name)
        n = 1
        while db.scalar(select(CertBatch.id).where(CertBatch.slug == slug)):
            n += 1
            slug = f"{base}-{n}"
        batch = CertBatch(slug=slug, name=name, description=(description or "").strip()[:2000],
                          columns=source.columns if source else json.dumps(DEFAULT_COLUMNS, ensure_ascii=False),
                          mail=source.mail if source else None, lookup=source.lookup if source else "any",
                          is_public=False, created_by=username, created_at=_now(), updated_at=_now())
        db.add(batch)
        db.flush()
        db.expunge(batch)
    if source and (conf := config_of(source)):   # nhân bản: chép cả mẫu và bố cục
        template_dir(batch.id).mkdir(parents=True, exist_ok=True)
        src = template_dir(source.id) / conf["template"]
        if src.is_file():
            shutil.copyfile(src, template_dir(batch.id) / conf["template"])
            _set(batch.id, config=json.dumps(conf, ensure_ascii=False))
    return get(batch.id)


def _set(batch_id: int, **values) -> CertBatch:
    with database.SessionLocal.begin() as db:
        batch = db.get(CertBatch, batch_id)
        if batch is None:
            raise CertError("Không tìm thấy đợt chứng nhận.")
        for k, v in values.items():
            setattr(batch, k, v)
        batch.updated_at = _now()
        db.flush()
        db.expunge(batch)
    return batch


def update(batch_id: int, name: str | None = None, description: str | None = None, is_public: bool | None = None,
           lookup: str | None = None) -> CertBatch:
    values = {}
    if name is not None:
        name = " ".join(name.split())[:200]
        if not name:
            raise CertError("Tên đợt không được để trống.")
        values["name"] = name
    if description is not None:
        values["description"] = description.strip()[:2000]
    if is_public is not None:
        values["is_public"] = is_public
    if lookup is not None:
        if lookup not in LOOKUPS:
            raise CertError("Cách tra cứu không hợp lệ.")
        values["lookup"] = lookup
    return _set(batch_id, **values)


def remove(batch_id: int) -> None:
    with _job_lock:
        if _job.get("running") and _job.get("batch_id") == batch_id:
            raise CertError("Đợt này đang tạo hoặc gửi chứng nhận: hãy dừng trước khi xoá.")
    with database.SessionLocal.begin() as db:
        db.execute(delete(CertRecipient).where(CertRecipient.batch_id == batch_id))
        db.execute(delete(CertBatch).where(CertBatch.id == batch_id))
    shutil.rmtree(folder(batch_id), ignore_errors=True)


# ---------- Cột ----------

def set_columns(batch_id: int, columns: list[dict]) -> CertBatch:
    """Đặt lại danh sách cột (đổi tên hiển thị, thêm, xoá, sắp xếp). Xoá cột không xoá dữ liệu đã nhập."""
    out, seen = [], set()
    for c in columns:
        key = str(c.get("key") or "").strip() or certlocate.column_key(str(c.get("label") or ""))
        label = " ".join(str(c.get("label") or key).split())[:80]
        if not _KEY.match(key) or key in BUILTIN or key in MAIL_EXTRA:
            raise CertError(f"Tên cột “{label}” không hợp lệ hoặc trùng trường có sẵn.")
        if key in seen:
            continue
        seen.add(key)
        out.append({"key": key, "label": label or key})
    if "ho_ten" not in seen:
        out.insert(0, dict(DEFAULT_COLUMNS[0]))
    if len(out) > MAX_COLUMNS:
        raise CertError(f"Tối đa {MAX_COLUMNS} cột.")
    return _set(batch_id, columns=json.dumps(out, ensure_ascii=False))


def _add_columns(batch: CertBatch, wanted: list[tuple[str, str]]) -> CertBatch:
    cols = columns_of(batch)
    have = {c["key"] for c in cols}
    extra = [{"key": k, "label": label} for k, label in wanted if k not in have and k not in BUILTIN and _KEY.match(k)]
    if not extra:
        return batch
    return set_columns(batch.id, cols + extra)


# ---------- Mẫu ----------

def set_template(batch_id: int, data: bytes, filename: str, relocate: bool = True) -> dict:
    """Lưu mẫu mới và tự định vị chỗ ghi chữ. Đổi mẫu mà không tìm thấy mã giữ chỗ thì giữ bố cục cũ."""
    batch = get(batch_id)
    stored, ext, info = certgen.prepare_template(data, filename)
    old = config_of(batch)
    found = {"fields": [], "method": "kept", "notes": [], "warnings": []}
    if relocate or not old:
        stored, found = certlocate.locate(stored, info["kind"])
    conf = dict(old or {})
    conf.update({"template": f"tpl-{secrets.token_hex(8)}{ext}", "name": Path(filename).name[:200], **info,
                 "updated_at": _now().isoformat()})
    conf.setdefault("output", "pdf")
    if not old or found["method"] == "placeholder" or not old.get("fields"):
        conf["fields"] = found["fields"]
    elif found["method"] != "kept":
        found["notes"].append("Đã giữ vị trí các dòng chữ của mẫu cũ (mẫu mới không có mã giữ chỗ).")
    template_dir(batch_id).mkdir(parents=True, exist_ok=True)
    (template_dir(batch_id) / conf["template"]).write_bytes(stored)
    _add_columns(batch, [(f["key"], f.get("label") or f["key"]) for f in conf["fields"]
                         if f.get("key") and f.get("text") == "{" + f["key"] + "}"])
    _set(batch_id, config=json.dumps(conf, ensure_ascii=False))
    if old and old.get("template") != conf["template"]:
        (template_dir(batch_id) / old["template"]).unlink(missing_ok=True)
    return {"config": conf, "located": found}


def delete_template(batch_id: int) -> None:
    conf = config_of(get(batch_id))
    _set(batch_id, config=None)
    if conf:
        (template_dir(batch_id) / conf["template"]).unlink(missing_ok=True)


def template_bytes(batch_id: int, conf: dict) -> bytes:
    path = template_dir(batch_id) / conf["template"]
    if not path.is_file():
        raise CertError("Không thấy file mẫu trên máy chủ: hãy tải mẫu lên lại.")
    return path.read_bytes()


def _num(v, lo: float, hi: float, default: float) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return min(max(v, lo), hi) if v == v else default


def clean_fields(fields: list[dict]) -> list[dict]:
    """Kiểm tra các dòng chữ gửi từ trang chỉnh."""
    if len(fields) > MAX_FIELDS:
        raise CertError(f"Tối đa {MAX_FIELDS} dòng chữ trên một chứng nhận.")
    out, seen = [], set()
    for f in fields:
        fid = str(f.get("id") or f.get("key") or "")
        if not _FIELD_ID.match(fid) or fid in seen:
            raise CertError("Dòng chữ có mã không hợp lệ.")
        seen.add(fid)
        text = unicodedata.normalize("NFC", str(f.get("text") or ""))[:500]
        font = str(f.get("font") or certgen.DEFAULT_FONT)
        certgen.font_path(font)
        color = str(f.get("color") or "#000000")
        clean = {
            "id": fid, "key": fid, "label": " ".join(str(f.get("label") or "").split())[:80], "text": text,
            "x": _num(f.get("x"), 0, 1, 0.5), "y": _num(f.get("y"), 0, 1, 0.5), "size": _num(f.get("size"), 0.004, 0.5, 0.05),
            "font": font, "color": color if re.fullmatch(r"#[0-9A-Fa-f]{6}", color) else "#000000",
            "align": f.get("align") if f.get("align") in ("left", "center", "right") else "center",
            "transform": f.get("transform") if f.get("transform") in ("none", "upper", "title") else "none",
            "max_width": _num(f.get("max_width"), 0.05, 1, 0.8), "spacing": _num(f.get("spacing"), -0.05, 0.5, 0),
            "effect": f.get("effect") if f.get("effect") in certgen.EFFECTS else "none",
        }
        for k in ("effect_color", "effect_color2"):
            c = str(f.get(k) or certgen.DEFAULT_FIELD[k])
            clean[k] = c if re.fullmatch(r"#[0-9A-Fa-f]{6}", c) else certgen.DEFAULT_FIELD[k]
        out.append(clean)
    return out


def save_layout(batch_id: int, fields: list[dict], output: str) -> dict:
    batch = get(batch_id)
    conf = config_of(batch)
    if not conf:
        raise CertError("Chưa có mẫu chứng nhận: hãy tải mẫu lên trước.")
    if output not in certgen.OUTPUTS:
        raise CertError("Định dạng xuất không hợp lệ.")
    conf.update(fields=clean_fields(fields), output=output, updated_at=_now().isoformat())
    _set(batch_id, config=json.dumps(conf, ensure_ascii=False))
    return conf


def unknown_fields(batch: CertBatch, conf: dict) -> list[str]:
    """Trường {x} dùng trên chứng nhận nhưng không có trong cột / trường có sẵn."""
    known = {c["key"] for c in columns_of(batch)} | set(BUILTIN)
    return sorted({m for f in conf.get("fields") or [] for m in _PLACE.findall(f.get("text", ""))} - known)


# ---------- Giá trị ghi lên chứng nhận ----------

def values_of(batch: CertBatch, r: CertRecipient) -> dict:
    data = _loads(r.data, {})
    values = {k: str(v) for k, v in data.items()}
    values.update(ho_ten=r.name or values.get("ho_ten", ""), email=r.email or values.get("email", ""),
                  ma=r.code, ten_dot=batch.name)
    return values


def sample_values(batch: CertBatch, recipient_id: int | None = None, longest: bool = False) -> dict:
    with database.SessionLocal() as db:
        r = None
        if recipient_id:
            r = db.get(CertRecipient, recipient_id)
            r = r if r and r.batch_id == batch.id else None
        elif longest:
            r = db.scalar(select(CertRecipient).where(CertRecipient.batch_id == batch.id)
                          .order_by(func.length(CertRecipient.name).desc(), CertRecipient.id).limit(1))
        else:
            r = db.scalar(select(CertRecipient).where(CertRecipient.batch_id == batch.id)
                          .order_by(CertRecipient.id).limit(1))
    if r:
        return {"values": values_of(batch, r), "recipient": r.id, "name": r.name}
    values = {c["key"]: c["label"] for c in columns_of(batch)}
    values.update(SAMPLE, ten_dot=batch.name)
    return {"values": values, "recipient": None, "name": "Dữ liệu mẫu"}


# ---------- Người nhận ----------

def _code(db, batch_id: int) -> str:
    for _ in range(20):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        if not db.scalar(select(CertRecipient.id).where(CertRecipient.batch_id == batch_id, CertRecipient.code == code)):
            return code
    raise CertError("Không tạo được mã tra cứu, hãy thử lại.")


def recipient_json(r: CertRecipient, sent: bool = True) -> dict:
    mail = "none"
    if r.mailed_at:
        mail = "sent" if r.mailed_file == r.cert_file else "old"
    return {"id": r.id, "code": r.code, "name": r.name, "email": r.email, "data": _loads(r.data, {}),
            "cert": bool(r.cert_file), "ext": (r.cert_file or "").rsplit(".", 1)[-1] if r.cert_file else None,
            "token": r.cert_token, "made_at": r.made_at.isoformat(timespec="minutes") if r.made_at else None,
            "mail": mail, "mailed_at": r.mailed_at.isoformat(timespec="minutes") if r.mailed_at else None,
            "mailed_to": r.mailed_to}


def _clean_row(batch_cols: set[str], data: dict) -> tuple[str, str, dict]:
    out = {}
    for k, v in data.items():
        k = str(k)
        if k in batch_cols or k in ("ho_ten", "email"):
            out[k] = unicodedata.normalize("NFC", " ".join(str(v if v is not None else "").split()))[:1000]
    name = out.get("ho_ten", "")[:200]
    email = out.get("email", "")[:200]
    if email and not certmail.EMAIL_RE.fullmatch(email):
        raise CertError(f"Email “{email}” không hợp lệ.")
    return name, email.lower(), out


def save_recipient(batch_id: int, data: dict, recipient_id: int | None = None) -> dict:
    batch = get(batch_id)
    cols = {c["key"] for c in columns_of(batch)}
    name, email, clean = _clean_row(cols, data)
    if not name:
        raise CertError("Họ tên không được để trống.")
    with database.SessionLocal.begin() as db:
        if recipient_id:
            r = db.get(CertRecipient, recipient_id)
            if not r or r.batch_id != batch_id:
                raise CertError("Không tìm thấy người nhận.")
            merged = {**_loads(r.data, {}), **clean}
            r.name, r.email, r.data = name, email, json.dumps(merged, ensure_ascii=False)
        else:
            if db.scalar(select(func.count()).where(CertRecipient.batch_id == batch_id)) >= MAX_ROWS:
                raise CertError(f"Mỗi đợt tối đa {MAX_ROWS} người nhận.")
            r = CertRecipient(batch_id=batch_id, code=_code(db, batch_id), name=name, email=email,
                              data=json.dumps(clean, ensure_ascii=False), created_at=_now())
            db.add(r)
        db.flush()
        out = recipient_json(r)
    return out


def delete_recipients(batch_id: int, ids: list[int]) -> int:
    with database.SessionLocal.begin() as db:
        rows = db.scalars(select(CertRecipient).where(CertRecipient.batch_id == batch_id, CertRecipient.id.in_(ids))).all()
        files = [r.cert_file for r in rows if r.cert_file]
        for r in rows:
            db.delete(r)
    for name in files:
        (folder(batch_id) / name).unlink(missing_ok=True)
        certgen.drop_thumbs(folder_key(batch_id), name)
    return len(rows)


def list_recipients(batch_id: int, q: str = "", status: str = "all", page: int = 1, size: int = 50) -> dict:
    query = select(CertRecipient).where(CertRecipient.batch_id == batch_id)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(CertRecipient.name.like(like), CertRecipient.email.like(like),
                                CertRecipient.code == q.strip().upper(), CertRecipient.data.like(like)))
    if status == "made":
        query = query.where(CertRecipient.cert_file.is_not(None))
    elif status == "missing":
        query = query.where(CertRecipient.cert_file.is_(None))
    elif status == "unsent":
        query = query.where(CertRecipient.cert_file.is_not(None), CertRecipient.email != "",
                            or_(CertRecipient.mailed_at.is_(None), CertRecipient.mailed_file != CertRecipient.cert_file))
    elif status == "sent":
        query = query.where(CertRecipient.mailed_at.is_not(None))
    elif status == "noemail":
        query = query.where(CertRecipient.email == "")
    with database.SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        rows = db.scalars(query.order_by(CertRecipient.id).offset((page - 1) * size).limit(size)).all()
        stats = db.execute(select(func.count(), func.count(CertRecipient.cert_file), func.count(CertRecipient.mailed_at),
                                  func.sum(func.length(CertRecipient.email) > 0))
                           .where(CertRecipient.batch_id == batch_id)).one()
    return {"items": [recipient_json(r) for r in rows], "total": total, "page": page,
            "pages": max(1, -(-total // size)),
            "stats": {"recipients": stats[0], "made": stats[1], "mailed": stats[2], "with_email": int(stats[3] or 0)}}


# ---------- Nhập CSV / Excel ----------

def _xlsx_rows(data: bytes) -> list[list[str]]:
    """Đọc sheet đầu tiên của file .xlsx (chỉ giá trị, không công thức) bằng thư viện chuẩn."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        wb = ElementTree.fromstring(z.read("xl/workbook.xml"))
        first = wb.find("m:sheets/m:sheet", ns)
        target = "xl/worksheets/sheet1.xml"
        if first is not None and "xl/_rels/workbook.xml.rels" in z.namelist():
            rels = ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            for rel in rels:
                if rel.get("Id") == first.get(rel_ns):
                    t = rel.get("Target", "").lstrip("/")
                    target = t if t.startswith("xl/") else "xl/" + t
        sheet = ElementTree.fromstring(z.read(target))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
        raise CertError("Không đọc được file Excel (.xlsx). Hãy lưu lại file, hoặc xuất ra CSV UTF-8.") from None
    rows = []
    for row in sheet.iter(f"{{{ns['m']}}}row"):
        cells = {}
        for c in row.findall("m:c", ns):
            ref = re.match(r"([A-Z]+)", c.get("r", "A"))
            col = 0
            for ch in ref.group(1):
                col = col * 26 + ord(ch) - 64
            kind = c.get("t")
            if kind == "inlineStr":
                value = "".join(t.text or "" for t in c.iter(f"{{{ns['m']}}}t"))
            else:
                v = c.find("m:v", ns)
                value = v.text if v is not None and v.text is not None else ""
                if kind == "s" and value.isdigit():
                    value = shared[int(value)] if int(value) < len(shared) else ""
                elif kind not in ("str", "s", "b") and re.fullmatch(r"-?\d+\.0+", value):
                    value = value.split(".")[0]
            cells[col] = value
        if cells:
            rows.append([cells.get(i, "") for i in range(1, max(cells) + 1)])
        if len(rows) > MAX_ROWS + 1:
            break
    return rows


def parse_table(data: bytes, filename: str) -> list[list[str]]:
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        rows = _xlsx_rows(data)
    elif name.endswith((".csv", ".txt", ".tsv")):
        for enc in ("utf-8-sig", "cp1258", "cp1252"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        sample = text[:4096]
        delim = max(",;\t", key=sample.count) if any(d in sample for d in ",;\t") else ","
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    else:
        raise CertError("Danh sách phải là file CSV hoặc Excel (.xlsx).")
    rows = [[str(c).strip() for c in r] for r in rows if any(str(c).strip() for c in r)]
    if len(rows) < 2:
        raise CertError("File không có dữ liệu (cần dòng tiêu đề và ít nhất một dòng người nhận).")
    if len(rows) > MAX_ROWS + 1:
        raise CertError(f"Mỗi lần nhập tối đa {MAX_ROWS} người nhận.")
    return rows


def import_table(batch_id: int, rows: list[list[str]], replace: bool = False, dry_run: bool = False) -> dict:
    """Dòng đầu là tiêu đề: mỗi cột thành một trường (tên không dấu, vd. "Đơn vị" -> {don_vi}); cột họ tên và email
    nhận ra theo tên. Người đã có (cùng email, không có email thì cùng họ tên) được cập nhật, không tạo trùng."""
    batch = get(batch_id)
    header = rows[0]
    keys, labels = [], []
    for i, label in enumerate(header):
        label = " ".join(label.split()) or f"Cột {i + 1}"
        key = certlocate.column_key(label)
        if key in BUILTIN or key in MAIL_EXTRA:
            key = f"{key}_1"
        while key in keys:
            key = f"{key}_{len(keys)}"[:32]
        keys.append(key)
        labels.append(label)
    if "ho_ten" not in keys:
        raise CertError("Không thấy cột họ tên. Đặt tiêu đề cột là “Họ tên” (hoặc “Họ và tên”, “Name”).")
    records, errors = [], []
    for n, row in enumerate(rows[1:], start=2):
        data = {k: (row[i] if i < len(row) else "") for i, k in enumerate(keys)}
        if not data.get("ho_ten", "").strip():
            errors.append(f"Dòng {n}: thiếu họ tên, bỏ qua.")
            continue
        email = data.get("email", "").strip()
        if email and not certmail.EMAIL_RE.fullmatch(email):
            errors.append(f"Dòng {n}: email “{email}” không hợp lệ, để trống email.")
            data["email"] = ""
        records.append(data)
    preview = {"columns": [{"key": k, "label": l} for k, l in zip(keys, labels)], "rows": len(records),
               "errors": errors[:50], "error_count": len(errors), "sample": records[:5]}
    if dry_run:
        return preview
    batch = _add_columns(batch, list(zip(keys, labels)))
    cols = {c["key"] for c in columns_of(batch)}
    added = updated = 0
    removed_files = []
    with database.SessionLocal.begin() as db:
        if replace:
            removed_files = [f for f in db.scalars(select(CertRecipient.cert_file).where(
                CertRecipient.batch_id == batch_id, CertRecipient.cert_file.is_not(None)))]
            db.execute(delete(CertRecipient).where(CertRecipient.batch_id == batch_id))
            existing = []
        else:
            existing = db.scalars(select(CertRecipient).where(CertRecipient.batch_id == batch_id)).all()
        by_email = {r.email: r for r in existing if r.email}
        by_name = {r.name.casefold(): r for r in existing if not r.email}
        codes = {r.code for r in existing}
        for data in records:
            name, email, clean = _clean_row(cols, data)
            r = by_email.get(email) if email else by_name.get(name.casefold())
            if r is not None:
                r.name, r.email = name, email or r.email
                r.data = json.dumps({**_loads(r.data, {}), **clean}, ensure_ascii=False)
                updated += 1
                continue
            if len(existing) + added >= MAX_ROWS:
                errors.append(f"Đã đủ {MAX_ROWS} người nhận, bỏ qua phần còn lại.")
                break
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
            while code in codes:
                code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
            codes.add(code)
            r = CertRecipient(batch_id=batch_id, code=code, name=name, email=email,
                              data=json.dumps(clean, ensure_ascii=False), created_at=_now())
            db.add(r)
            (by_email if email else by_name)[email or name.casefold()] = r
            added += 1
    for name in removed_files:
        (folder(batch_id) / name).unlink(missing_ok=True)
        certgen.drop_thumbs(folder_key(batch_id), name)
    _set(batch_id)
    return {**preview, "added": added, "updated": updated, "errors": errors[:50], "error_count": len(errors)}


def export_csv(batch_id: int, origin: str) -> str:
    batch = get(batch_id)
    cols = columns_of(batch)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c["label"] for c in cols] + ["Mã tra cứu", "Đã tạo", "Đã gửi email", "Link tải"])
    with database.SessionLocal() as db:
        for r in db.scalars(select(CertRecipient).where(CertRecipient.batch_id == batch_id).order_by(CertRecipient.id)):
            v = values_of(batch, r)
            w.writerow([v.get(c["key"], "") for c in cols] + [
                r.code, r.made_at.isoformat(sep=" ", timespec="minutes") if r.made_at else "",
                r.mailed_at.isoformat(sep=" ", timespec="minutes") if r.mailed_at else "",
                file_link(origin, r.cert_token) if r.cert_token and origin else ""])
    return "﻿" + buf.getvalue()


# ---------- Tạo chứng nhận ----------

def _write(batch_id: int, recipient_id: int, content: bytes, ext: str) -> None:
    out_dir = folder(batch_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(16)
    name = f"{token}{ext}"
    tmp = out_dir / (name + ".tmp")
    tmp.write_bytes(content)
    try:
        with database.SessionLocal.begin() as db:
            r = db.get(CertRecipient, recipient_id)
            if not r:
                tmp.unlink(missing_ok=True)
                return
            old = r.cert_file
            tmp.replace(out_dir / name)
            r.cert_file, r.cert_token, r.made_at = name, token, _now()
    except Exception:
        tmp.unlink(missing_ok=True)
        (out_dir / name).unlink(missing_ok=True)
        raise
    if old and old != name:
        (out_dir / old).unlink(missing_ok=True)
        certgen.drop_thumbs(folder_key(batch_id), old)


def generate_one(batch_id: int, recipient_id: int) -> dict:
    batch = get(batch_id)
    conf = config_of(batch)
    if not conf:
        raise CertError("Chưa có mẫu chứng nhận.")
    with database.SessionLocal() as db:
        r = db.get(CertRecipient, recipient_id)
        if not r or r.batch_id != batch_id:
            raise CertError("Không tìm thấy người nhận.")
        values = values_of(batch, r)
    _write(batch_id, recipient_id, certgen.render(conf, template_bytes(batch_id, conf), values), certgen.extension(conf))
    with database.SessionLocal() as db:
        return recipient_json(db.get(CertRecipient, recipient_id))


def pick(batch_id: int, scope: str, ids: list[int] | None = None) -> list[int]:
    query = select(CertRecipient.id).where(CertRecipient.batch_id == batch_id)
    if ids:
        query = query.where(CertRecipient.id.in_(ids))
    if scope == "missing":
        query = query.where(CertRecipient.cert_file.is_(None))
    with database.SessionLocal() as db:
        return list(db.scalars(query.order_by(CertRecipient.id)))


_job_lock = threading.Lock()
_job: dict = {}
_stop = threading.Event()


def job_status() -> dict:
    with _job_lock:
        return dict(_job, errors=list(_job.get("errors", [])))


def _start(kind: str, batch: CertBatch, username: str, ids: list[int], work) -> dict:
    if not ids:
        raise CertError("Không có người nhận nào phù hợp.")
    with _job_lock:
        if _job.get("running"):
            raise CertError("Máy chủ đang " + ("tạo" if _job["kind"] == "make" else "gửi") +
                            f" chứng nhận cho đợt “{_job['batch']}”, hãy chờ xong hoặc dừng lại.")
        _stop.clear()
        _job.clear()
        _job.update(running=True, kind=kind, batch_id=batch.id, batch=batch.name, by=username, total=len(ids), done=0,
                    skipped=0, failed=0, errors=[], stopped=False, started_at=_now().isoformat(), finished_at=None)

    def run():
        from .admin import log_action   # tránh import vòng
        try:
            work(ids)
        except Exception as exc:   # lỗi chung (SMTP, mẫu): dừng cả đợt
            log.exception("Đợt chứng nhận %s lỗi", batch.id)
            with _job_lock:
                _job["errors"].append(str(exc) or exc.__class__.__name__)
        finally:
            with _job_lock:
                _job.update(running=False, finished_at=_now().isoformat())
                j = dict(_job)
            what = "tạo" if kind == "make" else "gửi email"
            log_action(username, f"Chứng nhận: {what}", f"{batch.name}: {j['done']}/{j['total']}"
                       + (f", bỏ qua {j['skipped']}" if j["skipped"] else "") + (f", lỗi {j['failed']}" if j["failed"] else "")
                       + (" (đã dừng)" if j["stopped"] else ""))

    threading.Thread(target=run, name=f"certbatch-{kind}", daemon=True).start()
    return job_status()


def _step(ok: bool | None, label: str = "", exc: Exception | None = None) -> None:
    with _job_lock:
        if exc is not None:
            _job["failed"] += 1
            if len(_job["errors"]) < 50:
                _job["errors"].append(f"{label}: {exc}")
        else:
            _job["done" if ok else "skipped"] += 1


def start_generate(batch_id: int, username: str, scope: str = "missing", ids: list[int] | None = None) -> dict:
    batch = get(batch_id)
    conf = config_of(batch)
    if not conf:
        raise CertError("Chưa có mẫu chứng nhận.")
    data = template_bytes(batch_id, conf)
    for f in conf.get("fields") or []:
        certgen.font_path(f.get("font"))
    if not conf.get("fields"):
        raise CertError("Mẫu chưa có dòng chữ nào: hãy thêm ít nhất dòng họ tên.")

    def work(todo):
        base = None
        if conf["kind"] == "image":
            with Image.open(io.BytesIO(data)) as src:
                base, _ = certgen.hires(src.convert("RGB"), 300)   # phóng 4K một lần cho cả đợt
        ext = certgen.extension(conf)
        for rid in todo:
            if _stop.is_set():
                with _job_lock:
                    _job["stopped"] = True
                break
            label = f"#{rid}"
            try:
                with database.SessionLocal() as db:
                    r = db.get(CertRecipient, rid)
                    if r is None:
                        _step(False)
                        continue
                    label, values = r.name, values_of(batch, r)
                content = certgen.render(conf, data, values, base=base.copy() if base else None)
                _write(batch_id, rid, content, ext)
                _step(True)
            except Exception as exc:   # một người lỗi không dừng cả đợt
                _step(None, label, exc)

    return _start("make", batch, username, pick(batch_id, scope, ids), work)


def stop_job() -> None:
    _stop.set()


def remove_made(batch_id: int) -> int:
    with database.SessionLocal.begin() as db:
        rows = db.scalars(select(CertRecipient).where(CertRecipient.batch_id == batch_id,
                                                      CertRecipient.cert_file.is_not(None))).all()
        names = [r.cert_file for r in rows]
        for r in rows:
            r.cert_file = r.cert_token = r.made_at = None
    for name in names:
        (folder(batch_id) / name).unlink(missing_ok=True)
        certgen.drop_thumbs(folder_key(batch_id), name)
    return len(names)


# ---------- Xem, tải, ZIP ----------

def safe_name(text: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", text or "").strip(" .")
    return " ".join(text.split())[:80] or "chung-nhan"


def by_token(token: str) -> tuple[CertBatch, CertRecipient]:
    if not re.fullmatch(r"[\w-]{10,40}", token or ""):
        raise CertError("Không tìm thấy chứng nhận.")
    with database.SessionLocal() as db:
        r = db.scalar(select(CertRecipient).where(CertRecipient.cert_token == token))
        if not r or not r.cert_file:
            raise CertError("Không tìm thấy chứng nhận.")
        batch = db.get(CertBatch, r.batch_id)
        db.expunge_all()
    return batch, r


def file_path(batch_id: int, r: CertRecipient) -> Path:
    path = folder(batch_id) / (r.cert_file or "")
    if not r.cert_file or not path.is_file():
        raise CertError("Không thấy file chứng nhận trên máy chủ.")
    return path


def download_name(r: CertRecipient) -> str:
    return f"Chung nhan - {safe_name(r.name)}.{r.cert_file.rsplit('.', 1)[-1]}"


def thumbnail(batch_id: int, r: CertRecipient, size: str) -> Path:
    file_path(batch_id, r)
    return certgen.thumbnail(folder_key(batch_id), r.cert_file, size if size in certgen.THUMB_SIZES else "l")


def build_zip(batch_id: int, ids: list[int] | None = None) -> tuple[Path, int]:
    """File ZIP tạm (người gọi xoá sau khi gửi) gồm chứng nhận đã tạo, tên "001 - Họ tên.pdf"."""
    query = select(CertRecipient).where(CertRecipient.batch_id == batch_id, CertRecipient.cert_file.is_not(None))
    if ids:
        query = query.where(CertRecipient.id.in_(ids))
    with database.SessionLocal() as db:
        rows = db.scalars(query.order_by(CertRecipient.id)).all()
    if not rows:
        raise CertError("Chưa có chứng nhận nào được tạo.")
    tmp = tempfile.NamedTemporaryFile(prefix="chung-nhan-", suffix=".zip", delete=False)
    count = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for i, r in enumerate(rows, start=1):
            path = folder(batch_id) / r.cert_file
            if path.is_file():
                z.write(path, f"{i:03d} - {safe_name(r.name)}.{r.cert_file.rsplit('.', 1)[-1]}")
                count += 1
    tmp.close()
    return Path(tmp.name), count


# ---------- Tra cứu công khai ----------

def origin() -> str:
    return (settings.cert_public_url or settings.public_url or "").rstrip("/")


def lookup_link(base: str, slug: str) -> str:
    return f"{base}/chung-nhan/{quote(slug)}" if base else ""


def file_link(base: str, token: str | None) -> str:
    return f"{base}/api/certs/file/{token}" if base and token else ""


def public_batch(slug: str) -> CertBatch:
    with database.SessionLocal() as db:
        batch = db.scalar(select(CertBatch).where(CertBatch.slug == slug))
        if batch:
            db.expunge(batch)
    if not batch or not batch.is_public:
        raise CertError("Trang tra cứu này chưa mở hoặc không tồn tại.")
    return batch


def lookup(slug: str, q: str) -> list[dict]:
    batch = public_batch(slug)
    q = " ".join((q or "").split())
    if not q:
        raise CertError("Hãy nhập " + LOOKUPS[batch.lookup].lower() + ".")
    is_email = "@" in q
    if is_email and batch.lookup == "code":
        raise CertError("Đợt này tra cứu bằng mã tra cứu (có trong email gửi bạn).")
    if not is_email and batch.lookup == "email":
        raise CertError("Đợt này tra cứu bằng địa chỉ email đã đăng ký.")
    cond = CertRecipient.email == q.lower() if is_email else CertRecipient.code == q.upper().replace(" ", "")
    with database.SessionLocal() as db:
        rows = db.scalars(select(CertRecipient).where(CertRecipient.batch_id == batch.id, cond)
                          .order_by(CertRecipient.id).limit(20)).all()
    return [{"name": r.name, "ready": bool(r.cert_file), "token": r.cert_token if r.cert_file else None,
             "ext": r.cert_file.rsplit(".", 1)[-1] if r.cert_file else None} for r in rows]


# ---------- Email ----------

class _Fields(dict):
    def __init__(self, values: dict, allowed: list[str]):
        super().__init__(values)
        self.allowed = allowed

    def __missing__(self, key):
        raise CertError(f"Mẫu email dùng {{{key}}} nhưng không có trường này. Các trường: " +
                        ", ".join("{" + k + "}" for k in self.allowed))


def mail_fields(batch: CertBatch) -> dict:
    return {**{c["key"]: c["label"] for c in columns_of(batch)}, **BUILTIN, **MAIL_EXTRA}


def render_mail(batch: CertBatch, subject: str, body: str, values: dict) -> tuple[str, str]:
    fields = _Fields(values, list(mail_fields(batch)))
    try:
        return " ".join(subject.format_map(fields).split()), body.format_map(fields)
    except CertError:
        raise
    except (ValueError, IndexError, AttributeError) as exc:
        raise CertError("Mẫu email có dấu { } không hợp lệ. Trường viết dạng {ho_ten}; "
                        "muốn hiện dấu ngoặc nhọn thì viết {{ hoặc }}.") from exc


def mail_values(batch: CertBatch, r: CertRecipient | None) -> dict:
    base = origin()
    if r is None:
        values = {k: v for k, v in sample_values(batch)["values"].items()}
        return {**{c["key"]: values.get(c["key"], c["label"]) for c in columns_of(batch)}, **values,
                "link": lookup_link(base or "https://example.com", batch.slug),
                "link_tai": file_link(base or "https://example.com", "MAU")}
    values = values_of(batch, r)
    for c in columns_of(batch):
        values.setdefault(c["key"], "")
    return {**values, "link": lookup_link(base, batch.slug), "link_tai": file_link(base, r.cert_token)}


def save_mail(batch_id: int, tpl: dict) -> dict:
    batch = get(batch_id)
    subject, body = str(tpl.get("subject") or "").strip()[:300], str(tpl.get("body") or "")[:20000]
    if not subject or not body.strip():
        raise CertError("Tiêu đề và nội dung email không được để trống.")
    render_mail(batch, subject, body, mail_values(batch, None))
    no_reply_to = str(tpl.get("no_reply_to") or "").strip()[:200]
    if no_reply_to and not certmail.EMAIL_RE.fullmatch(no_reply_to):
        raise CertError("Địa chỉ no-reply không hợp lệ.")
    value = {"subject": subject, "body": body, "attach": bool(tpl.get("attach", True)),
             "no_reply": bool(tpl.get("no_reply", True)), "no_reply_to": no_reply_to}
    _set(batch_id, mail=json.dumps(value, ensure_ascii=False))
    return value


def _message(conf: dict, batch: CertBatch, tpl: dict, to: str, values: dict, attachment) -> object:
    subject, text = render_mail(batch, tpl["subject"], tpl["body"], values)
    return certmail.build_message(conf, SimpleNamespace(name=batch.name), to, subject, text, attachment, tpl)


def send_sample(batch_id: int, to: str, tpl: dict | None = None) -> None:
    batch = get(batch_id)
    if not certmail.EMAIL_RE.fullmatch(to or ""):
        raise CertError("Email nhận thử không hợp lệ.")
    tpl = {**mail_of(batch), **(tpl or {})}
    conf = smtp_config()
    msg = _message(conf, batch, tpl, to, mail_values(batch, None), None)
    server = _connect(conf)
    try:
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


def _send(server, conf: dict, batch: CertBatch, tpl: dict, rid: int) -> bool:
    with database.SessionLocal() as db:
        r = db.get(CertRecipient, rid)
        if not r or not r.email or not r.cert_file:
            return False
        db.expunge(r)
    attachment = (file_path(batch.id, r).read_bytes(), download_name(r)) if tpl.get("attach") else None
    server.send_message(_message(conf, batch, tpl, r.email, mail_values(batch, r), attachment))
    with database.SessionLocal.begin() as db:
        row = db.get(CertRecipient, rid)
        if row:
            row.mailed_at, row.mailed_file, row.mailed_to = _now(), r.cert_file, r.email
    return True


def send_one(batch_id: int, recipient_id: int) -> dict:
    batch = get(batch_id)
    conf = smtp_config()
    with database.SessionLocal() as db:
        r = db.get(CertRecipient, recipient_id)
        if not r or r.batch_id != batch_id:
            raise CertError("Không tìm thấy người nhận.")
        if not r.email:
            raise CertError("Người nhận chưa có email.")
        if not r.cert_file:
            raise CertError("Chưa tạo chứng nhận cho người này.")
    server = _connect(conf)
    try:
        _send(server, conf, batch, mail_of(batch), recipient_id)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass
    with database.SessionLocal() as db:
        return recipient_json(db.get(CertRecipient, recipient_id))


def pick_mail(batch_id: int, scope: str, ids: list[int] | None = None) -> list[int]:
    """scope: unsent = chưa gửi hoặc đã gửi bản cũ; all = gửi lại cho mọi người có email và chứng nhận."""
    query = select(CertRecipient.id).where(CertRecipient.batch_id == batch_id, CertRecipient.email != "",
                                           CertRecipient.cert_file.is_not(None))
    if ids:
        query = query.where(CertRecipient.id.in_(ids))
    if scope == "unsent":
        query = query.where(or_(CertRecipient.mailed_at.is_(None), CertRecipient.mailed_file != CertRecipient.cert_file))
    with database.SessionLocal() as db:
        return list(db.scalars(query.order_by(CertRecipient.id)))


def start_mail(batch_id: int, username: str, scope: str = "unsent", ids: list[int] | None = None,
               delay: float = 1.0) -> dict:
    batch = get(batch_id)
    tpl = mail_of(batch)
    render_mail(batch, tpl["subject"], tpl["body"], mail_values(batch, None))
    conf = smtp_config()
    if not (conf["host"] and conf["from"]):
        raise CertError("Chưa cấu hình máy chủ gửi email (SMTP).")

    def work(todo):
        server = _connect(conf)
        try:
            for i, rid in enumerate(todo):
                if _stop.is_set():
                    with _job_lock:
                        _job["stopped"] = True
                    break
                try:
                    _step(_send(server, conf, batch, tpl, rid))
                except smtplib.SMTPServerDisconnected:
                    server = _connect(conf)
                    try:
                        _step(_send(server, conf, batch, tpl, rid))
                    except Exception as exc:
                        _step(None, f"#{rid}", exc)
                except Exception as exc:
                    _step(None, f"#{rid}", exc)
                if delay and i + 1 < len(todo):
                    time.sleep(delay)
        finally:
            try:
                server.quit()
            except (smtplib.SMTPException, OSError):
                pass

    return _start("mail", batch, username, pick_mail(batch_id, scope, ids), work)
