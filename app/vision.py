"""Xử lý ảnh (OpenCV), khuôn mặt (YuNet tìm mặt; SFace + face_recognition trích đặc trưng) và số BIB (RapidOCR).

Module này chạy được trong tiến trình con (ProcessPoolExecutor), nên không import database.
Các thư viện nặng chỉ được nạp khi cần.
"""
import base64
import io
import re

import cv2
import numpy as np
from PIL import Image

from . import face_models
from .config import settings

cv2.setNumThreads(1)  # song song hoá bằng nhiều tiến trình, không để OpenCV tự chiếm hết CPU

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "MPO"}

# Ngưỡng phát hiện mặt của YuNet
DETECT_SCORE = 0.55
DETECT_NMS = 0.3
DETECT_TOP_K = 5000  # ảnh tập thể đông người vẫn không bị cắt bớt
# YuNet bỏ sót mặt quá to (selfie cận mặt), nên dò thêm một lượt trên ảnh thu nhỏ
DETECT_SMALL_SIDE = 640
# khung nằm lọt phần lớn trong khung tin cậy hơn là phát hiện thừa (IoU nhỏ nên NMS không bắt được)
DETECT_COVERED = 0.7

# mỗi khuôn mặt: 128 số SFace + 128 số dlib (face_recognition), float32
ENCODING_SIZE = 256

_engines = None
_fr = None
_ocr = None


class BadImage(ValueError):
    """Ảnh người dùng gửi lên không dùng được. Nội dung lỗi hiển thị cho người dùng."""


def face_lib():
    """face_recognition (dlib ResNet), nạp 1 lần cho mỗi tiến trình."""
    global _fr
    if _fr is None:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # cảnh báo pkg_resources của face_recognition_models
            import face_recognition
        _fr = face_recognition
    return _fr


def face_engines():
    """(YuNet, SFace), nạp 1 lần cho mỗi tiến trình."""
    global _engines
    if _engines is None:
        detector = cv2.FaceDetectorYN.create(str(settings.model_dir / face_models.YUNET), "", (320, 320),
                                             DETECT_SCORE, DETECT_NMS, DETECT_TOP_K)
        recognizer = cv2.FaceRecognizerSF.create(str(settings.model_dir / face_models.SFACE), "")
        _engines = detector, recognizer
    return _engines


def ocr_engine():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    return _ocr


def warm_up():
    face_engines()
    face_lib()


def decode(data: bytes, max_pixels: int | None = None) -> np.ndarray:
    """Giải mã thành ảnh BGR, đã xoay đúng theo EXIF. Kiểm tra kích thước trước khi giải mã."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt, (w, h) = probe.format, probe.size
    except Image.DecompressionBombError:
        raise BadImage("Ảnh có độ phân giải quá lớn.") from None
    except Exception:
        raise BadImage("Không đọc được ảnh. Hãy dùng ảnh JPG, PNG hoặc WEBP.") from None
    if fmt not in ALLOWED_FORMATS:
        raise BadImage("Định dạng chưa hỗ trợ. Hãy dùng ảnh JPG, PNG hoặc WEBP.")
    if max_pixels and w * h > max_pixels:
        raise BadImage("Ảnh có độ phân giải quá lớn.")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise BadImage("Ảnh bị hỏng, hãy thử ảnh khác.")
    return img


def fit(img: np.ndarray, max_side: int) -> np.ndarray:
    h, w = img.shape[:2]
    scale = max_side / max(h, w)
    if scale >= 1:
        return img
    return cv2.resize(img, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)


def to_jpeg(img: np.ndarray, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_PROGRESSIVE, 1])
    if not ok:
        raise RuntimeError("Không nén được ảnh")
    return buf.tobytes()


def detect_faces(img: np.ndarray) -> list[np.ndarray]:
    """Trả về các dòng kết quả YuNet (khung x, y, w, h, 5 điểm mốc, độ tin cậy) theo toạ độ của `img`."""
    detector, _ = face_engines()
    sizes = [img]
    if max(img.shape[:2]) > DETECT_SMALL_SIDE:
        sizes.append(fit(img, DETECT_SMALL_SIDE))
    candidates = []
    for sized in sizes:
        h, w = sized.shape[:2]
        detector.setInputSize((w, h))
        _, rows = detector.detect(sized)
        if rows is None:
            continue
        scale = np.array([img.shape[1] / w, img.shape[0] / h], np.float32)
        for row in rows:
            row = row.copy()
            row[:14] *= np.tile(scale, 7)
            candidates.append(row)
    if not candidates:
        return []
    # bỏ các khung trùng nhau giữa 2 lượt dò
    keep = cv2.dnn.NMSBoxes([r[:4].tolist() for r in candidates], [float(r[14]) for r in candidates],
                            DETECT_SCORE, DETECT_NMS)
    kept = []
    # NMSBoxes trả về theo độ tin cậy giảm dần
    for i in np.asarray(keep).reshape(-1):
        row = candidates[int(i)]
        if not any(_covered(row[:4], other[:4]) > DETECT_COVERED for other in kept):
            kept.append(row)
    return kept


def _covered(a, b) -> float:
    """Tỉ lệ diện tích phần giao so với khung nhỏ hơn. Khung mặt có dạng x, y, w, h."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return float(max(0, w) * max(0, h) / max(1.0, min(a[2] * a[3], b[2] * b[3])))


def find_faces(img: np.ndarray, limit: int | None = None):
    """Trả về [(box, encoding)], khuôn mặt lớn xếp trước. box = (top, right, bottom, left).

    encoding gồm ENCODING_SIZE số float32: 128 số SFace (chuẩn hoá độ dài 1, so bằng cosine)
    rồi 128 số dlib của face_recognition (so bằng khoảng cách Euclid). Khung mặt lấy từ YuNet cho cả hai.
    """
    rows = sorted(detect_faces(img), key=lambda r: r[2] * r[3], reverse=True)
    if limit:
        rows = rows[:limit]
    if not rows:
        return []
    _, recognizer = face_engines()
    h, w = img.shape[:2]
    boxes, sface = [], []
    for row in rows:
        x, y, fw, fh = (float(v) for v in row[:4])
        boxes.append((max(0, round(y)), min(w, round(x + fw)), min(h, round(y + fh)), max(0, round(x))))
        # alignCrop xoay thẳng đầu, đưa mắt, mũi, miệng về vị trí chuẩn trước khi trích đặc trưng
        feature = recognizer.feature(recognizer.alignCrop(img, row.reshape(1, -1)))
        vector = np.array(feature, dtype=np.float32).reshape(-1)
        sface.append(vector / np.linalg.norm(vector))
    rgb = np.ascontiguousarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    dlib = face_lib().face_encodings(rgb, known_face_locations=boxes)
    return [(box, np.concatenate([s, np.asarray(d, np.float32)])) for box, s, d in zip(boxes, sface, dlib)]


def face_crop(img: np.ndarray, box, size: int = 160) -> str:
    top, right, bottom, left = box
    pad = int((bottom - top) * 0.35)
    h, w = img.shape[:2]
    crop = img[max(0, top - pad):min(h, bottom + pad), max(0, left - pad):min(w, right + pad)]
    return "data:image/jpeg;base64," + base64.b64encode(to_jpeg(fit(crop, size), 85)).decode()


def normalize_bib(text: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", text.upper())


_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _one_edit(a: str, b: str) -> bool:
    """a và b khác nhau đúng một ký tự (thay, thêm hoặc bớt một ký tự)."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def snap_bib(number: str, known) -> str:
    """Đối chiếu số BIB OCR đọc được với danh sách BIB đã đăng ký, cho ra BIB đúng hoặc gần đúng.
    Lần lượt thử, dừng ở bước đầu tiên khớp ĐÚNG MỘT BIB (nhiều BIB cùng khớp thì không đoán):
    1. sai/thiếu/thừa ký tự đầu: "130120", "U30120", "30120" -> "I30120" (chữ I hay bị đọc thành số 1);
    2. BIB bị che phần đầu, chỉ thấy phần đuôi (ít nhất 4 chữ số): "0231" -> "I60231";
    3. sai một ký tự ở chỗ khác (số dài ít nhất 5 ký tự): "150150" -> "I30150".
    Không có danh sách hoặc không chắc thì giữ nguyên số đọc được."""
    if not known or not number or number in known:
        return number
    rest = number[1:]
    candidates = {c + rest for c in _LETTERS} | ({c + number for c in _LETTERS} if number.isdigit() else set())
    if rest:
        candidates.add(rest)
    hits = candidates & known
    if not hits and number.isdigit() and len(number) >= 4:
        hits = {k for k in known if k.endswith(number)}
    if not hits and len(number) >= 5:
        # chữ cái đầu hay bị đọc thành số (I -> 1): so như thể ký tự đầu là chữ
        shapes = {number} | ({c + rest for c in _LETTERS} if number[0].isdigit() and len(number) >= 6 else set())
        hits = {k for k in known if any(_one_edit(x, k) for x in shapes)}
        if len(hits) != 1:
            return number
    return hits.pop() if len(hits) == 1 else number


def snap_bibs(found, known) -> list:
    """snap_bib cho kết quả find_bibs [(số, độ tin cậy)]: gộp trùng sau khi sửa, giữ độ tin cậy cao nhất.
    Có danh sách BIB đã đăng ký thì chỉ giữ số khớp đúng một BIB trong đó (bỏ chữ khác trong ảnh như "2026" và
    số đọc thiếu không xác định được như "1303"), để số BIB gắn với ảnh có độ chính xác cao."""
    merged: dict[str, float] = {}
    for number, score in found:
        number = snap_bib(number, known)
        if known and number not in known:
            continue
        merged[number] = max(merged.get(number, 0.0), score)
    return sorted(merged.items(), key=lambda kv: -kv[1])


def find_bibs(img: np.ndarray, pattern: str, min_score: float = 0.6):
    """Đọc số BIB: trả về [(số, độ tin cậy)], không trùng lặp."""
    result, _ = ocr_engine()(img)
    regex = re.compile(pattern)
    found: dict[str, float] = {}
    for _box, text, score in result or []:
        # một vùng chữ có thể gồm nhiều từ, ví dụ "IU RUN 1234"
        for part in [text, *text.split()]:
            number = normalize_bib(part)
            if float(score) >= min_score and len(number) <= 16 and regex.fullmatch(number):
                found[number] = max(found.get(number, 0), float(score))
    return sorted(found.items(), key=lambda kv: -kv[1])


def _qr_matrix(text: str, badge: str = ""):
    """Ma trận QR (0 = ô đen, đã có lề 2 ô). Có hình huy chương ở giữa thì dùng mức sửa lỗi cao nhất (H, ~30%)
    để phần bị hình che vẫn đọc được."""
    if not badge:
        return cv2.QRCodeEncoder.create().encode(text)
    params = cv2.QRCodeEncoder_Params()
    params.correction_level = cv2.QRCodeEncoder_CORRECT_LEVEL_H
    return cv2.QRCodeEncoder.create(params).encode(text)


# Hình huy chương giữa mã QR: chiếm ~22% bề rộng phần mã (~5% diện tích, mức H chịu được ~30%).
BADGE_RATIO = 0.22
GOLD, GOLD_DARK, RIBBON_A, RIBBON_B, STAR = "#f2c230", "#b8860b", "#1d1896", "#d6f56b", "#fff6d6"


def _star_points(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    """Ngôi sao 5 cánh giữa mề đay (không ghi cự ly: chỉ báo có huy chương)."""
    import math
    pts = []
    for i in range(10):
        rad = r if i % 2 == 0 else r * .45
        a = -math.pi / 2 + i * math.pi / 5
        pts.append((cx + rad * math.cos(a), cy + rad * math.sin(a)))
    return pts


def _star_path(cx: float, cy: float, r: float) -> str:
    return "M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in _star_points(cx, cy, r)) + "Z"


def _bgr(color: str) -> tuple[int, int, int]:
    return int(color[5:7], 16), int(color[3:5], 16), int(color[1:3], 16)


def qr_svg(text: str, module: int = 8, quiet: int = 4, badge: str = "") -> str:
    """Mã QR dạng SVG, dùng bộ mã hoá có sẵn của OpenCV (không cần thêm thư viện).
    badge: khác rỗng thì giữa mã có hình huy chương (mề đay vàng có ngôi sao); trống là mã trơn."""
    matrix = _qr_matrix(text, badge)
    size = (matrix.shape[0] + 2 * quiet) * module
    path = "".join(f"M{(x + quiet) * module},{(y + quiet) * module}h{module}v{module}h-{module}z"
                   for y, x in zip(*np.nonzero(matrix == 0)))
    medal = ""
    if badge:
        c, b = size / 2, (matrix.shape[0] - 4) * module * BADGE_RATIO   # tâm, cạnh ô chứa huy chương
        x0, y0, r = c - b / 2, c - b / 2, b * 0.3
        cy = y0 + b * 0.62
        medal = (f'<g shape-rendering="geometricPrecision">'
                 f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{b:.1f}" height="{b:.1f}" rx="{b * .18:.1f}" fill="#fff"/>'
                 f'<path d="M{c - b * .28:.1f},{y0 + b * .08:.1f}h{b * .2:.1f}l{b * .14:.1f},{b * .3:.1f}'
                 f'l-{b * .12:.1f},{b * .1:.1f}z" fill="{RIBBON_A}"/>'
                 f'<path d="M{c + b * .28:.1f},{y0 + b * .08:.1f}h-{b * .2:.1f}l-{b * .14:.1f},{b * .3:.1f}'
                 f'l{b * .12:.1f},{b * .1:.1f}z" fill="{RIBBON_B}"/>'
                 f'<circle cx="{c:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{GOLD}" stroke="{GOLD_DARK}" '
                 f'stroke-width="{b * .045:.1f}"/>'
                 f'<path d="{_star_path(c, cy, r * .55)}" fill="{STAR}" stroke="{GOLD_DARK}" '
                 f'stroke-width="{b * .02:.1f}" stroke-linejoin="round"/></g>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" height="{size}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/>'
            f'<path fill="#000" d="{path}"/>{medal}</svg>')


def _draw_medal(img, badge: str, qr_width: int) -> None:
    """Vẽ hình huy chương (dây đeo + mề đay vàng có chữ) vào giữa ảnh QR màu."""
    h, w = img.shape[:2]
    c = w // 2
    b = int(qr_width * BADGE_RATIO)
    x0 = y0 = c - b // 2
    rad = int(b * .18)
    white = (255, 255, 255)
    cv2.rectangle(img, (x0 + rad, y0), (x0 + b - rad, y0 + b), white, -1)
    cv2.rectangle(img, (x0, y0 + rad), (x0 + b, y0 + b - rad), white, -1)
    for dx, dy in ((rad, rad), (b - rad, rad), (rad, b - rad), (b - rad, b - rad)):
        cv2.circle(img, (x0 + dx, y0 + dy), rad, white, -1, cv2.LINE_AA)
    top = y0 + int(b * .08)
    left = np.array([[c - b * .28, top], [c - b * .08, top], [c + b * .06, top + b * .3], [c - b * .06, top + b * .4]],
                    np.int32)
    right = np.array([[c + b * .28, top], [c + b * .08, top], [c - b * .06, top + b * .3], [c + b * .06, top + b * .4]],
                     np.int32)
    cv2.fillPoly(img, [left], _bgr(RIBBON_A), cv2.LINE_AA)
    cv2.fillPoly(img, [right], _bgr(RIBBON_B), cv2.LINE_AA)
    cy, r = y0 + int(b * .62), int(b * .3)
    cv2.circle(img, (c, cy), r, _bgr(GOLD), -1, cv2.LINE_AA)
    cv2.circle(img, (c, cy), r, _bgr(GOLD_DARK), max(2, int(b * .045)), cv2.LINE_AA)
    star = np.array(_star_points(c, cy, r * .55), np.int32)
    cv2.fillPoly(img, [star], _bgr(STAR), cv2.LINE_AA)
    cv2.polylines(img, [star], True, _bgr(GOLD_DARK), max(1, int(b * .02)), cv2.LINE_AA)


def qr_png(text: str, size: int = 640, caption: str = "", badge: str = "") -> bytes:
    """Mã QR dạng PNG (đính kèm email, tải về). caption: dòng chữ ASCII ngắn dưới mã (vd. "BIB 3001").
    badge: khác rỗng thì giữa mã có hình huy chương, trống là mã trơn."""
    matrix = _qr_matrix(text, badge)                          # 0 = ô đen, đã có lề 2 ô
    matrix = np.pad(matrix, 2, constant_values=255)           # thêm lề cho đủ 4 ô
    module = max(1, size // matrix.shape[0])
    img = cv2.resize(matrix, (matrix.shape[1] * module, matrix.shape[0] * module), interpolation=cv2.INTER_NEAREST)
    if caption:
        width = img.shape[1]
        scale = width / 420
        thick = max(1, round(scale * 2))
        (w, h), base = cv2.getTextSize(caption, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
        while w > width * 0.8 and scale > 0.3:   # chữ phải nằm gọn trong bề rộng mã
            scale *= 0.9
            thick = max(1, round(scale * 2))
            (w, h), base = cv2.getTextSize(caption, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
        band = np.full((h + base + int(h * 1.2), width), 255, np.uint8)
        cv2.putText(band, caption, ((width - w) // 2, h + int(h * 0.3)), cv2.FONT_HERSHEY_SIMPLEX, scale, 0, thick,
                    cv2.LINE_AA)
        img = np.vstack([img, band])
    if badge:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        _draw_medal(img, badge, (matrix.shape[0] - 8) * module)   # bỏ lề 4 ô mỗi bên
    ok, data = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("Không tạo được ảnh mã QR")
    return data.tobytes()


def read_qr(data: bytes) -> str:
    """Đọc mã QR trong một khung hình camera (trang quầy trên iPhone/máy tính không có BarcodeDetector).
    Khung hình nhỏ (~720 px) nên chỉ mất vài chục ms; không lưu ảnh."""
    img = fit(decode(data, max_pixels=4_000_000), 1280)
    detector = cv2.QRCodeDetector()
    text, _, _ = detector.detectAndDecode(img)
    if not text:   # thử thêm ảnh xám tăng tương phản cho màn hình điện thoại bị chói
        gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
        text, _, _ = detector.detectAndDecode(gray)
    return text or ""


def normalize_photo(data: bytes, *, max_pixels: int, max_side: int) -> bytes:
    """Giải mã, xoay đúng chiều, thu nhỏ và nén lại thành JPEG (bỏ EXIF, kể cả vị trí GPS)."""
    return to_jpeg(fit(decode(data, max_pixels), max_side), 90)


def analyze_upload(data: bytes, *, max_pixels: int, max_side: int, max_faces: int, bib_pattern: str | None):
    """Công việc của 1 tiến trình nhận diện đối với 1 ảnh người dùng tải lên."""
    img = fit(decode(data, max_pixels), max_side)
    faces = find_faces(img, limit=max_faces)
    bibs = [n for n, _ in find_bibs(img, bib_pattern)][:5] if bib_pattern else []
    return {
        "faces": [{"crop": face_crop(img, box), "encoding": enc.tobytes()} for box, enc in faces],
        "bibs": bibs,
    }
