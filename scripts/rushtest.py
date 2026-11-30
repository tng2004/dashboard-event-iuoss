"""Đo tải "giờ cao điểm": N thiết bị cùng mở trang chủ, đăng nhập Không gian Runner và xem thẻ VĐV cùng một lúc.

Mỗi thiết bị làm đúng như trình duyệt: tải trang chủ + CSS/JS (song song), gọi /api/site và /api/events,
đăng nhập bằng SĐT + ngày sinh của một VĐV thật (lấy từ DB, không in ra), rồi tải thông tin, đơn miễn trừ và mã QR.
Chỉ đọc dữ liệu (phiên đăng nhập nằm trong RAM của server được đo). Nên chạy với một server thử ở cổng khác:

    $env:WORKERS=1; .\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8199 --no-access-log --limit-concurrency 400 --backlog 512
    .\\.venv\\Scripts\\python.exe scripts\\rushtest.py --base http://127.0.0.1:8199 --levels 100,250,500,1000
"""
import argparse
import asyncio
import random
import statistics
import time
from collections import Counter, defaultdict

import httpx

import app  # noqa: F401  (đặt OPENBLAS_NUM_THREADS trước numpy)
from sqlalchemy import select

from app import db as database
from app.config import settings
from app.db import Event, Runner, RunnerProfile

STATIC = ["/static/hcmiu/landing.css", "/static/hcmiu/landing.js", "/static/fonts/fonts.css",
          "/static/hcmiu/img/logo-iu.png?v=2"]


def accounts(slug: str) -> list[dict]:
    with database.SessionLocal() as db:
        event = db.scalar(select(Event).where(Event.slug == slug))
        rows = db.execute(select(Runner.phone, RunnerProfile.birth_date)
                          .join(RunnerProfile, RunnerProfile.runner_id == Runner.id)
                          .where(Runner.event_id == event.id, RunnerProfile.birth_date.is_not(None))).all()
    return [{"phone": p, "birth_date": b.strftime("%d/%m/%Y")} for p, b in rows if p]


class Stats:
    def __init__(self):
        self.lat = defaultdict(list)     # tên bước -> danh sách thời gian (giây)
        self.codes = Counter()           # (bước, mã HTTP hoặc lỗi)
        self.flows = []                  # thời gian cả lượt của từng thiết bị (chỉ lượt thành công)
        self.failed = 0

    def add(self, step, started, code):
        self.lat[step].append(time.perf_counter() - started)
        self.codes[(step, code)] += 1


async def call(client, stats, step, method, url, **kw):
    started = time.perf_counter()
    try:
        r = await client.request(method, url, **kw)
        stats.add(step, started, r.status_code)
        return r
    except httpx.HTTPError as exc:
        stats.add(step, started, type(exc).__name__)
        return None


async def device(client, stats, slug, account, gate, static=True):
    await gate.wait()                     # mọi thiết bị xuất phát cùng lúc
    t0 = time.perf_counter()
    ok = True
    pages = await asyncio.gather(call(client, stats, "trang chủ", "GET", "/"),
                                 *[call(client, stats, "file tĩnh", "GET", u) for u in (STATIC if static else [])])
    ok &= all(p is not None and p.status_code == 200 for p in pages)
    api = await asyncio.gather(call(client, stats, "api/site", "GET", "/api/site"),
                               call(client, stats, "api/events", "GET", "/api/events"))
    ok &= all(p is not None and p.status_code == 200 for p in api)
    r = await call(client, stats, "đăng nhập", "POST", f"/api/events/{slug}/runner/login", json=account)
    if r is None or r.status_code != 200:
        stats.failed += 1
        return
    head = {"X-Runner-Session": r.json()["session"]}
    base = f"/api/events/{slug}/runner"
    more = await asyncio.gather(call(client, stats, "runner/me", "GET", f"{base}/me", headers=head),
                                call(client, stats, "đơn miễn trừ", "GET", f"{base}/terms", headers=head))
    ok &= all(p is not None and p.status_code == 200 for p in more)
    q = await call(client, stats, "mã QR", "GET", f"{base}/qr", headers=head)
    ok &= q is not None and q.status_code in (200, 404, 409)   # 404/409: chưa mở phát / chưa xác nhận là hợp lệ
    if ok:
        stats.flows.append(time.perf_counter() - t0)
    else:
        stats.failed += 1


def pct(values, p):
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


async def level(base, slug, pool, n, timeout, conns=0, static=True):
    stats = Stats()
    gate = asyncio.Event()
    # conns > 0: giới hạn số kết nối như Cloudflare Tunnel gom kết nối tới máy chủ; 0: mỗi thiết bị tự mở kết nối
    limits = httpx.Limits(max_connections=conns or n * 6, max_keepalive_connections=conns or n * 2)
    async with httpx.AsyncClient(base_url=base, timeout=timeout, limits=limits,
                                 headers={"User-Agent": "rushtest"}) as client:
        tasks = [asyncio.create_task(device(client, stats, slug, random.choice(pool), gate, static)) for _ in range(n)]
        await asyncio.sleep(0.2)
        t0 = time.perf_counter()
        gate.set()
        await asyncio.gather(*tasks)
        wall = time.perf_counter() - t0
    reqs = sum(stats.codes.values())
    print(f"\n=== {n} thiết bị cùng lúc: xong sau {wall:.1f} s, {reqs} request ({reqs / wall:.0f} req/s) ===")
    print(f"  Lượt thành công: {len(stats.flows)}/{n} ({100 * len(stats.flows) / n:.1f}%)"
          + (f" · cả lượt p50 {pct(stats.flows, 50):.2f}s, p95 {pct(stats.flows, 95):.2f}s, chậm nhất {max(stats.flows):.2f}s"
             if stats.flows else ""))
    print(f"  {'bước':<14}{'số':>6}{'p50':>8}{'p95':>8}{'p99':>8}{'max':>8}   mã trả về")
    for step, values in stats.lat.items():
        codes = ", ".join(f"{c}×{k}" for (s, c), k in sorted(stats.codes.items(), key=lambda x: str(x)) if s == step)
        print(f"  {step:<14}{len(values):>6}{pct(values, 50):>8.3f}{pct(values, 95):>8.3f}{pct(values, 99):>8.3f}"
              f"{max(values):>8.3f}   {codes}")
    return stats


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8199")
    ap.add_argument("--event", default=settings.landing_event or "hcmiu-run-2026")
    ap.add_argument("--levels", default="100,250,500,1000")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--pause", type=float, default=5)
    ap.add_argument("--conns", type=int, default=0, help="số kết nối tối đa tới máy chủ (mô phỏng Cloudflare Tunnel)")
    ap.add_argument("--no-static", action="store_true", help="bỏ file tĩnh (Cloudflare đã cache)")
    a = ap.parse_args()
    pool = accounts(a.event)
    print(f"{len(pool)} tài khoản VĐV dùng để đăng nhập (không in ra). Server: {a.base}")
    for n in [int(x) for x in a.levels.split(",")]:
        await level(a.base, a.event, pool, n, a.timeout, a.conns, not a.no_static)
        await asyncio.sleep(a.pause)


if __name__ == "__main__":
    asyncio.run(main())
