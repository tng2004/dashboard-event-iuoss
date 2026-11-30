"""Mô hình khuôn mặt YuNet (phát hiện) và SFace (nhận dạng) lấy từ OpenCV Zoo.

Module này chạy được trong tiến trình con, nên không import database.
"""
import hashlib
import urllib.request

from .config import settings

_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models/"

YUNET = "face_detection_yunet_2023mar.onnx"
SFACE = "face_recognition_sface_2021dec.onnx"

# tên file -> (đường dẫn tải, SHA-256)
MODELS = {
    YUNET: (_ZOO + "face_detection_yunet/" + YUNET,
            "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    SFACE: (_ZOO + "face_recognition_sface/" + SFACE,
            "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}


def _sha256(path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def missing() -> list[str]:
    return [name for name in MODELS if not (settings.model_dir / name).is_file()]


def require():
    """Dừng sớm với thông báo rõ ràng nếu chưa tải mô hình."""
    if names := missing():
        raise SystemExit(f"Thiếu mô hình {', '.join(names)} trong {settings.model_dir}. "
                         "Chạy: python manage.py download-models")


def download(log=print):
    """Tải các mô hình còn thiếu hoặc sai nội dung (chỉ cần chạy 1 lần)."""
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in MODELS.items():
        target = settings.model_dir / name
        if target.is_file() and _sha256(target) == digest:
            log(f"Đã có {name}")
            continue
        log(f"Đang tải {name}...")
        tmp = target.with_suffix(".part")
        try:
            with urllib.request.urlopen(url, timeout=60) as response, tmp.open("wb") as f:
                while chunk := response.read(1 << 18):
                    f.write(chunk)
            if _sha256(tmp) != digest:
                raise SystemExit(f"{name} tải về không đúng nội dung (sai SHA-256).")
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
