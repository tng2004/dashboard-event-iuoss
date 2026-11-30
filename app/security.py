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
