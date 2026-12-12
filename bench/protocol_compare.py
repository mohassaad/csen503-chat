"""Owner: Mostafa. WebSocket vs SSE+POST (decision D2 metric 2).

    python bench/protocol_compare.py --spawn

Same load on both protocols: latency (p50, p99), ack round trip, bytes per message (both directions, headers
included), server CPU per message, and delivered/sent. Rows go to bench/results/protocol_compare.csv.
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
    ap.add_argument("--pairs", type=int, default=20); ap.add_argument("--rate", type=float, default=5)
    ap.add_argument("--seconds", type=float, default=10); ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--spawn", action="store_true")
    a = ap.parse_args()
    srv = clients.Server() if a.spawn else None
    port = srv.port if srv else a.port
    rows = []
    try:
        for rep in range(a.repeat):
            for proto in ("ws", "sse"):                       # alternate so drift hits both equally
                r = await clients.run_pairs(a.host, port, proto, a.pairs, a.rate, a.seconds, pid=srv.proc.pid if srv else None)
                r["run"] = rep + 1; rows.append(r)
                print({k: round(v, 3) if isinstance(v, float) else v for k, v in r.items()}, flush=True)
    finally:
        if srv: srv.stop()
    print("\nmedian of runs:")
    for proto in ("ws", "sse"):
        rs = sorted((r for r in rows if r["protocol"] == proto), key=lambda r: r["p50_ms"])
        m = rs[len(rs) // 2]
        print(f"  {proto:4} p50 {m['p50_ms']:.2f} ms  p99 {m['p99_ms']:.2f} ms  ack {m['ack_rtt_p50_ms']:.2f} ms  "
              f"{m['bytes_per_msg']:.0f} B/msg  cpu {m.get('server_cpu_us_per_msg', float('nan')):.0f} us/msg  delivered {m['delivered']}/{m['sent']}")
    for r in rows:
        clients.append_csv(os.path.join(clients.ROOT, "bench", "results", "protocol_compare.csv"), {k: round(v, 3) if isinstance(v, float) else v for k, v in r.items()})


if __name__ == "__main__":
    asyncio.run(main())
