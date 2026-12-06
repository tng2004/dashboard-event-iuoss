"""Chống nghẽn: giới hạn dung lượng, giới hạn tần suất, hàng đợi và bộ nhớ phiên tạm."""
import asyncio
import hashlib
import json
import os
import secrets
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path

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
            raise Busy(10 if self.timeout > 30 else 3) from None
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
    """Phiên trong RAM, tự hết hạn. Mặc định không ghi ra đĩa hay DB (ảnh selfie, mã khuôn mặt).

    sliding=True: mỗi lần dùng phiên thì gia hạn thêm `ttl` (hết hạn khi bỏ không quá ttl giây).
    hashed=True: chỉ giữ SHA-256 của mã phiên, để lưu ra file (export/restore) qua lần khởi động lại
    mà file không chứa mã dùng được."""

    def __init__(self, ttl: int, max_items: int, sliding: bool = False, hashed: bool = False):
        self.ttl, self.max_items, self.sliding, self.hashed = ttl, max_items, sliding, hashed
        self._items: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._lock = threading.Lock()
        self.changed = False

    def _k(self, key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest() if self.hashed else key

    def _purge(self):
        now = time.monotonic()
        while self._items and (len(self._items) > self.max_items or next(iter(self._items.values()))[0] < now):
            self._items.popitem(last=False)
            self.changed = True

    def put(self, value) -> str:
        key = secrets.token_urlsafe(24)
        with self._lock:
            self._items[self._k(key)] = (time.monotonic() + self.ttl, value)
            self._purge()
            self.changed = True
        return key

    def get(self, key: str):
        with self._lock:
            self._purge()
            k = self._k(key)
            item = self._items.get(k)
            if not item:
                return None
            if self.sliding:   # cùng ttl nên đưa xuống cuối vẫn giữ thứ tự theo hạn
                self._items[k] = (time.monotonic() + self.ttl, item[1])
                self._items.move_to_end(k)
                self.changed = True
            return item[1]

    def pop(self, key: str):
        with self._lock:
            if self._items.pop(self._k(key), None) is not None:
                self.changed = True

    def drop(self, match) -> None:
        """Xoá mọi phiên có giá trị thoả `match` (vd. khi khoá tài khoản)."""
        with self._lock:
            for key in [k for k, (_, v) in self._items.items() if match(v)]:
                del self._items[key]
                self.changed = True

    def export(self) -> list:
        """[[mã đã băm, hạn (giờ thật, giây epoch), giá trị]] để ghi ra file. Chỉ dùng khi hashed=True."""
        with self._lock:
            self._purge()
            self.changed = False
            shift = time.time() - time.monotonic()
            return [[k, round(expires + shift), value] for k, (expires, value) in self._items.items()]

    def restore(self, rows: list) -> None:
        """Nạp lại phiên đã export (bỏ phiên đã hết hạn)."""
        shift = time.time() - time.monotonic()
        with self._lock:
            for k, expires, value in sorted(rows, key=lambda r: r[1]):
                if isinstance(k, str) and expires - shift > time.monotonic() and k not in self._items:
                    self._items[k] = (expires - shift, value)
            self._items = OrderedDict(sorted(self._items.items(), key=lambda kv: kv[1][0]))
            self._purge()


def save_sessions(path: Path, stores: dict[str, SessionStore], force: bool = False) -> None:
    """Ghi phiên (đã băm) ra file, ghi file tạm rồi đổi tên. Chỉ ghi khi có thay đổi, trừ khi force."""
    if not force and not any(s.changed for s in stores.values()):
        return
    data = {name: store.export() for name, store in stores.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def load_sessions(path: Path, stores: dict[str, SessionStore]) -> None:
    """Nạp phiên lúc khởi động; file hỏng hoặc chưa có thì bỏ qua (mọi người đăng nhập lại)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for name, store in stores.items():
        rows = data.get(name) if isinstance(data, dict) else None
        if isinstance(rows, list):
            store.restore([r for r in rows if isinstance(r, list) and len(r) == 3])


class BodyLimit:
    """ASGI middleware: cắt request quá lớn ngay khi đang nhận, trước khi ghi hết ra đĩa."""

    def __init__(self, app, max_bytes: int, large_prefix: str = "", large_max_bytes: int = 0,
                 medium_suffixes: tuple[str, ...] = (), medium_max_bytes: int = 0):
        self.app, self.max_bytes = app, max_bytes
        # Đường dẫn kết thúc bằng medium_suffixes (mẫu chứng nhận, font) được tới medium_max_bytes.
        self.medium_suffixes, self.medium_max = medium_suffixes, medium_max_bytes
        # Đường dẫn bắt đầu bằng large_prefix (dashboard Yearbook: tải zip ảnh) được phép tới large_max_bytes
        # và KHÔNG đọc dồn vào RAM: body chảy thẳng vào ứng dụng (UploadFile tự ghi ra file tạm).
        self.large_prefix, self.large_max = large_prefix, large_max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        too_big = JSONResponse({"detail": "Ảnh tải lên quá lớn."}, status_code=413)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if self.large_prefix and scope["path"].startswith(self.large_prefix):
            if declared.isdigit() and int(declared) > self.large_max:
                return await JSONResponse({"detail": f"Tải lên quá lớn (tối đa {self.large_max // 2**20} MB)."},
                                          status_code=413)(scope, receive, send)
            seen = 0

            async def counted():
                nonlocal seen
                message = await receive()
                seen += len(message.get("body", b""))
                if seen > self.large_max:
                    return {"type": "http.disconnect"}
                return message

            return await self.app(scope, counted, send)
        limit = self.max_bytes
        if self.medium_suffixes and scope["path"].endswith(self.medium_suffixes):
            limit = max(limit, self.medium_max)
            too_big = JSONResponse({"detail": f"File quá lớn (tối đa {limit // 2**20} MB)."}, status_code=413)
        if declared.isdigit() and int(declared) > limit:
            return await too_big(scope, receive, send)

        # Đọc dần toàn bộ body (đã bị chặn trần) rồi phát lại cho ứng dụng.
        body, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > limit:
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


class TTLCache:
    """Giữ kết quả đọc cấu hình trong RAM vài giây: giờ cao điểm hàng nghìn request đọc cùng một cấu hình.
    Sửa trên trang quản trị thì xoá ngay (Lanes); sửa bằng CLI thì có hiệu lực sau tối đa `ttl` giây."""

    def __init__(self, ttl: float):
        self.ttl = ttl
        self._items: dict = {}
        self._lock = threading.Lock()

    def get(self, key, load):
        if self.ttl <= 0:
            return load()
        now = time.monotonic()
        with self._lock:
            item = self._items.get(key)
        if item and item[0] > now:
            return item[1]
        value = load()
        with self._lock:
            if len(self._items) > 1000:
                self._items.clear()
            self._items[key] = (now + self.ttl, value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class Lanes:
    """Phân luồng request (ASGI middleware).

    - Luồng VĐV: /api/site, /api/events và /api/events/<slug>/runner/... tối đa `limit` request chạy cùng lúc,
      còn lại xếp hàng theo thứ tự tối đa `wait` giây; hàng quá `max_queue` hoặc chờ quá lâu thì trả 503 kèm
      Retry-After (trình duyệt tự thử lại và báo "đang xếp hàng").
    - Luồng ưu tiên: nhân viên quầy (/staff), trang quản trị, trang HTML, file tĩnh: không qua hàng đợi.
    Giữ `limit` nhỏ hơn số luồng của threadpool (40) để quầy và quản trị luôn còn luồng chạy.
    Request ghi (POST/PUT/DELETE) vào /api/admin xoá bộ nhớ đệm cấu hình để thay đổi có hiệu lực ngay.
    """

    def __init__(self, app, limit: int, max_queue: int, wait: float, cache: TTLCache | None = None):
        self.app, self.cache = app, cache
        self.gate = Gate(limit, max_queue, wait)

    @staticmethod
    def gated(path: str) -> bool:
        if path in ("/api/site", "/api/events"):
            return True
        return path.startswith("/api/events/") and "/runner" in path and "/staff" not in path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if self.cache and scope.get("method") not in ("GET", "HEAD") and path.startswith("/api/admin"):
            self.cache.clear()
        if not self.gated(path):
            return await self.app(scope, receive, send)
        try:
            await self.gate.__aenter__()
        except Busy as exc:
            response = JSONResponse({"detail": "Đang đông người truy cập, bạn đang được xếp hàng. Vui lòng chờ giây lát."},
                                    status_code=503, headers={"Retry-After": str(exc.retry_after)})
            return await response(scope, receive, send)
        try:
            await self.app(scope, receive, send)
        finally:
            await self.gate.__aexit__()
