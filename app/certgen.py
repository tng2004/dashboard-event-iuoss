"""E-certificate tự tạo từ mẫu: admin tải lên mẫu PNG/JPG hoặc PDF, đặt vị trí, font, cỡ, màu cho họ tên VĐV,
rồi hệ thống ghi tên từng VĐV lên mẫu (chứng nhận chỉ ghi tên; dashboard gửi một dòng "{ho_ten}").

- Cấu hình mỗi sự kiện lưu JSON ở `app_settings` khoá `cert.<event_id>` (không đổi schema).
- File mẫu ở CERT_DIR/<event_id>/templates/. Chứng nhận tạo ra nằm cùng chỗ với chứng nhận gán tay
  (CERT_DIR/<event_id>/<certificate_file>), tên bắt đầu bằng AUTO_PREFIX để phân biệt với bản gán tay.
- Toạ độ, cỡ chữ, bề rộng tối đa tính theo tỉ lệ trang (0..1), nên thay mẫu khác kích thước vẫn giữ bố cục.
  `y` là đường giữa của dòng chữ (giữa ascender và descender).
- Mẫu PDF (cần pypdfium2): xuất PDF thì chèn chữ dạng vector, nhúng font, giữ nguyên nội dung gốc; trang bị xoay
  hoặc xuất PNG/JPG thì dựng ảnh ở `dpi` rồi viết chữ bằng Pillow.
- Tạo hàng loạt chạy nền bằng một luồng trong tiến trình web, mỗi lúc một việc, trạng thái trong RAM (như mailer).
"""
from __future__ import annotations

import ctypes
import io
import json
import logging
import os
import queue
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps
from sqlalchemy import select

from . import db as database
from .config import settings
from .db import AppSetting, Runner, RunnerProfile

AUTO_PREFIX = "auto."          # "." không có trong token_urlsafe nên không trùng tên file gán tay
TEMPLATE_TYPES = {".png": "image", ".jpg": "image", ".jpeg": "image", ".pdf": "pdf"}
OUTPUTS = ("pdf", "png", "jpg")
MAX_TEMPLATE_PIXELS = 80_000_000
MAX_FIELDS = 12
PREVIEW_WIDTH = 1400
MIN_LONG_SIDE = 3840           # chứng nhận dạng ảnh luôn tối thiểu 4K (3840 px cạnh dài)

PLACEHOLDERS = {
    "ho_ten": "Họ tên", "ten_bib": "Tên trên BIB", "bib": "Số BIB", "cu_ly": "Cự ly", "doi_tuong": "Đối tượng",
}
SAMPLE = {"ho_ten": "Nguyễn Thị Thanh Hương", "ten_bib": "THANH HƯƠNG", "bib": "6001", "cu_ly": "6km",
          "doi_tuong": "Sinh viên"}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")

# Font sang trọng đi kèm dự án (app/certfonts, giấy phép SIL OFL: được nhúng PDF), đã kiểm tra đủ dấu tiếng Việt.
# (khoá, tên hiển thị, file, nhóm). Font biến thiên ([wght]) dùng độ đậm mặc định của font.
BUNDLED_DIR = Path(__file__).resolve().parent / "certfonts"
BUNDLED_FONTS = [
    ("greatvibes", "Great Vibes", "GreatVibes-Regular.ttf", "script"),
    ("imperial", "Imperial Script", "ImperialScript-Regular.ttf", "script"),
    ("corinthia-b", "Corinthia – Đậm", "Corinthia-Bold.ttf", "script"),
    ("corinthia", "Corinthia", "Corinthia-Regular.ttf", "script"),
    ("dancing", "Dancing Script", "DancingScript.ttf", "script"),
    ("playfair", "Playfair Display", "PlayfairDisplay.ttf", "serif"),
    ("playfair-i", "Playfair Display – Nghiêng", "PlayfairDisplay-Italic.ttf", "serif"),
    ("ebgaramond", "EB Garamond", "EBGaramond.ttf", "serif"),
    ("ebgaramond-i", "EB Garamond – Nghiêng", "EBGaramond-Italic.ttf", "serif"),
    ("cormorant", "Cormorant Garamond – Mảnh", "CormorantGaramond.ttf", "serif"),
    ("cormorant-i", "Cormorant Garamond – Mảnh nghiêng", "CormorantGaramond-Italic.ttf", "serif"),
]
FONT_GROUPS = {"script": "Sang trọng · chữ viết tay", "serif": "Sang trọng · chữ có chân", "system": "Cơ bản",
               "uploaded": "Font tải lên"}

# Font có sẵn trên Windows, hỗ trợ đủ tiếng Việt. (khoá, tên hiển thị, file trong C:\Windows\Fonts)
SYSTEM_FONTS = [
    ("constantia", "Constantia", "constan.ttf"), ("constantia-b", "Constantia – Đậm", "constanb.ttf"),
    ("constantia-i", "Constantia – Nghiêng", "constani.ttf"),
    ("libertine", "Linux Libertine", "LinLibertine_R_G.ttf"), ("libertine-b", "Linux Libertine – Đậm", "LinLibertine_RB_G.ttf"),
    ("libertine-i", "Linux Libertine – Nghiêng", "LinLibertine_RI_G.ttf"),
    ("times", "Times New Roman", "times.ttf"), ("times-b", "Times New Roman – Đậm", "timesbd.ttf"),
    ("times-i", "Times New Roman – Nghiêng", "timesi.ttf"), ("times-bi", "Times New Roman – Đậm nghiêng", "timesbi.ttf"),
    ("pala", "Palatino Linotype", "pala.ttf"), ("pala-b", "Palatino Linotype – Đậm", "palab.ttf"),
    ("pala-i", "Palatino Linotype – Nghiêng", "palai.ttf"), ("pala-bi", "Palatino Linotype – Đậm nghiêng", "palabi.ttf"),
    ("georgia", "Georgia", "georgia.ttf"), ("georgia-b", "Georgia – Đậm", "georgiab.ttf"),
    ("georgia-i", "Georgia – Nghiêng", "georgiai.ttf"), ("georgia-bi", "Georgia – Đậm nghiêng", "georgiaz.ttf"),
    ("cambria-b", "Cambria – Đậm", "cambriab.ttf"), ("cambria-i", "Cambria – Nghiêng", "cambriai.ttf"),
    ("arial", "Arial", "arial.ttf"), ("arial-b", "Arial – Đậm", "arialbd.ttf"),
    ("arial-i", "Arial – Nghiêng", "ariali.ttf"), ("arial-bi", "Arial – Đậm nghiêng", "arialbi.ttf"),
    ("calibri", "Calibri", "calibri.ttf"), ("calibri-b", "Calibri – Đậm", "calibrib.ttf"),
    ("segoe", "Segoe UI", "segoeui.ttf"), ("segoe-b", "Segoe UI – Đậm", "segoeuib.ttf"),
    ("segoe-l", "Segoe UI – Mảnh", "segoeuil.ttf"),
    ("tahoma", "Tahoma", "tahoma.ttf"), ("tahoma-b", "Tahoma – Đậm", "tahomabd.ttf"),
    ("verdana", "Verdana", "verdana.ttf"), ("verdana-b", "Verdana – Đậm", "verdanab.ttf"),
    ("bahnschrift", "Bahnschrift", "bahnschrift.ttf"),
    ("segoe-black", "Segoe UI – Rất đậm (Black)", "seguibl.ttf"),
    ("segoe-blacki", "Segoe UI – Rất đậm nghiêng", "seguibli.ttf"),
]
DEFAULT_FONT = "times-b"
UPLOADED = "up:"

# Thông tin ghi lên chứng nhận: mỗi loại một dòng, vị trí/kiểu chữ riêng; họ tên luôn có.
FIELD_KEYS = {"ho_ten": "Họ tên VĐV", "bib": "Số BIB", "cu_ly": "Cự ly"}
DEFAULT_FIELD = {"key": "ho_ten", "prefix": "", "suffix": "", "text": "{ho_ten}", "x": 0.5, "y": 0.5, "size": 0.06, "font": DEFAULT_FONT, "color": "#1F2A44",
                 "align": "center", "transform": "none", "max_width": 0.8,
                 "effect": "none", "effect_color": "#1800AD", "effect_color2": "#FFFFFF", "spacing": 0}

# Hiệu ứng chữ. Mỗi lớp: (lệch x, lệch y xuống dưới, màu tô, màu viền hoặc None, độ dày nét viền) tính theo cỡ chữ;
# nét viền nằm giữa đường bao chữ nên lộ ra ngoài một nửa độ dày. Vẽ từ lớp dưới lên, lớp cuối là chữ chính.
# Sửa ở đây thì sửa cả CERT_EFFECTS trong admin.js.
EFFECTS = {"none": "Không", "outline": "Viền", "shadow": "Bóng đổ", "sticker": "Nổi (viền + bóng)"}
_INNER, _OUTER, _DX, _DY = 0.055, 0.05, 0.035, 0.075


def effect_layers(field: dict) -> list[tuple[float, float, str, str | None, float]]:
    color = field.get("color") or "#000000"
    c1 = field.get("effect_color") or DEFAULT_FIELD["effect_color"]
    c2 = field.get("effect_color2") or DEFAULT_FIELD["effect_color2"]
    effect = field.get("effect") or "none"
    if effect == "outline":
        return [(0, 0, c1, c1, 2 * _INNER), (0, 0, color, None, 0)]
    if effect == "shadow":
        return [(_DX, _DY, c1, None, 0), (0, 0, color, None, 0)]
    if effect == "sticker":
        both = 2 * (_INNER + _OUTER)
        return [(_DX, _DY, c1, c1, both), (0, 0, c2, c2, both), (0, 0, c1, c1, 2 * _INNER), (0, 0, color, None, 0)]
    return [(0, 0, color, None, 0)]

_pdfium_lock = threading.Lock()   # PDFium không an toàn đa luồng: xem trước và luồng tạo hàng loạt dùng chung khoá


class CertError(ValueError):
    """Lỗi hiển thị thẳng cho người dùng."""


# ---------- PDF ----------

def pdf_supported() -> bool:
    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        return False
    return True


def _pdfium():
    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as raw
    except ImportError:
        raise CertError("Máy chủ chưa cài thư viện đọc PDF (pypdfium2). Cài bằng: "
                        ".venv\\Scripts\\python.exe -m pip install -r requirements.txt, hoặc dùng mẫu PNG/JPG.") from None
    return pdfium, raw


def _open_pdf(data: bytes):
    pdfium, _ = _pdfium()
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        raise CertError("Không đọc được file PDF (hỏng hoặc có mật khẩu). Hãy xuất lại PDF không đặt mật khẩu.") from None


def _page_box(page) -> tuple[float, float, float, float]:
    """(left, bottom, width, height) của vùng hiển thị (CropBox, không có thì MediaBox), đơn vị point."""
    left, bottom, right, top = page.get_cropbox()
    return left, bottom, right - left, top - bottom


# ---------- Font ----------

def system_font_dir() -> Path:
    return Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


def font_dir() -> Path:
    return settings.cert_dir / "_fonts"


def list_fonts() -> list[dict]:
    fonts = [{"key": k, "name": label, "uploaded": False, "group": group}
             for k, label, file, group in BUNDLED_FONTS if (BUNDLED_DIR / file).is_file()]
    fonts += [{"key": k, "name": label, "uploaded": False, "group": "system"}
              for k, label, file in SYSTEM_FONTS if (system_font_dir() / file).is_file()]
    if font_dir().is_dir():
        for path in sorted(font_dir().glob("*.ttf")):
            fonts.append({"key": UPLOADED + path.name, "name": path.stem + " (tải lên)", "uploaded": True, "group": "uploaded"})
    return fonts


def font_path(key: str | None) -> Path:
    key = key or DEFAULT_FONT
    if key.startswith(UPLOADED):
        name = key[len(UPLOADED):]
        path = font_dir() / name
        if re.fullmatch(r"[\w.-]{1,80}\.ttf", name) and path.is_file():
            return path
    else:
        for k, _, file, _group in BUNDLED_FONTS:
            if k == key and (BUNDLED_DIR / file).is_file():
                return BUNDLED_DIR / file
        for k, _, file in SYSTEM_FONTS:
            if k == key and (system_font_dir() / file).is_file():
                return system_font_dir() / file
    raise CertError(f"Không tìm thấy font \"{key}\" trên máy chủ. Hãy chọn font khác.")


@lru_cache(maxsize=64)
def _ref_font(path: str, mtime: float) -> ImageFont.FreeTypeFont:
    """Font cỡ 1000 để đo bề rộng/độ cao chính xác rồi nhân tỉ lệ (dùng chung cho Pillow và PDF)."""
    return ImageFont.truetype(path, 1000)


def _ref(path: Path) -> ImageFont.FreeTypeFont:
    return _ref_font(str(path), path.stat().st_mtime)


@lru_cache(maxsize=64)
def _font_sample(path: str, mtime: float) -> bytes:
    """Ảnh PNG nền trong (cao 72 px) ghi một tên mẫu bằng font này, cho bảng chọn font trên dashboard."""
    font = ImageFont.truetype(path, 40)
    text = "Nguyễn Thị Thanh Hương"
    left, top, right, bottom = font.getbbox(text, anchor="ls")
    img = Image.new("LA", (int(right - left) + 16, 72), (0, 0))
    ImageDraw.Draw(img).text((8 - left, 50), text, font=font, fill=(31, 255), anchor="ls")
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def font_sample(key: str) -> bytes:
    path = font_path(key)
    return _font_sample(str(path), path.stat().st_mtime)


def font_file(key: str) -> tuple[bytes, int, int]:
    """File font (cho trang chỉnh vẽ chữ xem trước ngay trên trình duyệt) và ascent/descent ở cỡ 1000,
    đúng số đo máy chủ dùng để đặt đường chân chữ (_layout)."""
    path = font_path(key)
    ascent, descent = _ref(path).getmetrics()
    return path.read_bytes(), ascent, descent


def background(conf: dict, data: bytes) -> bytes:
    """Ảnh nền của mẫu (chưa có chữ) để trang chỉnh vẽ chữ lên trên."""
    return preview({**conf, "fields": []}, data, {})


def save_font(data: bytes, filename: str) -> dict:
    stem = re.sub(r"[^\w-]+", "-", Path(filename or "font").stem, flags=re.ASCII).strip("-")[:60] or "font"
    if Path(filename or "").suffix.lower() != ".ttf":
        raise CertError("Chỉ nhận font TrueType (.ttf).")
    try:
        ImageFont.truetype(io.BytesIO(data), 40).getlength("Nguyễn Đặng Hương")
    except OSError:
        raise CertError("File font không hợp lệ.") from None
    font_dir().mkdir(parents=True, exist_ok=True)
    path = font_dir() / f"{stem}.ttf"
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    _ref_font.cache_clear()
    return {"key": UPLOADED + path.name, "name": path.stem + " (tải lên)", "uploaded": True, "group": "uploaded"}


def delete_font(name: str) -> bool:
    if not re.fullmatch(r"[\w.-]{1,80}\.ttf", name):
        return False
    path = font_dir() / name
    if not path.is_file():
        return False
    path.unlink()
    _ref_font.cache_clear()
    return True


# ---------- Cấu hình ----------

def _key(event_id: int) -> str:
    return f"cert.{event_id}"


def template_dir(event_id: int) -> Path:
    return settings.cert_dir / str(event_id) / "templates"


def load_config(event_id: int) -> dict | None:
    with database.SessionLocal() as db:
        row = db.get(AppSetting, _key(event_id))
    if not row or not row.value:
        return None
    try:
        conf = json.loads(row.value)
    except ValueError:
        return None
    return _normalize_fields(conf) if isinstance(conf, dict) and conf.get("template") else None


def _store(event_id: int, conf: dict | None) -> None:
    with database.SessionLocal.begin() as db:
        if conf is None:
            row = db.get(AppSetting, _key(event_id))
            if row:
                db.delete(row)
        else:
            db.merge(AppSetting(key=_key(event_id), value=json.dumps(conf, ensure_ascii=False)))


def prepare_template(data: bytes, filename: str) -> tuple[bytes, str, dict]:
    """Kiểm tra file mẫu. Trả về (nội dung lưu, đuôi file, thông tin: kind, width, height, pages, source_dpi).
    Ảnh được chuyển thành PNG nền trắng (bỏ EXIF xoay); PDF giữ nguyên."""
    suffix = Path(filename or "").suffix.lower()
    kind = TEMPLATE_TYPES.get(suffix)
    if not kind:
        raise CertError("Mẫu chứng nhận phải là file PNG, JPG hoặc PDF.")
    if not data:
        raise CertError("File mẫu rỗng.")
    pages = 1
    if kind == "image":
        try:
            with Image.open(io.BytesIO(data)) as img:
                if img.width * img.height > MAX_TEMPLATE_PIXELS:
                    raise CertError("Ảnh mẫu quá lớn (tối đa 80 megapixel).")
                img = ImageOps.exif_transpose(img)
                img.load()
                if img.mode in ("RGBA", "LA", "P"):
                    rgba = img.convert("RGBA")
                    img = Image.new("RGB", rgba.size, "white")
                    img.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    img = img.convert("RGB")
                dpi = img.info.get("dpi") if isinstance(img.info.get("dpi"), tuple) else None
                width, height = img.size
                buf = io.BytesIO()
                img.save(buf, "PNG", compress_level=6)
        except (OSError, Image.DecompressionBombError, SyntaxError):
            raise CertError("Không đọc được ảnh mẫu.") from None
        stored, ext = buf.getvalue(), ".png"
        # Ảnh không ghi DPI: coi như 300 DPI để PDF xuất ra có khổ giấy hợp lý (A4 300 DPI = 3508×2480 px)
        source_dpi = round(dpi[0]) if dpi and 50 <= dpi[0] <= 1200 else 300
    else:
        with _pdfium_lock:
            pdf = _open_pdf(data)
            try:
                pages = len(pdf)
                if not pages:
                    raise CertError("File PDF không có trang nào.")
                _, _, width, height = _page_box(pdf[0])
            finally:
                pdf.close()
        stored, ext, source_dpi = data, ".pdf", 72
    return stored, ext, {"kind": kind, "width": round(width, 2), "height": round(height, 2), "pages": pages,
                         "source_dpi": source_dpi}


def set_template(event_id: int, data: bytes, filename: str) -> dict:
    """Lưu mẫu mới (thay mẫu cũ). Giữ bố cục đã chỉnh nếu có."""
    stored, ext, info = prepare_template(data, filename)
    old = load_config(event_id)
    conf = dict(old or {})
    conf.update({
        "template": f"tpl-{secrets.token_hex(8)}{ext}", "name": Path(filename).name[:200], **info,
        "updated_at": datetime.now().replace(microsecond=0).isoformat(),
    })
    conf.setdefault("output", "pdf")
    conf.setdefault("dpi", 200)
    conf.setdefault("fields", [dict(DEFAULT_FIELD)])
    folder = template_dir(event_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / conf["template"]).write_bytes(stored)
    _store(event_id, conf)
    if old and old.get("template") != conf["template"]:
        (folder / old["template"]).unlink(missing_ok=True)
    return conf


def field_from(key: str, prefix: str = "", suffix: str = "", **style) -> dict:
    """Dòng chữ của một loại thông tin; dấu { } trong chữ thêm bị bỏ để không thành trường."""
    if key not in FIELD_KEYS:
        raise CertError(f"Không có loại thông tin '{key}'.")
    clean = lambda t: (t or "").replace("{", "").replace("}", "")
    prefix, suffix = clean(prefix), clean(suffix)
    return {**style, "key": key, "prefix": prefix, "suffix": suffix, "text": f"{prefix}{{{key}}}{suffix}"}


def _normalize_fields(conf: dict) -> dict:
    """Cấu hình cũ (chỉ có dòng họ tên, không có "key") vẫn dùng được."""
    for f in conf.get("fields") or []:
        if "key" not in f:
            f.update(key="ho_ten", prefix="", suffix="", text="{ho_ten}")
    return conf


def save_layout(event_id: int, fields: list[dict], output: str, dpi: int) -> dict:
    conf = load_config(event_id)
    if not conf:
        raise CertError("Chưa có mẫu chứng nhận: hãy tải mẫu lên trước.")
    for f in fields:
        font_path(f.get("font"))
    conf.update({"fields": fields, "output": output, "dpi": dpi,
                 "updated_at": datetime.now().replace(microsecond=0).isoformat()})
    _store(event_id, conf)
    return conf


def delete_template(event_id: int) -> bool:
    conf = load_config(event_id)
    if not conf:
        return False
    _store(event_id, None)
    (template_dir(event_id) / conf["template"]).unlink(missing_ok=True)
    return True


def template_bytes(event_id: int, conf: dict) -> bytes:
    path = template_dir(event_id) / conf["template"]
    if not path.is_file():
        raise CertError("Không thấy file mẫu trên máy chủ: hãy tải mẫu lên lại.")
    return path.read_bytes()


# ---------- Dựng chữ ----------

def runner_values(runner: Runner, profile: RunnerProfile | None) -> dict:
    return {"ho_ten": runner.full_name or "", "ten_bib": runner.bib_name or "", "bib": runner.bib or "",
            "cu_ly": runner.distance or "", "doi_tuong": (profile.category if profile else "") or ""}


def field_text(field: dict, values: dict) -> str:
    text = _PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), field.get("text", ""))
    text = unicodedata.normalize("NFC", " ".join(text.split()))
    mode = field.get("transform")
    if mode == "upper":
        text = text.upper()
    elif mode == "title":
        text = " ".join(w[:1].upper() + w[1:].lower() for w in text.split(" "))
    return text


def _clusters(text: str) -> list[str]:
    """Tách chữ thành từng ký tự, dấu tiếng Việt viết rời (tổ hợp) đi liền với chữ cái đứng trước."""
    out: list[str] = []
    for ch in text:
        if out and unicodedata.category(ch).startswith("M"):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def glyph_runs(field: dict, text: str, path: Path, size: float) -> list[tuple[str, float]]:
    """Các đoạn chữ cần vẽ và độ lệch x của mỗi đoạn. Không giãn chữ: cả dòng một đoạn (giữ kerning của font).
    Có giãn: từng ký tự đặt tại bề rộng phần chữ đứng trước + i × khoảng giãn (giống runsFor trong admin.js)."""
    spacing = float(field.get("spacing") or 0)
    if not spacing:
        return [(text, 0.0)]
    ref = _ref(path)
    parts = _clusters(text)
    out, before = [], ""
    for i, part in enumerate(parts):
        out.append((part, ref.getlength(before) / 1000 * size + i * spacing * size))
        before += part
    return out


def _layout(field: dict, text: str, width: float, height: float) -> tuple[Path, float, float, float]:
    """(font, cỡ chữ, x trái, y đường chân chữ tính từ mép trên) theo đơn vị của trang."""
    path = font_path(field.get("font"))
    ref = _ref(path)
    size = float(field["size"]) * height
    gaps = max(len(_clusters(text)) - 1, 0) * float(field.get("spacing") or 0)
    text_w = (ref.getlength(text) / 1000 + gaps) * size
    max_w = float(field.get("max_width") or 1) * width
    if text_w > max_w > 0:           # tên dài: thu nhỏ cho vừa bề rộng tối đa
        size *= max_w / text_w
        text_w = max_w
    ascent, descent = ref.getmetrics()
    baseline = float(field["y"]) * height + (ascent - descent) / 2000 * size
    shift = {"left": 0, "right": text_w}.get(field.get("align"), text_w / 2)
    return path, size, float(field["x"]) * width - shift, baseline


def _draw(img: Image.Image, fields: list[dict], values: dict) -> None:
    draw = ImageDraw.Draw(img)
    for field in fields:
        text = field_text(field, values)
        if not text:
            continue
        path, size, x, baseline = _layout(field, text, img.width, img.height)
        if size < 1:
            continue
        font = ImageFont.truetype(str(path), size)
        runs = glyph_runs(field, text, path, size)
        for dx, dy, fill, stroke, width in effect_layers(field):   # lớp ngoài cùng, rồi tới từng ký tự
            for part, off in runs:
                pos = (x + off + dx * size, baseline + dy * size)
                if stroke:
                    draw.text(pos, part, font=font, fill=ImageColor.getrgb(fill), anchor="ls",
                              stroke_width=max(1, round(width * size / 2)), stroke_fill=ImageColor.getrgb(stroke))
                else:
                    draw.text(pos, part, font=font, fill=ImageColor.getrgb(fill), anchor="ls")


def hires(img: Image.Image, dpi: float) -> tuple[Image.Image, float]:
    """Phóng ảnh mẫu lên tối thiểu 4K (giữ khổ giấy: DPI tăng theo) để tên được vẽ ở độ phân giải cao nhất."""
    long_side = max(img.size)
    if long_side >= MIN_LONG_SIDE:
        return img, dpi
    scale = MIN_LONG_SIDE / long_side
    size = (round(img.width * scale), round(img.height * scale))
    return img.resize(size, Image.LANCZOS), dpi * scale


def _encode(img: Image.Image, fmt: str, dpi: float) -> bytes:
    buf = io.BytesIO()
    dpi = round(dpi)
    if fmt == "png":
        img.save(buf, "PNG", dpi=(dpi, dpi), compress_level=6)
    elif fmt == "jpg":
        img.save(buf, "JPEG", quality=97, subsampling=0, dpi=(dpi, dpi))
    else:
        img.save(buf, "PDF", resolution=dpi, quality=97, subsampling=0)
    return buf.getvalue()


def pdf_raster_dpi(conf: dict) -> float:
    """DPI để trang PDF dựng thành ảnh đạt tối thiểu 4K."""
    return max(300.0, MIN_LONG_SIDE * 72 / max(float(conf["width"]), float(conf["height"]), 1))


def _pdf_vector(data: bytes, fields: list[dict], values: dict) -> bytes | None:
    """Chèn chữ vector vào trang 1 của mẫu PDF. Trang bị xoay thì trả None (dùng cách dựng ảnh)."""
    _, raw = _pdfium()
    pdf = _open_pdf(data)
    fonts = []
    try:
        for i in range(len(pdf) - 1, 0, -1):     # chứng nhận chỉ lấy trang đầu
            pdf.del_page(i)
        page = pdf[0]
        if page.get_rotation() % 360:
            return None
        left, bottom, width, height = _page_box(page)
        loaded = {}
        for field in fields:
            text = field_text(field, values)
            if not text:
                continue
            path, size, x, baseline = _layout(field, text, width, height)
            if size < 0.5:
                continue
            if path not in loaded:
                font_data = path.read_bytes()
                buf = (ctypes.c_uint8 * len(font_data)).from_buffer_copy(font_data)
                handle = raw.FPDFText_LoadFont(pdf.raw, buf, len(font_data), raw.FPDF_FONT_TRUETYPE, 1)
                if not handle:
                    raise CertError(f"Không nhúng được font {path.name} vào PDF. Hãy chọn font khác.")
                fonts.append(handle)
                loaded[path] = handle
            runs = [(ctypes.create_string_buffer((part + "\0").encode("utf-16-le")), off)
                    for part, off in glyph_runs(field, text, path, size)]
            for (dx, dy, fill, stroke, stroke_w), (wide, off) in (
                    (layer, run) for layer in effect_layers(field) for run in runs):
                obj = raw.FPDFPageObj_CreateTextObj(pdf.raw, loaded[path], size)
                raw.FPDFText_SetText(obj, ctypes.cast(wide, raw.FPDF_WIDESTRING))
                r, g, b = ImageColor.getrgb(fill)[:3]
                raw.FPDFPageObj_SetFillColor(obj, r, g, b, 255)
                if stroke:
                    r, g, b = ImageColor.getrgb(stroke)[:3]
                    raw.FPDFPageObj_SetStrokeColor(obj, r, g, b, 255)
                    raw.FPDFPageObj_SetStrokeWidth(obj, ctypes.c_float(stroke_w * size))
                    raw.FPDFPageObj_SetLineJoin(obj, raw.FPDF_LINEJOIN_ROUND)
                    raw.FPDFPageObj_SetLineCap(obj, raw.FPDF_LINECAP_ROUND)
                    raw.FPDFTextObj_SetTextRenderMode(obj, raw.FPDF_TEXTRENDERMODE_FILL_STROKE)
                raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, left + x + off + dx * size,
                                          bottom + height - baseline - dy * size)
                raw.FPDFPage_InsertObject(page.raw, obj)
        if not raw.FPDFPage_GenerateContent(page.raw):
            raise CertError("Không ghi được chữ vào PDF mẫu.")
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()
    finally:
        for handle in fonts:
            raw.FPDFFont_Close(handle)
        pdf.close()


def _pdf_image(data: bytes, dpi: float) -> Image.Image:
    pdf = _open_pdf(data)
    try:
        return pdf[0].render(scale=dpi / 72, rev_byteorder=False).to_pil().convert("RGB")
    finally:
        pdf.close()


def render(conf: dict, data: bytes, values: dict, fmt: str | None = None, base: Image.Image | None = None) -> bytes:
    """Chứng nhận của một VĐV theo định dạng `fmt` (mặc định theo cấu hình). `base`: ảnh mẫu đã mở sẵn."""
    fmt = fmt or conf.get("output") or "pdf"
    fields = conf.get("fields") or []
    if conf["kind"] == "image":
        dpi = float(conf.get("source_dpi") or 300)
        if base is None:
            with Image.open(io.BytesIO(data)) as src:
                base, dpi = hires(src.convert("RGB"), dpi)
        else:
            dpi = dpi * max(base.size) / max(float(conf["width"]), float(conf["height"]))
        img = base.convert("RGB")
        _draw(img, fields, values)
        return _encode(img, fmt, dpi)
    # Mẫu PDF: xuất PDF thì chữ vector (nét ở mọi cỡ in); xuất ảnh thì dựng trang ở tối thiểu 4K
    dpi = pdf_raster_dpi(conf)
    with _pdfium_lock:
        if fmt == "pdf":
            vector = _pdf_vector(data, fields, values)
            if vector is not None:
                return vector
        img = _pdf_image(data, dpi)
    _draw(img, fields, values)
    return _encode(img, fmt, dpi)


def preview(conf: dict, data: bytes, values: dict) -> bytes:
    """Ảnh PNG xem trước đúng như bản sẽ tạo (mẫu PDF xuất PDF: dựng lại chính file PDF đã chèn chữ)."""
    fields = conf.get("fields") or []
    if conf["kind"] == "image":
        with Image.open(io.BytesIO(data)) as src:
            img = src.convert("RGB")
        if img.width > PREVIEW_WIDTH:
            img = img.resize((PREVIEW_WIDTH, round(img.height * PREVIEW_WIDTH / img.width)), Image.LANCZOS)
        _draw(img, fields, values)
    else:
        scale = PREVIEW_WIDTH / max(float(conf["width"]), 1)
        with _pdfium_lock:
            vector = _pdf_vector(data, fields, values) if (conf.get("output") or "pdf") == "pdf" else None
            if vector is not None:
                img = _pdf_image(vector, scale * 72)
            else:
                img = _pdf_image(data, scale * 72)
        if vector is None:
            _draw(img, fields, values)
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=3)
    return buf.getvalue()


def extension(conf: dict) -> str:
    return "." + (conf.get("output") or "pdf")


# ---------- Ghi chứng nhận cho VĐV ----------

def is_auto(name: str | None) -> bool:
    return bool(name) and name.startswith(AUTO_PREFIX)


def _write_for(event_id: int, runner_id: int, content: bytes, ext: str, only_if_missing: bool) -> bool:
    """Thay chứng nhận của VĐV bằng `content`. only_if_missing: bỏ qua nếu trong lúc chờ đã có chứng nhận."""
    folder = settings.cert_dir / str(event_id)
    folder.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(16)
    name = f"{AUTO_PREFIX}{token}{ext}"
    tmp = folder / (name + ".tmp")
    tmp.write_bytes(content)
    old = None
    try:
        with database.SessionLocal.begin() as db:
            runner = db.get(Runner, runner_id)
            if not runner or (only_if_missing and runner.certificate_file):
                tmp.unlink(missing_ok=True)
                return False
            old = runner.certificate_file
            tmp.replace(folder / name)
            runner.certificate_token, runner.certificate_file = token, name
    except Exception:
        tmp.unlink(missing_ok=True)
        (folder / name).unlink(missing_ok=True)
        raise
    if old and old != name:
        (folder / old).unlink(missing_ok=True)
        drop_thumbs(event_id, old)
    return True


def generate_one(event_id: int, runner_id: int) -> str:
    """Tạo (lại) chứng nhận cho một VĐV theo mẫu hiện tại. Trả về tên file."""
    conf = load_config(event_id)
    if not conf:
        raise CertError("Chưa có mẫu chứng nhận.")
    data = template_bytes(event_id, conf)
    with database.SessionLocal() as db:
        runner = db.get(Runner, runner_id)
        if not runner:
            raise CertError("Không tìm thấy VĐV.")
        values = runner_values(runner, db.get(RunnerProfile, runner_id))
    _write_for(event_id, runner_id, render(conf, data, values), extension(conf), False)
    with database.SessionLocal() as db:
        return db.get(Runner, runner_id).certificate_file


def refresh_if_auto(event_id: int, runner_id: int) -> bool:
    """Sau khi sửa thông tin VĐV: chứng nhận tự tạo thì tạo lại cho đúng tên mới."""
    with database.SessionLocal() as db:
        runner = db.get(Runner, runner_id)
        if not runner or not is_auto(runner.certificate_file):
            return False
    if not load_config(event_id):
        return False
    generate_one(event_id, runner_id)
    return True


_missing: "queue.Queue[tuple[int, int]]" = queue.Queue()
_missing_lock = threading.Lock()
_missing_worker: threading.Thread | None = None


def queue_missing(event_id: int, runner_id: int) -> bool:
    """Tạo chứng nhận theo mẫu cho VĐV chưa có (vd. vừa nhận huy chương) trong một luồng nền, để quầy không phải chờ
    dựng ảnh 4K. Giữ nguyên bản đã có (gán tay hay tự tạo). Trả False nếu sự kiện chưa có mẫu."""
    global _missing_worker
    if not load_config(event_id):
        return False
    _missing.put((event_id, runner_id))
    with _missing_lock:
        if _missing_worker is None or not _missing_worker.is_alive():
            _missing_worker = threading.Thread(target=_make_missing, name="cert-missing", daemon=True)
            _missing_worker.start()
    return True


def _make_missing() -> None:
    while True:
        event_id, runner_id = _missing.get()
        try:
            conf = load_config(event_id)
            with database.SessionLocal() as db:
                runner = db.get(Runner, runner_id)
                if not conf or not runner or runner.certificate_file:
                    continue
                values = runner_values(runner, db.get(RunnerProfile, runner_id))
            content = render(conf, template_bytes(event_id, conf), values)
            _write_for(event_id, runner_id, content, extension(conf), True)
        except Exception:   # một VĐV lỗi không dừng luồng; admin vẫn tạo lại được trên dashboard
            logging.getLogger("album.certgen").exception("Không tạo được chứng nhận cho VĐV %s", runner_id)
        finally:
            _missing.task_done()


def remove_auto(event_id: int) -> int:
    """Gỡ toàn bộ chứng nhận tự tạo của sự kiện (giữ bản gán tay)."""
    names = []
    with database.SessionLocal.begin() as db:
        for runner in db.scalars(select(Runner).where(Runner.event_id == event_id,
                                                      Runner.certificate_file.like(AUTO_PREFIX + "%"))):
            names.append(runner.certificate_file)
            runner.certificate_file = runner.certificate_token = None
    folder = settings.cert_dir / str(event_id)
    for name in names:
        (folder / name).unlink(missing_ok=True)
        drop_thumbs(event_id, name)
    return len(names)


# ---------- Xem lại chứng nhận đã tạo ----------
# Ảnh JPEG dựng từ chính file chứng nhận của VĐV (PDF: trang 1), lưu đệm ở CERT_DIR/<event_id>/_thumbs/<tên file>.<cỡ>.jpg.
# Tên file chứng nhận đổi mỗi lần tạo / gán lại nên bộ đệm không bao giờ cũ; file đệm của bản cũ bị xoá cùng bản cũ.
THUMB_SIZES = {"s": 520, "l": 1800}


def _thumb_dir(event_id: int) -> Path:
    return settings.cert_dir / str(event_id) / "_thumbs"


def drop_thumbs(event_id: int, name: str | None) -> None:
    if name:
        for size in THUMB_SIZES:
            (_thumb_dir(event_id) / f"{name}.{size}.jpg").unlink(missing_ok=True)


def thumbnail(event_id: int, name: str, size: str) -> Path:
    width = THUMB_SIZES[size]
    src = settings.cert_dir / str(event_id) / name
    if not src.is_file():
        raise CertError("Không thấy file chứng nhận.")
    cache = _thumb_dir(event_id) / f"{name}.{size}.jpg"
    if cache.is_file():
        return cache
    if src.suffix.lower() == ".pdf":
        with _pdfium_lock:
            pdf = _open_pdf(src.read_bytes())
            try:
                page = pdf[0]
                img = page.render(scale=width / max(page.get_size()[0], 1)).to_pil().convert("RGB")
            finally:
                pdf.close()
    else:
        try:
            with Image.open(src) as im:
                img = ImageOps.exif_transpose(im).convert("RGB")
        except (OSError, Image.DecompressionBombError):
            raise CertError("Không đọc được file chứng nhận.") from None
        if img.width > width:
            img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(cache.name + f".{secrets.token_hex(4)}.tmp")
    img.save(tmp, "JPEG", quality=88, optimize=True)
    tmp.replace(cache)
    return cache


def stats(event_id: int) -> dict:
    with database.SessionLocal() as db:
        files = db.scalars(select(Runner.certificate_file).where(Runner.event_id == event_id)).all()
    auto = sum(1 for f in files if is_auto(f))
    manual = sum(1 for f in files if f and not is_auto(f))
    return {"runners": len(files), "auto": auto, "manual": manual, "missing": len(files) - auto - manual}


def select_runners(event_id: int, scope: str, distance: str = "", only_checked_in: bool = False,
                   bibs: list[str] | None = None) -> list[int]:
    """scope: missing = VĐV chưa có chứng nhận; auto = chưa có + tạo lại bản tự tạo (giữ bản gán tay);
    all = mọi VĐV, thay cả bản gán tay."""
    query = select(Runner.id, Runner.certificate_file).where(Runner.event_id == event_id)
    if distance:
        query = query.where(Runner.distance == distance)
    if bibs:
        query = query.where(Runner.bib.in_(bibs))
    if only_checked_in:
        query = query.join(RunnerProfile, RunnerProfile.runner_id == Runner.id).where(
            RunnerProfile.checked_in_at.is_not(None))
    with database.SessionLocal() as db:
        rows = db.execute(query.order_by(Runner.bib)).all()
    if scope == "missing":
        return [rid for rid, f in rows if not f]
    if scope == "auto":
        return [rid for rid, f in rows if not f or is_auto(f)]
    return [rid for rid, _ in rows]


# ---------- Tạo hàng loạt chạy nền ----------

_job_lock = threading.Lock()
_job: dict = {}
_stop = threading.Event()


def job_status() -> dict:
    with _job_lock:
        return dict(_job)


def start_job(event_id: int, slug: str, username: str, runner_ids: list[int], scope: str, on_done=None) -> dict:
    conf = load_config(event_id)
    if not conf:
        raise CertError("Chưa có mẫu chứng nhận.")
    data = template_bytes(event_id, conf)
    for field in conf.get("fields") or []:
        font_path(field.get("font"))
    with _job_lock:
        if _job.get("running"):
            raise CertError("Đang tạo chứng nhận, hãy chờ xong hoặc dừng lại trước.")
        _stop.clear()
        _job.clear()
        _job.update({"running": True, "event": slug, "by": username, "total": len(runner_ids), "done": 0,
                     "skipped": 0, "failed": 0, "errors": [], "stopped": False, "scope": scope,
                     "started_at": datetime.now().replace(microsecond=0).isoformat(), "finished_at": None})

    def run():
        base = None
        try:
            if conf["kind"] == "image":
                with Image.open(io.BytesIO(data)) as src:
                    base, _ = hires(src.convert("RGB"), 300)   # phóng 4K một lần cho cả đợt
            ext = extension(conf)
            for runner_id in runner_ids:
                if _stop.is_set():
                    with _job_lock:
                        _job["stopped"] = True
                    break
                bib = "?"
                try:
                    with database.SessionLocal() as db:
                        runner = db.get(Runner, runner_id)
                        if runner is None:
                            raise CertError("VĐV không còn trong danh sách")
                        bib = runner.bib
                        values = runner_values(runner, db.get(RunnerProfile, runner_id))
                    content = render(conf, data, values, base=base.copy() if base else None)
                    written = _write_for(event_id, runner_id, content, ext, scope == "missing")
                    with _job_lock:
                        _job["done" if written else "skipped"] += 1
                except Exception as exc:   # một VĐV lỗi không dừng cả đợt
                    with _job_lock:
                        _job["failed"] += 1
                        if len(_job["errors"]) < 30:
                            _job["errors"].append(f"BIB {bib}: {exc}")
                time.sleep(0)
        except Exception as exc:
            with _job_lock:
                _job["errors"].append(str(exc))
        finally:
            with _job_lock:
                _job["running"] = False
                _job["finished_at"] = datetime.now().replace(microsecond=0).isoformat()
                result = dict(_job)
            if on_done:
                try:
                    on_done(result)
                except Exception:
                    pass

    threading.Thread(target=run, name="make-certificates", daemon=True).start()
    return job_status()


def stop_job() -> None:
    _stop.set()
