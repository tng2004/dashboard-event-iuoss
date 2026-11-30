"""Chống nghẽn: giới hạn dung lượng, giới hạn tần suất, hàng đợi và bộ nhớ phiên tạm."""
import asyncio
import secrets
import threading
import time
from collections import OrderedDict, deque

from starlette.responses import JSONResponse


class Busy(Exception):
    def __init__(self, retry_after: int = 5):
        self.retry_after = retry_after


class Gate:
    """Tối đa `workers` việc chạy cùng lúc, tối đa `max_queue` việc chờ. Vượt quá thì từ chối ngay."""

    def __init__(self, workers: int, max_queue: int, timeout: float):
        self.workers, self.max_queue, self.timeout = workers, max_queue, timeout
        self._sem = asyncio.Semaphore(workers)
        self.waiting = 0

    def full(self) -> bool:
        return self._sem.locked() and self.waiting >= self.max_queue

    async def __aenter__(self):
        if self.full():
            raise Busy()
        self.waiting += 1
        try:
            await asyncio.wait_for(self._sem.acquire(), self.timeout)
        except TimeoutError:
            raise Busy(10) from None
        finally:
            self.waiting -= 1

    async def __aexit__(self, *exc):
        self._sem.release()


class RateLimiter:
    """Cửa sổ trượt 60 giây theo khoá (IP)."""

    def __init__(self, per_minute: int, max_keys: int = 20000):
        self.per_minute, self.max_keys = per_minute, max_keys
        self._hits: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    def retry_after(self, key: str, record: bool = True) -> int:
        """0 nếu được phép, ngược lại là số giây cần chờ."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                if not record:
                    return 0
                hits = self._hits[key] = deque()
                while len(self._hits) > self.max_keys:
                    self._hits.popitem(last=False)
            self._hits.move_to_end(key)
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= self.per_minute:
                return int(60 - (now - hits[0])) + 1
            if record:
                hits.append(now)
            return 0


class SessionStore:
    """Giữ mã khuôn mặt của ảnh vừa tải lên trong RAM, tự hết hạn. Không ghi ra đĩa hay DB."""

    def __init__(self, ttl: int, max_items: int):
        self.ttl, self.max_items = ttl, max_items
        self._items: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._lock = threading.Lock()

    def _purge(self):
        now = time.monotonic()
        while self._items and (len(self._items) > self.max_items or next(iter(self._items.values()))[0] < now):
            self._items.popitem(last=False)

    def put(self, value) -> str:
        key = secrets.token_urlsafe(24)
        with self._lock:
            self._items[key] = (time.monotonic() + self.ttl, value)
            self._purge()
        return key

    def get(self, key: str):
        with self._lock:
            self._purge()
            item = self._items.get(key)
            return item[1] if item else None

    def pop(self, key: str):
        with self._lock:
            self._items.pop(key, None)

    def drop(self, match) -> None:
        """Xoá mọi phiên có giá trị thoả `match` (vd. khi khoá tài khoản)."""
        with self._lock:
            for key in [k for k, (_, v) in self._items.items() if match(v)]:
                del self._items[key]


class BodyLimit:
    """ASGI middleware: cắt request quá lớn ngay khi đang nhận, trước khi ghi hết ra đĩa."""

    def __init__(self, app, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        too_big = JSONResponse({"detail": "Ảnh tải lên quá lớn."}, status_code=413)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.max_bytes:
            return await too_big(scope, receive, send)

        # Đọc dần toàn bộ body (đã bị chặn trần) rồi phát lại cho ứng dụng.
        body, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.max_bytes:
                return await too_big(scope, receive, send)
            body.append(chunk)
            more = message.get("more_body", False)

        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": b"".join(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
