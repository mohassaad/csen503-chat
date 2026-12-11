"""Metric 3: scalability. Latency and throughput as the number of connected clients grows.

For each client count N, N scripted users connect over the chosen protocol and each sends M
messages to the next user in a ring, all at the same time. We record every message's one-way
latency and the total messages delivered per second.

    python -m bench.scalability --protocol ws --clients 2 5 10 20 40 --messages 20

Saved to bench/results/scalability_<protocol>.csv.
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


async def one_round(url: str, protocol: str, n: int, per_client: int) -> dict:
    connector = aiohttp.TCPConnector(limit=0)  # one HTTP poll per client must not queue behind others
    async with aiohttp.ClientSession(connector=connector) as session:
        rid = run_id()
        phones = [await make_phone(protocol, session, url, f"sc{i}_{rid}") for i in range(n)]
        sent_at: dict[str, float] = {}

        async def sender(i):
            target = phones[(i + 1) % n].name
            for _ in range(per_client):
                t0 = time.perf_counter()
                mid = await phones[i].send(target, "x" * 100)
                sent_at[mid] = t0
                await asyncio.sleep(0.02)  # ~50 msg/s per client

        async def receiver(phone, expected, out):
            while len(out) < expected:
                t1, frame = await asyncio.wait_for(phone.inbox.get(), 20)
                out.append((t1, frame["id"]))

        received = [[] for _ in phones]
        start = time.perf_counter()
        await asyncio.gather(*(sender(i) for i in range(n)), *(receiver(p, per_client, received[i]) for i, p in enumerate(phones)))
        elapsed = time.perf_counter() - start

        latencies = [(t1 - sent_at[mid]) * 1000 for r in received for t1, mid in r]
        for p in phones:
            await p.close()
        s = stats(latencies)
        return {"clients": n, "messages": len(latencies), "throughput_msg_s": round(len(latencies) / elapsed, 1), **{k: round(v, 2) for k, v in s.items() if k != "n"}}


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--protocol", choices=["ws", "http"], default="ws")
    p.add_argument("--clients", type=int, nargs="+", default=[2, 5, 10, 20, 40])
    p.add_argument("--messages", type=int, default=20, help="messages each client sends")
    args = p.parse_args()

    rows = [await one_round(args.url, args.protocol, n, args.messages) for n in args.clients]
    print(f"\nScalability over {args.protocol}, {args.messages} messages per client (latency in ms)\n")
    print("| clients | messages | throughput msg/s | mean | median | p95 | max |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['clients']} | {r['messages']} | {r['throughput_msg_s']} | {r['mean']} | {r['median']} | {r['p95']} | {r['max']} |")

    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"scalability_{args.protocol}.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"\nSaved {out}")


if __name__ == "__main__":
    asyncio.run(main())
