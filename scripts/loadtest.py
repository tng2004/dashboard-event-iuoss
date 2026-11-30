"""Thử tải: nhiều người cùng gửi ảnh.

python scripts/loadtest.py selfie.jpg --event ten-su-kien --users 50
Chạy trên localhost; mỗi người giả lập một IP qua header CF-Connecting-IP.
"""
import argparse
import asyncio
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

import httpx


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("image", type=Path)
    p.add_argument("--event", required=True)
    p.add_argument("--users", type=int, default=30)
    p.add_argument("--url", default="http://127.0.0.1:8100")
    p.add_argument("--code", default="")
    args = p.parse_args()
    data = args.image.read_bytes()
    codes, times = Counter(), []

    async with httpx.AsyncClient(base_url=args.url, timeout=120,
                                 limits=httpx.Limits(max_connections=args.users)) as client:
        async def user(i):
            headers = {"CF-Connecting-IP": f"10.0.{i // 250}.{i % 250 + 1}", "X-Access-Code": args.code}
            start = time.perf_counter()
            for _ in range(8):
                r = await client.post(f"/api/events/{args.event}/detect", headers=headers,
                                      files={"file": ("a.jpg", data)}, data={"consent": "true"})
                codes[r.status_code] += 1
                if r.status_code not in (429, 503):
                    break
                await asyncio.sleep(float(r.headers.get("Retry-After", 5)))
            if r.status_code != 200:
                return
            body = r.json()
            if body["faces"]:
                r = await client.post(f"/api/events/{args.event}/search", headers=headers,
                                      json={"session": body["session"], "faces": [0]})
                codes[r.status_code] += 1
            times.append(time.perf_counter() - start)

        began = time.perf_counter()
        await asyncio.gather(*(user(i) for i in range(args.users)))
    total = time.perf_counter() - began
    print(f"{len(times)}/{args.users} người xong trong {total:.1f}s ({len(times) / total:.1f} người/giây)")
    if times:
        times.sort()
        print(f"Thời gian chờ: trung vị {statistics.median(times):.1f}s, "
              f"95% {times[int(len(times) * 0.95) - 1]:.1f}s, lâu nhất {times[-1]:.1f}s")
    print("Mã phản hồi:", dict(codes))


sys.stdout.reconfigure(encoding="utf-8", errors="replace")
asyncio.run(main())
