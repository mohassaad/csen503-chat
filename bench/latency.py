"""Metric 1 and 2: one-way message latency, and WebSocket vs HTTP long-polling.

Two scripted users; A sends N messages to B one at a time and we time each one from A's send() to
the moment B receives it. Both clients run in this process, so they share one clock.

    python -m bench.latency                      # both protocols, 50 messages of 100 bytes
    python -m bench.latency --protocol ws --count 200 --size 1000 --url http://192.168.1.43:8080

Run it from a second laptop on the Wi-Fi to include the network (near vs far from the router, etc.).
Results are printed as a table and saved to bench/results/latency.csv.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import time
from pathlib import Path

import aiohttp

from .clients import make_phone, run_id, stats

RESULTS = Path(__file__).with_name("results")


async def measure(url: str, protocol: str, count: int, size: int) -> list[float]:
    async with aiohttp.ClientSession() as session:
        rid = run_id()
        a = await make_phone(protocol, session, url, f"lat_a_{rid}")
        b = await make_phone(protocol, session, url, f"lat_b_{rid}")
        body = "x" * size
        samples = []
        for _ in range(count):
            t0 = time.perf_counter()
            mid = await a.send(b.name, body)
            while True:
                t1, frame = await asyncio.wait_for(b.inbox.get(), 10)
                if frame["id"] == mid:
                    break
            samples.append((t1 - t0) * 1000)
        await a.close()
        await b.close()
        return samples


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--protocol", choices=["ws", "http", "both"], default="both")
    p.add_argument("--count", type=int, default=50)
    p.add_argument("--size", type=int, default=100, help="message body size in bytes")
    args = p.parse_args()

    protocols = ["ws", "http"] if args.protocol == "both" else [args.protocol]
    rows = []
    for proto in protocols:
        s = stats(await measure(args.url, proto, args.count, args.size))
        rows.append({"protocol": proto, "size_bytes": args.size, **{k: round(v, 2) for k, v in s.items()}})

    print(f"\nOne-way latency, {args.count} messages of {args.size} B, server {args.url} (ms)\n")
    print("| protocol | n | mean | median | p95 | min | max |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['protocol']} | {r['n']} | {r['mean']} | {r['median']} | {r['p95']} | {r['min']} | {r['max']} |")

    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / "latency.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"\nSaved {out}")


if __name__ == "__main__":
    asyncio.run(main())
