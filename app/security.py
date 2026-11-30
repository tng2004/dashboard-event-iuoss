"""Mã truy cập sự kiện (băm bằng scrypt, không lưu mã gốc)."""
import hashlib
import hmac
import secrets
from functools import lru_cache


def _scrypt(code: str, salt: bytes) -> bytes:
    return hashlib.scrypt(code.encode(), salt=salt, n=2**14, r=8, p=1)


def hash_code(code: str) -> str:
    salt = secrets.token_bytes(16)
    return salt.hex() + "$" + _scrypt(code, salt).hex()


def verify_password(password: str, stored: str) -> bool:
    """Như verify_code nhưng không cache, để mật khẩu không nằm lại trong bộ nhớ."""
    salt, digest = stored.split("$", 1)
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)


@lru_cache(maxsize=512)
def verify_code(code: str, stored: str) -> bool:
    salt, digest = stored.split("$", 1)
    return hmac.compare_digest(_scrypt(code, bytes.fromhex(salt)).hex(), digest)


# ---------- Mã hoá giá trị bí mật lưu trong DB (vd. mật khẩu SMTP) ----------
# Dòng khoá sinh bằng HMAC-SHA256(SECRET_KEY) theo nonce ngẫu nhiên, kèm mã xác thực, chỉ dùng thư viện chuẩn.

def _keys(secret: str) -> tuple[bytes, bytes]:
    root = hashlib.sha256(("seal:" + secret).encode()).digest()
    return (hmac.new(root, b"enc", hashlib.sha256).digest(), hmac.new(root, b"mac", hashlib.sha256).digest())


def _stream(key: bytes, nonce: bytes, length: int) -> bytes:
    out, counter = b"", 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return out[:length]


def seal(text: str, secret: str) -> str:
    if not secret:
        raise ValueError("Chưa cấu hình SECRET_KEY. Chạy: python manage.py ensure-secret")
    enc, mac = _keys(secret)
    nonce, data = secrets.token_bytes(16), text.encode()
    body = bytes(a ^ b for a, b in zip(data, _stream(enc, nonce, len(data))))
    tag = hmac.new(mac, nonce + body, hashlib.sha256).digest()[:16]
    return "v1:" + (nonce + tag + body).hex()


def unseal(value: str, secret: str) -> str:
    """Giải mã; sai khoá (đổi SECRET_KEY) hoặc dữ liệu hỏng thì trả chuỗi rỗng."""
    if not value or not value.startswith("v1:") or not secret:
        return ""
    raw = bytes.fromhex(value[3:])
    nonce, tag, body = raw[:16], raw[16:32], raw[32:]
    enc, mac = _keys(secret)
    if not hmac.compare_digest(tag, hmac.new(mac, nonce + body, hashlib.sha256).digest()[:16]):
        return ""
    return bytes(a ^ b for a, b in zip(body, _stream(enc, nonce, len(body)))).decode()
