"""Owner: Mostafa. Performance vs number of connections (decision D2 metric 3).

    python bench/scalability.py --spawn                  # 10, 50, 100, 250, 500 clients (half senders, half receivers)

Each sender sends 2 msgs/s for 8 s. Reports delivered/sent, p50 and p99 latency, server CPU per message and
the server's memory after the run. Rows go to bench/results/scalability.csv.
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clients  # noqa: E402


def rss_kb(pid):
    for line in open(f"/proc/{pid}/status"):
        if line.startswith("VmRSS"): return int(line.split()[1])


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--clients", type=int, nargs="+", default=[10, 50, 100, 250, 500])
    ap.add_argument("--protocol", choices=["ws", "sse"], default="ws"); ap.add_argument("--rate", type=float, default=2)
    ap.add_argument("--seconds", type=float, default=8); ap.add_argument("--spawn", action="store_true")
    a = ap.parse_args()
    srv = clients.Server() if a.spawn else None
    port = srv.port if srv else a.port
    pid = srv.proc.pid if srv else None
    try:
        for n in a.clients:
            r = await clients.run_pairs(a.host, port, a.protocol, n // 2, a.rate, a.seconds, pid=pid)
            r["clients"] = n
            if pid: r["server_rss_mb"] = rss_kb(pid) / 1024
            r = {k: round(v, 3) if isinstance(v, float) else v for k, v in r.items()}
            print(r, flush=True)
            clients.append_csv(os.path.join(clients.ROOT, "bench", "results", "scalability.csv"), r)
    finally:
        if srv: srv.stop()


if __name__ == "__main__":
    asyncio.run(main())
