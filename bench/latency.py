"""Owner: Mostafa. Latency, sender to receiver (decision D2 metric 1).

    python bench/latency.py --spawn                         # starts its own server on :8765
    python bench/latency.py --host 192.168.1.5 --port 8000  # an already running laptop server

Measures, for one sender and one receiver: average, p50, p95, p99 and max latency, and the ack round trip.
Both phones run on THIS machine, so the clock is shared. For a real phone use the ack round trip
(sender clock only). Rows are appended to bench/results/latency.csv.
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clients  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--protocol", choices=["ws", "sse"], default="ws")
    ap.add_argument("--count", type=int, default=1000, help="messages to send"); ap.add_argument("--rate", type=float, default=50)
    ap.add_argument("--size", type=int, default=100); ap.add_argument("--spawn", action="store_true")
    a = ap.parse_args()
    srv = clients.Server() if a.spawn else None
    port = srv.port if srv else a.port
    try:
        row = await clients.run_pairs(a.host, port, a.protocol, 1, a.rate, a.count / a.rate, a.size, pid=srv.proc.pid if srv else None)
    finally:
        if srv: srv.stop()
    row = {k: round(v, 3) if isinstance(v, float) else v for k, v in row.items()}
    print(row)
    clients.append_csv(os.path.join(clients.ROOT, "bench", "results", "latency.csv"), row)


if __name__ == "__main__":
    asyncio.run(main())
