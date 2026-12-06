"""Tự định vị chỗ ghi chữ khi nạp mẫu chứng nhận (đợt chứng nhận, app/certbatch.py).

Thứ tự thử:
1. Mã giữ chỗ trong lớp chữ của PDF: {Họ tên}, {{don_vi}}, «Họ tên», <<Họ tên>>. Mỗi mã thành một dòng chữ đặt đúng
   chỗ đó (vị trí đường chân chữ, cỡ chữ thật sau phép biến đổi, màu, font gần nhất có trên máy chủ), rồi mã bị xoá
   khỏi PDF: khối chữ chỉ có mã thì xoá cả khối; khối có cả chữ khác thì chỉ bỏ phần mã (đặt lại nội dung khối).
2. Dòng chấm / gạch dưới trong lớp chữ ("..........", "______"): ghi tên lên đúng dòng đó và xoá dòng chấm.
3. Câu dẫn ("Chứng nhận", "Certificate", "trao tặng", "presented to"...): ghi tên vào khoảng trống ngay bên dưới
   (có đường kẻ ngang trong khoảng đó thì đặt lên đường kẻ).
4. Đường kẻ ngang dài ở giữa trang.
5. Không có lớp chữ (PDF đã chuyển chữ thành hình, hoặc mẫu PNG/JPG): tìm dải trống rộng nhất ở giữa trang trên ảnh.
Người dùng luôn kéo chỉnh lại được trên trang chỉnh; kết quả kèm ghi chú cách đã định vị.
Mọi lời gọi PDFium nằm trong certgen._pdfium_lock (PDFium không an toàn đa luồng).
"""
from __future__ import annotations

import ctypes
import io
import math
import re
import unicodedata

import numpy as np
from PIL import Image

from . import certgen
from .certgen import CertError

TOKEN = re.compile(r"\{\{?\s*([^{}\r\n]{1,40}?)\s*\}\}?|«\s*([^«»\r\n]{1,40}?)\s*»|<<\s*([^<>\r\n]{1,40}?)\s*>>")
DOTS = re.compile(r"[._…·]{6,}(?:[ \t]*[._…·]{2,})*|_{4,}")
ANCHOR = re.compile(r"chứng nhận|giấy khen|trao tặng|tặng|khen tặng|xin chúc mừng|certif|awarded|presented|"
                    r"this is to|congratulat|recogni[sz]e|in honou?r", re.I)
NAME_KEYS = {"ho_ten", "ho_va_ten", "ten", "name", "full_name", "fullname", "ten_nguoi_nhan", "ho_ten_nguoi_nhan",
             "recipient", "recipient_name", "nguoi_nhan", "ho_ten_hoc_vien", "hoc_vien", "dai_bieu", "ten_dai_bieu"}
EMAIL_KEYS = {"email", "e_mail", "mail", "dia_chi_email", "thu_dien_tu", "gmail"}

# Tên font trong PDF (đã bỏ tiền tố subset "ABCDEF+") -> họ font có sẵn (khoá trong certgen, không có hậu tố -b/-i)
FONT_HINTS = [
    ("playfair", "playfair"), ("garamond", "ebgaramond"), ("cormorant", "cormorant"), ("greatvibes", "greatvibes"),
    ("great vibes", "greatvibes"), ("imperial", "imperial"), ("corinthia", "corinthia"), ("dancing", "dancing"),
    ("times", "times"), ("georgia", "georgia"), ("palatino", "pala"), ("cambria", "cambria"),
    ("constantia", "constantia"), ("libertine", "libertine"), ("calibri", "calibri"), ("segoe", "segoe"),
    ("tahoma", "tahoma"), ("verdana", "verdana"), ("bahnschrift", "bahnschrift"), ("arial", "arial"),
    ("helvetica", "arial"), ("roboto", "arial"), ("montserrat", "arial"), ("opensans", "arial"),
    ("open sans", "arial"), ("inter", "arial"), ("lato", "arial"), ("serif", "times"),
]


def column_key(label: str) -> str:
    """Tên cột / mã giữ chỗ -> khoá không dấu (vd. "Họ và tên" -> "ho_ten", "Đơn vị" -> "don_vi")."""
    text = unicodedata.normalize("NFD", (label or "").strip().lower()).replace("đ", "d").replace("Đ", "d")
    text = "".join(c for c in text if not unicodedata.category(c).startswith("M"))
    key = re.sub(r"[^a-z0-9]+", "_", text).strip("_")[:32] or "cot"
    if key in NAME_KEYS:
        return "ho_ten"
    if key in EMAIL_KEYS:
        return "email"
    return key if not key[0].isdigit() else f"c_{key}"[:32]


def guess_font(pdf_name: str, bold: bool, italic: bool) -> str:
    keys = {f["key"] for f in certgen.list_fonts()}
    name = re.sub(r"^[A-Z]{6}\+", "", pdf_name or "").lower()
    bold = bold or bool(re.search(r"bold|black|heavy|semibold|demi", name))
    italic = italic or bool(re.search(r"italic|oblique", name))
    for hint, family in FONT_HINTS:
        if hint in name or hint.replace(" ", "") in name.replace("-", "").replace(" ", ""):
            for cand in ([f"{family}-bi"] if bold and italic else []) + ([f"{family}-b"] if bold else []) + \
                    ([f"{family}-i"] if italic else []) + [family]:
                if cand in keys:
                    return cand
    return certgen.DEFAULT_FONT if certgen.DEFAULT_FONT in keys else next(iter(sorted(keys)), certgen.DEFAULT_FONT)


def _mid_y(font: str, baseline: float, size: float) -> float:
    """Đường giữa (theo certgen._layout) từ đường chân chữ, cùng đơn vị."""
    try:
        ascent, descent = certgen._ref(certgen.font_path(font)).getmetrics()
    except CertError:
        ascent, descent = 800, 200
    return baseline - (ascent - descent) / 2000 * size


def _field(key: str, label: str, x: float, y: float, size: float, font: str, color: str, align: str,
           max_width: float) -> dict:
    return {**certgen.DEFAULT_FIELD, "id": key, "key": key, "label": label, "text": "{" + key + "}",
            "x": round(min(max(x, 0), 1), 4), "y": round(min(max(y, 0), 1), 4),
            "size": round(min(max(size, 0.008), 0.3), 4), "font": font, "color": color, "align": align,
            "max_width": round(min(max(max_width, 0.08), 1), 3), "prefix": "", "suffix": ""}


def _center_width(cx: float) -> float:
    return min(2 * min(cx, 1 - cx) - 0.04, 0.86)


# ---------- PDF có lớp chữ ----------

def _wtext(obj, textpage, raw) -> str:
    n = raw.FPDFTextObj_GetText(obj, textpage, None, 0)
    if n <= 2:
        return ""
    buf = ctypes.create_string_buffer(n)
    raw.FPDFTextObj_GetText(obj, textpage, ctypes.cast(buf, ctypes.POINTER(raw.FPDF_WCHAR)), n)
    return buf.raw.decode("utf-16-le", "ignore").split("\0", 1)[0]


def _scale(obj, raw) -> float:
    m = raw.FS_MATRIX()
    if not raw.FPDFPageObj_GetMatrix(obj, m):
        return 1.0
    return math.sqrt(abs(m.a * m.d - m.b * m.c)) or 1.0


def _pdf_info(data: bytes):
    """Đọc trang 1: ký tự (chữ, khung, gốc, cỡ thật, font, màu, khối chữ) và đường kẻ ngang. Không sửa file."""
    pdfium, raw = certgen._pdfium()
    pdf = certgen._open_pdf(data)
    try:
        page = pdf[0]
        if page.get_rotation() % 360:
            return None
        left, bottom, width, height = certgen._page_box(page)
        index = {}   # khối chữ -> vị trí trong danh sách đối tượng của trang (để tìm lại khi mở file lần nữa)
        for k in range(raw.FPDFPage_CountObjects(page.raw)):
            index[ctypes.cast(raw.FPDFPage_GetObject(page.raw, k), ctypes.c_void_p).value] = k
        tp = page.get_textpage()
        try:
            chars = []
            objs: dict[int, dict] = {}
            for i in range(tp.count_chars()):
                code = raw.FPDFText_GetUnicode(tp.raw, i)
                ch = chr(code) if 0 < code < 0x110000 else " "
                obj = raw.FPDFText_GetTextObject(tp.raw, i)
                ptr = ctypes.cast(obj, ctypes.c_void_p).value if obj else None
                item = {"ch": ch, "obj": ptr}
                if ptr and not ch.isspace():
                    l, b, r, t = tp.get_charbox(i)
                    ox, oy = ctypes.c_double(), ctypes.c_double()
                    raw.FPDFText_GetCharOrigin(tp.raw, i, ox, oy)
                    if ptr not in objs:
                        n = raw.FPDFText_GetFontInfo(tp.raw, i, None, 0, None)
                        name = ctypes.create_string_buffer(max(n, 1))
                        flags = ctypes.c_int()
                        raw.FPDFText_GetFontInfo(tp.raw, i, name, n, flags)
                        rgba = [ctypes.c_uint() for _ in range(4)]
                        ok = raw.FPDFText_GetFillColor(tp.raw, i, *rgba)
                        objs[ptr] = {"text": _wtext(obj, tp.raw, raw), "scale": _scale(obj, raw),
                                     "font": name.value.decode("latin-1", "ignore"),
                                     "italic": bool(flags.value & 64),
                                     "bold": raw.FPDFText_GetFontWeight(tp.raw, i) >= 600,
                                     "color": "#%02X%02X%02X" % tuple(c.value for c in rgba[:3]) if ok else "#1F2A44",
                                     "index": index.get(ptr)}
                    item.update(box=(l, b, r, t), origin=(ox.value, oy.value),
                                size=raw.FPDFText_GetFontSize(tp.raw, i) * objs[ptr]["scale"])
                chars.append(item)
        finally:
            tp.close()
        lines = []
        for k in range(raw.FPDFPage_CountObjects(page.raw)):
            obj = raw.FPDFPage_GetObject(page.raw, k)
            if raw.FPDFPageObj_GetType(obj) != raw.FPDF_PAGEOBJ_PATH:
                continue
            l, b, r, t = (ctypes.c_float() for _ in range(4))
            if raw.FPDFPageObj_GetBounds(obj, l, b, r, t):
                lines.append((l.value, b.value, r.value, t.value))
        return {"left": left, "bottom": bottom, "width": width, "height": height, "chars": chars, "objs": objs,
                "paths": lines}
    finally:
        pdf.close()


def _span(info, start: int, end: int) -> dict | None:
    """Khung, đường chân chữ, cỡ chữ của các ký tự [start, end) theo tỉ lệ trang (y tính từ mép trên)."""
    cs = [c for c in info["chars"][start:end] if "box" in c]
    if not cs:
        return None
    W, H, L, B = info["width"], info["height"], info["left"], info["bottom"]
    l = min(c["box"][0] for c in cs)
    r = max(c["box"][2] for c in cs)
    t = max(c["box"][3] for c in cs)
    size = max(c["size"] for c in cs)
    base = sum(c["origin"][1] for c in cs) / len(cs)
    obj = info["objs"].get(cs[0]["obj"], {})
    return {"x0": (l - L) / W, "x1": (r - L) / W, "top": (B + H - t) / H, "base": (B + H - base) / H,
            "size": size / H, "obj": cs[0]["obj"], "objs": {c["obj"] for c in cs}, "font_name": obj.get("font", ""),
            "bold": obj.get("bold", False), "italic": obj.get("italic", False), "color": obj.get("color", "#1F2A44")}


def _text_lines(info) -> list[dict]:
    """Các khối chữ (mỗi khối chữ PDF một dòng) theo thứ tự từ trên xuống."""
    groups: dict[int, list[int]] = {}
    for i, c in enumerate(info["chars"]):
        if "box" in c:
            groups.setdefault(c["obj"], []).append(i)
    out = []
    for ptr, idx in groups.items():
        s = _span(info, idx[0], idx[-1] + 1)
        s["text"] = info["objs"][ptr]["text"]
        s["bottom"] = max((info["bottom"] + info["height"] - c["box"][1]) / info["height"]
                          for c in (info["chars"][i] for i in idx))
        out.append(s)
    return sorted(out, key=lambda s: s["top"])


def _strip_tokens(data: bytes, removals: dict) -> tuple[bytes, list[str]]:
    """Bỏ các đoạn (mã giữ chỗ, dòng chấm) khỏi khối chữ của trang 1 (khoá: vị trí đối tượng trên trang): khối chỉ còn
    khoảng trắng thì xoá khối, còn chữ khác thì đặt lại nội dung khối. Trả về (PDF mới, cảnh báo)."""
    _, raw = certgen._pdfium()
    pdf = certgen._open_pdf(data)
    warnings = []
    try:
        page = pdf[0]
        tp = page.get_textpage()
        try:
            texts = {k: _wtext(raw.FPDFPage_GetObject(page.raw, k), tp.raw, raw) for k in removals if k is not None}
        finally:
            tp.close()
        if None in removals:
            warnings.append("Có mã giữ chỗ nằm trong nhóm đối tượng của PDF nên không xoá được: hãy xoá mã trong "
                            "file thiết kế.")
        for k in sorted(texts, reverse=True):   # xoá từ cuối lên để vị trí các đối tượng trước không đổi
            obj, text = raw.FPDFPage_GetObject(page.raw, k), texts[k]
            rest = text
            for part in removals[k]:
                rest = rest.replace(part, " ", 1)
            rest = " ".join(rest.split())
            if not rest:
                if raw.FPDFPage_RemoveObject(page.raw, obj):
                    raw.FPDFPageObj_Destroy(obj)
                else:
                    warnings.append(f"Không xoá được “{text.strip()}” khỏi PDF: hãy xoá chữ này trong file thiết kế.")
            else:
                wide = ctypes.create_string_buffer((rest + "\0").encode("utf-16-le"))
                if not raw.FPDFText_SetText(obj, ctypes.cast(wide, raw.FPDF_WIDESTRING)):
                    warnings.append(f"Không bỏ được mã khỏi dòng “{text.strip()}”: hãy tách mã thành một ô chữ riêng "
                                    "trong file thiết kế.")
        if not raw.FPDFPage_GenerateContent(page.raw):
            raise CertError("Không ghi lại được PDF mẫu sau khi xoá mã giữ chỗ.")
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue(), warnings
    finally:
        pdf.close()


def _check_removed(data: bytes, parts: list[str]) -> bool:
    """Sau khi xoá: lớp chữ của trang 1 không còn các mã đó (font subset không có đủ ký tự thì đặt lại chữ có thể hỏng)."""
    _, raw = certgen._pdfium()
    pdf = certgen._open_pdf(data)
    try:
        tp = pdf[0].get_textpage()
        try:
            text = tp.get_text_range()
        finally:
            tp.close()
    finally:
        pdf.close()
    return not any(p.strip() and p in text for p in parts)


def _from_pdf(data: bytes, info) -> dict | None:
    text = "".join(c["ch"] for c in info["chars"])
    fields, removals, notes = [], {}, []
    seen = set()
    # 1. Mã giữ chỗ
    for m in TOKEN.finditer(text):
        label = next(g for g in m.groups() if g is not None).strip()
        span = _span(info, m.start(), m.end())
        if not span:
            continue
        key = column_key(label)
        if key in seen:
            continue
        seen.add(key)
        for ptr in span["objs"]:
            removals.setdefault(info["objs"][ptr]["index"], []).append(m.group(0))
        obj_text = info["objs"].get(span["obj"], {}).get("text", "")
        before = obj_text.split(m.group(0), 1)[0].strip() if m.group(0) in obj_text else ""
        font = guess_font(span["font_name"], span["bold"], span["italic"])
        y = _mid_y(font, span["base"], span["size"])
        if before:   # "Đơn vị: {don_vi}": giữ chữ dẫn, ghi giá trị ngay sau, căn trái
            fields.append(_field(key, label, span["x0"], y, span["size"], font, span["color"], "left", 0.97 - span["x0"]))
        else:
            cx = (span["x0"] + span["x1"]) / 2
            fields.append(_field(key, label, cx, y, span["size"], font, span["color"], "center", _center_width(cx)))
    if fields:
        notes.append(f"Đã tìm thấy {len(fields)} mã giữ chỗ trong PDF: " +
                     ", ".join("{" + f["label"] + "}" for f in fields) + ". Mã đã được xoá khỏi mẫu.")
        return {"fields": fields, "removals": removals, "method": "placeholder", "notes": notes}
    lines = _text_lines(info)
    body = sorted(s["size"] for s in lines) or [0.02]
    name_size = min(max(body[len(body) // 2] * 2.2, 0.04), 0.075)
    # 2. Dòng chấm / gạch dưới
    for m in DOTS.finditer(text):
        span = _span(info, m.start(), m.end())
        if not span or span["x1"] - span["x0"] < 0.12:
            continue
        removals.setdefault(info["objs"][span["obj"]]["index"], []).append(m.group(0))
        font = guess_font("", False, False)
        size = min(name_size, max(span["size"] * 2, 0.03))
        y = _mid_y(font, span["base"], size)
        obj_text = info["objs"].get(span["obj"], {}).get("text", "")
        if obj_text.strip().startswith(m.group(0).strip()[:3]):
            cx = (span["x0"] + span["x1"]) / 2
            field = _field("ho_ten", "Họ tên", cx, y, size, font, span["color"], "center", span["x1"] - span["x0"])
        else:
            field = _field("ho_ten", "Họ tên", span["x0"], y, size, font, span["color"], "left", span["x1"] - span["x0"])
        notes.append("Không có mã giữ chỗ: tên được ghi lên dòng chấm / gạch dưới đầu tiên (dòng chấm đã được xoá).")
        return {"fields": [field], "removals": removals, "method": "dots", "notes": notes}
    # 3. Câu dẫn: khoảng trống ngay bên dưới
    paths = [(l, b, r, t) for l, b, r, t in info["paths"]]
    W, H, L, B = info["width"], info["height"], info["left"], info["bottom"]
    hlines = [((l - L) / W, (r - L) / W, (B + H - t) / H) for l, b, r, t in paths
              if (t - b) <= max(4, H * 0.006) and (r - l) >= W * 0.18 and (r - l) <= W * 0.95]
    for idx, line in enumerate(lines):
        if not ANCHOR.search(line["text"]) or line["top"] > 0.7:
            continue
        nxt = next((s for s in lines[idx + 1:] if s["top"] > line["bottom"] + 0.01), None)
        lower = nxt["top"] if nxt else min(line["bottom"] + 0.25, 0.92)
        gap = lower - line["bottom"]
        if gap < 0.06:
            continue
        rule = next((h for h in hlines if line["bottom"] < h[2] < lower), None)
        font = guess_font("", False, False)
        size = min(name_size, gap * 0.55)
        cx = (rule[0] + rule[1]) / 2 if rule else 0.5
        y = rule[2] - size * 0.55 if rule else line["bottom"] + gap / 2
        notes.append(f"Không có mã giữ chỗ: tên được đặt vào khoảng trống dưới dòng “{line['text'].strip()[:60]}”.")
        return {"fields": [_field("ho_ten", "Họ tên", cx, y, size, font, line["color"], "center", _center_width(cx))],
                "removals": {}, "method": "anchor", "notes": notes}
    # 4. Đường kẻ ngang ở giữa trang
    mids = sorted((h for h in hlines if 0.25 < h[2] < 0.85), key=lambda h: abs(h[2] - 0.5))
    if mids:
        x0, x1, y_line = mids[0]
        font = guess_font("", False, False)
        notes.append("Không có mã giữ chỗ: tên được đặt lên đường kẻ ngang ở giữa trang.")
        return {"fields": [_field("ho_ten", "Họ tên", (x0 + x1) / 2, y_line - name_size * 0.55, name_size, font,
                                  "#1F2A44", "center", x1 - x0)], "removals": {}, "method": "line", "notes": notes}
    return None


# ---------- Ảnh (hoặc PDF không có lớp chữ): dải trống rộng nhất ----------

def _from_image(img: Image.Image) -> dict:
    gray = img.convert("L")
    if gray.width > 700:
        gray = gray.resize((700, max(1, round(gray.height * 700 / gray.width))))
    a = np.asarray(gray, dtype=np.int16)
    h, w = a.shape
    band = a[:, int(w * 0.2):int(w * 0.8)]
    edges = (np.abs(np.diff(band, axis=1))[:-1, :] > 28) | (np.abs(np.diff(band, axis=0))[:, :-1] > 28)
    ink = edges.mean(axis=1)
    ink = np.convolve(ink, np.ones(3) / 3, mode="same")
    blank = ink < 0.004
    best, start = (0, 0), None
    lo, hi = int(h * 0.28), int(h * 0.82)
    for y in range(lo, hi + 1):
        if y < hi and blank[y]:
            start = y if start is None else start
        elif start is not None:
            if y - start > best[1] - best[0]:
                best = (start, y)
            start = None
    font = guess_font("", False, False)
    if best[1] - best[0] >= h * 0.05:
        gap = (best[1] - best[0]) / h
        size = min(0.075, max(0.035, gap * 0.55))
        y = (best[0] + best[1]) / 2 / h
        return {"fields": [_field("ho_ten", "Họ tên", 0.5, y, size, font, "#1F2A44", "center", 0.8)],
                "removals": {}, "method": "blank",
                "notes": ["Mẫu không có lớp chữ để đọc: tên được đặt vào dải trống rộng nhất ở giữa trang. "
                          "Mẹo: ghi {Họ tên} vào chỗ cần điền trong file PDF để máy đặt chính xác."]}
    return {"fields": [_field("ho_ten", "Họ tên", 0.5, 0.5, 0.06, font, "#1F2A44", "center", 0.8)],
            "removals": {}, "method": "none",
            "notes": ["Không tự tìm được chỗ ghi tên: đã đặt giữa trang, hãy kéo tới đúng chỗ. "
                      "Mẹo: ghi {Họ tên} vào chỗ cần điền trong file PDF để máy đặt chính xác."]}


def locate(stored: bytes, kind: str) -> tuple[bytes, dict]:
    """Tìm chỗ ghi chữ trên mẫu đã qua certgen.prepare_template. Trả về (mẫu sau khi xoá mã giữ chỗ, kết quả:
    fields, method, notes, warnings)."""
    if kind == "image":
        with Image.open(io.BytesIO(stored)) as img:
            found = _from_image(img)
        found["warnings"] = []
        return stored, found
    with certgen._pdfium_lock:
        info = _pdf_info(stored)
        found = _from_pdf(stored, info) if info else None
        warnings = []
        if found and found["removals"]:
            cleaned, warnings = _strip_tokens(stored, found["removals"])
            parts = [p for v in found["removals"].values() for p in v]
            if _check_removed(cleaned, parts):
                stored = cleaned
            else:
                warnings.append("Không xoá sạch được mã giữ chỗ khỏi PDF (font nhúng thiếu ký tự): hãy xoá mã "
                                "trong file thiết kế rồi tải lại, hoặc đặt chữ trùng đúng chỗ mã.")
        if not found:
            image = certgen._pdf_image(stored, 72 * 700 / max(info["width"], 1) if info else 100)
    if not found:
        found = _from_image(image)
    found.pop("removals", None)
    found["warnings"] = warnings
    if info is None:
        found["notes"].insert(0, "Trang PDF bị xoay nên không đọc được lớp chữ.")
    return stored, found
