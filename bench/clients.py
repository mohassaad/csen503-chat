"""Shared load-test clients for the benchmarks (owner: Mostafa). Hand-written like the server.

Phone: one simulated phone on WebSocket ('ws') or SSE+POST ('sse'). It counts bytes in and out, and calls
on_msg(frame, receive_time) for every message and on_ack(frame, receive_time) for every ack.
Run the benchmarks from the repo root:  python bench/latency.py --spawn
"""
import asyncio
import base64
import json
import os
import random
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from server.transport import websocket_proto as ws  # noqa: E402


class Server:
    """Starts `python -m server.main` on a free port with a temporary database (use with --spawn)."""
    def __init__(self, port=8765):
        self.port = port
        self.tmp = tempfile.TemporaryDirectory()
        env = {**os.environ, "PORT": str(port), "CHAT_DB": os.path.join(self.tmp.name, "bench.db"), "PYTHONPATH": ROOT}
        self.proc = subprocess.Popen([sys.executable, "-m", "server.main"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.2)

    def stop(self):
        self.proc.terminate(); self.proc.wait(); self.tmp.cleanup()


def cpu_seconds(pid):
    """User+system CPU time of a process from /proc (Linux)."""
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")


async def http(host, port, method, path, body=None, headers=None):
    r, w = await asyncio.open_connection(host, port)
    data = json.dumps(body).encode() if body is not None else b""
    h = {"Host": host, "Content-Length": str(len(data)), "Connection": "close", **(headers or {})}
    w.write((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode() + data)
    resp = await r.read(); w.close()
    head, _, rest = resp.partition(b"\r\n\r\n")
    return int(head.split(b" ")[1]), json.loads(rest) if rest[:1] == b"{" else rest


async def account(host, port, name, password="benchpass1"):
    await http(host, port, "POST", "/api/register", {"user": name, "password": password})
    s, b = await http(host, port, "POST", "/api/login", {"user": name, "password": password})
    assert s == 200, b
    return b["token"]


async def accounts(host, port, names, parallel=16):
    sem = asyncio.Semaphore(parallel)
    async def one(n):
        async with sem:
            return await account(host, port, n)
    return dict(zip(names, await asyncio.gather(*[one(n) for n in names])))


class Phone:
    def __init__(self, host, port, token, protocol="ws", on_msg=None, on_ack=None):
        self.host, self.port, self.token, self.protocol = host, port, token, protocol
        self.on_msg, self.on_ack = on_msg, on_ack
        self.tx = self.rx = 0
        self.ready = asyncio.Event()
        self._task = None

    async def connect(self, last_seq=0):
        if self.protocol == "ws":
            r, w = await asyncio.open_connection(self.host, self.port)
            key = base64.b64encode(os.urandom(16)).decode()
            req = (f"GET /ws HTTP/1.1\r\nHost: {self.host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode()
            w.write(req); self.tx += len(req)
            self.rx += len(await r.readuntil(b"\r\n\r\n"))
            self.r, self.w = r, w
            self._send_ws({"t": "hello", "token": self.token, "lastSeq": last_seq})
            self._task = asyncio.create_task(self._read_ws())
        else:
            r, w = await asyncio.open_connection(self.host, self.port)
            req = f"GET /events?token={self.token}&lastSeq={last_seq} HTTP/1.1\r\nHost: {self.host}\r\n\r\n".encode()
            w.write(req); self.tx += len(req)
            self.rx += len(await r.readuntil(b"\r\n\r\n"))
            self.r, self.w = r, w
            self.pr, self.pw = await asyncio.open_connection(self.host, self.port)    # keep-alive connection for POST
            self._task = asyncio.create_task(self._read_sse())
        await asyncio.wait_for(self.ready.wait(), 20)

    def _send_ws(self, frame):
        data = ws.encode_frame(json.dumps(frame, separators=(",", ":")).encode(), mask=True)
        self.w.write(data); self.tx += len(data)

    def _got(self, f):
        now = time.perf_counter()
        t = f.get("t")
        if t == "synced":
            self.ready.set()
        elif t == "msg" and self.on_msg:
            self.on_msg(f, now)
        elif t == "ack" and self.on_ack:
            self.on_ack(f, now)

    async def _read_ws(self):
        try:
            while True:
                b0, b1 = await self.r.readexactly(2); n = b1 & 0x7F; self.rx += 2
                if n == 126: n = int.from_bytes(await self.r.readexactly(2), "big"); self.rx += 2
                elif n == 127: n = int.from_bytes(await self.r.readexactly(8), "big"); self.rx += 8
                data = await self.r.readexactly(n); self.rx += n
                if b0 & 0x0F == 1: self._got(json.loads(data))
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.CancelledError):
            pass

    async def _read_sse(self):
        buf = b""
        try:
            while True:
                chunk = await self.r.read(65536)
                if not chunk: return
                self.rx += len(chunk); buf += chunk
                while b"\n\n" in buf:
                    ev, buf = buf.split(b"\n\n", 1)
                    if ev.startswith(b"data: "): self._got(json.loads(ev[6:]))
        except (ConnectionError, asyncio.CancelledError):
            pass

    async def send(self, frame):
        """WebSocket: write one frame (ack arrives as a frame). SSE: POST and read the ack from the reply."""
        if self.protocol == "ws":
            self._send_ws(frame); return
        body = json.dumps(frame, separators=(",", ":")).encode()
        req = (f"POST /api/send HTTP/1.1\r\nHost: {self.host}\r\nAuthorization: Bearer {self.token}\r\n"
               f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
        self.pw.write(req); self.tx += len(req)
        head = await self.pr.readuntil(b"\r\n\r\n"); self.rx += len(head)
        n = int([l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length")][0].split(b":")[1])
        data = await self.pr.readexactly(n); self.rx += n
        self._got(json.loads(data))

    def close(self):
        if self._task: self._task.cancel()
        for w in (getattr(self, "w", None), getattr(self, "pw", None)):
            if w: w.close()


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else float("nan")


def summary(ms):
    return {"avg_ms": sum(ms) / len(ms) if ms else float("nan"), "p50_ms": pct(ms, .5), "p95_ms": pct(ms, .95), "p99_ms": pct(ms, .99), "max_ms": max(ms) if ms else float("nan")}


async def run_pairs(host, port, protocol, pairs, rate, seconds, size=100, prefix=None, pid=None):
    """`pairs` sender->receiver phone pairs, each sender sending `rate` msgs/s for `seconds`.
    Latency = receiver time minus the sender's perf_counter stamp at the start of the body (same machine, same clock;
    the server keeps `ts` as whole milliseconds, which is too coarse).
    Returns delivered/sent counts, latency summary, ack round trip, bytes, and server CPU if pid is given."""
    prefix = prefix or "b" + "".join(random.choices("abcdefghijklmnopqrstuvwxyz", k=5))
    names = [f"{prefix}s{i}" for i in range(pairs)] + [f"{prefix}r{i}" for i in range(pairs)]
    toks = await accounts(host, port, names)
    lat, rtt, sent, got_ids = [], [], [0], set()
    sent_at = {}
    def on_msg(f, now):
        if f["cid"] not in got_ids:
            got_ids.add(f["cid"]); lat.append((now - float(f["body"].split("|", 1)[0])) * 1e3)
    def on_ack(f, now):
        t0 = sent_at.get(f["cid"])
        if t0 is not None: rtt.append((now - t0) * 1e3)
    recv = [Phone(host, port, toks[f"{prefix}r{i}"], protocol, on_msg=on_msg) for i in range(pairs)]
    send = [Phone(host, port, toks[f"{prefix}s{i}"], protocol, on_ack=on_ack) for i in range(pairs)]
    await asyncio.gather(*[p.connect() for p in recv + send])
    for p in recv + send: p.tx = p.rx = 0
    c0 = cpu_seconds(pid) if pid else None; t_start = time.perf_counter()
    async def sender(i):
        await asyncio.sleep(random.random() / rate)
        a, b = f"{prefix}s{i}", f"{prefix}r{i}"
        chat = "dm:" + "|".join(sorted((a, b)))
        end = time.perf_counter() + seconds; k = 0
        while time.perf_counter() < end:
            cid = f"{a}-{k}"; k += 1; now = time.perf_counter()
            sent_at[cid] = now; sent[0] += 1
            await send[i].send({"t": "msg", "cid": cid, "chat": chat, "body": (repr(now) + "|").ljust(size, "x"), "enc": False, "ts": int(now * 1000)})
            await asyncio.sleep(max(0, 1 / rate - (time.perf_counter() - now)))
    await asyncio.gather(*[sender(i) for i in range(pairs)])
    await asyncio.sleep(1.0)
    wall = time.perf_counter() - t_start
    out = {"protocol": protocol, "pairs": pairs, "rate_per_pair": rate, "sent": sent[0], "delivered": len(got_ids),
           **summary(lat), "ack_rtt_p50_ms": pct(rtt, .5), "ack_rtt_p99_ms": pct(rtt, .99),
           "bytes_per_msg": sum(p.tx + p.rx for p in recv + send) / max(1, sent[0])}
    if pid: out["server_cpu_pct"] = (cpu_seconds(pid) - c0) / wall * 100; out["server_cpu_us_per_msg"] = (cpu_seconds(pid) - c0) * 1e6 / max(1, sent[0])
    for p in recv + send: p.close()
    return out


def append_csv(path, row):
    import csv
    new = not os.path.exists(path)
    with open(path, "a", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(row)); 
        if new: wr.writeheader()
        wr.writerow(row)
