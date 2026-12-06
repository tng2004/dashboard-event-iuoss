"""Nhận thêm kết nối ở địa chỉ IPv6 nội bộ [::1] và chuyển nguyên vẹn sang 127.0.0.1 (uvicorn chỉ nghe IPv4).

Trên Windows "localhost" được phân giải ra ::1 trước, nên Cloudflare Tunnel đặt URL "localhost:8100" sẽ báo 502 nếu
không có ai nghe ở ::1. Chạy ngay trong tiến trình web (không thêm tiến trình), chỉ nghe ::1 nên không lộ ra mạng.
Bật bằng IPV6_LOOPBACK_PORT = cổng của server (0 = tắt).
"""
import asyncio
import logging

log = logging.getLogger(__name__)
CHUNK = 64 * 1024


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(CHUNK):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()   # bên kia gửi xong: báo tiếp, chiều ngược lại vẫn chạy
    except (ConnectionError, OSError):
        pass


async def _handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter, port: int) -> None:
    try:
        up_r, up_w = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        client_w.close()
        return
    try:
        await asyncio.gather(_pipe(client_r, up_w), _pipe(up_r, client_w))
    finally:
        for w in (up_w, client_w):
            try:
                w.close()
            except Exception:
                pass


async def start(port: int) -> asyncio.Server | None:
    """Mở cổng ở [::1]; không mở được (máy không có IPv6, cổng đã bận) thì chỉ ghi cảnh báo."""
    if not port:
        return None
    try:
        server = await asyncio.start_server(lambda r, w: _handle(r, w, port), "::1", port)
    except OSError as exc:
        log.warning("Không mở được [::1]:%s (%s): Cloudflare Tunnel nên dùng 127.0.0.1:%s", port, exc, port)
        return None
    log.info("Nhận thêm kết nối ở [::1]:%s -> 127.0.0.1:%s", port, port)
    return server
