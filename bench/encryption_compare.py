"""Owner: Omar. Encrypted vs unencrypted messages (decision D2, extra-feature metric).

Sends N messages from phone A to phone B over WebSocket, once in plain text and once encrypted the
same way the phones do it (contract section 6: TweetNaCl secretbox = XSalsa20-Poly1305, key from
repeated SHA-512 with the chat id as salt, body = base64(nonce) "." base64(ciphertext+tag)).
For each message it times: encrypt -> send -> B receives -> B decrypts (end-to-end latency), and the
ack round trip at A. It also reports body and frame sizes, and the local crypto cost alone.

    python bench/encryption_compare.py                       # server on localhost:8000, 1,000 messages
    python bench/encryption_compare.py --host 192.168.1.5 --count 500 --size 200
    python bench/encryption_compare.py --offline             # crypto cost and sizes only, no server

Needs PyNaCl for secretbox (pip install pynacl); everything else is the standard library, and the
WebSocket client is hand-written like the server. Results are appended to bench/results/encryption.csv.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import hashlib
import json
import os
import secrets
import statistics
import struct
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

try:
    import nacl.secret
    import nacl.utils
except ImportError:  # pragma: no cover
    sys.exit("PyNaCl is needed for secretbox: pip install pynacl")

RESULTS = Path(__file__).with_name("results")
KDF_ROUNDS = 5000  # must match client/src/crypto/e2ee.js
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


# --------------------------------------------------------------------------------------------
# Crypto: byte-for-byte the same as the phones
# --------------------------------------------------------------------------------------------


def derive_key(passphrase: str, chat: str) -> bytes:
    digest = hashlib.sha512(f"csen503:{chat}:{passphrase}".encode()).digest()
    for _ in range(KDF_ROUNDS):
        digest = hashlib.sha512(digest).digest()
    return digest[:32]


def encrypt(box: nacl.secret.SecretBox, text: str) -> str:
    nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
    sealed = box.encrypt(text.encode(), nonce).ciphertext
    return f"{base64.b64encode(nonce).decode()}.{base64.b64encode(sealed).decode()}"


def decrypt(box: nacl.secret.SecretBox, body: str) -> str:
    nonce, sealed = (base64.b64decode(part) for part in body.split("."))
    return box.decrypt(sealed, nonce).decode()


# --------------------------------------------------------------------------------------------
# Minimal hand-written WebSocket client (RFC 6455): masked text frames out, any frames in
# --------------------------------------------------------------------------------------------


class Phone:
    def __init__(self, name: str):
        self.name = name
        self.reader: asyncio.StreamReader
        self.writer: asyncio.StreamWriter
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.bytes_out = 0
        self.bytes_in = 0

    async def connect(self, host: str, port: int, token: str) -> None:
        self.reader, self.writer = await asyncio.open_connection(host, port)
        key = base64.b64encode(os.urandom(16)).decode()
        self.writer.write(
            (
                f"GET /ws HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = await self.reader.readuntil(b"\r\n\r\n")
        expected = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        if b" 101 " not in head.split(b"\r\n", 1)[0] or expected.encode() not in head:
            raise RuntimeError(f"WebSocket handshake failed: {head[:200]!r}")
        self.reader_task = asyncio.create_task(self._read_loop())
        await self.send({"t": "hello", "token": token, "lastSeq": 0})
        while (await self.next_frame(10))["t"] != "synced":
            pass

    async def send(self, frame: dict) -> int:
        payload = json.dumps(frame, separators=(",", ":")).encode()
        n = len(payload)
        head = bytes([0x81])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack("!Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        data = head + mask + masked
        self.writer.write(data)
        await self.writer.drain()
        self.bytes_out += len(data)
        return n

    async def _read_frame(self) -> tuple[int, bytes]:
        b1, b2 = await self.reader.readexactly(2)
        n = b2 & 0x7F
        if n == 126:
            (n,) = struct.unpack("!H", await self.reader.readexactly(2))
        elif n == 127:
            (n,) = struct.unpack("!Q", await self.reader.readexactly(8))
        mask = await self.reader.readexactly(4) if b2 & 0x80 else None
        data = await self.reader.readexactly(n)
        if mask:
            data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.bytes_in += 2 + n
        return b1, data

    async def _read_loop(self) -> None:
        parts: list[bytes] = []
        try:
            while True:
                b1, data = await self._read_frame()
                opcode = b1 & 0x0F
                if opcode == 0x9:  # ping -> pong (masked, as a client must)
                    mask = os.urandom(4)
                    self.writer.write(bytes([0x8A, 0x80 | len(data)]) + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))
                    continue
                if opcode == 0x8:
                    break
                if opcode in (0x1, 0x2, 0x0):
                    parts.append(data)
                    if b1 & 0x80:  # FIN: the whole (possibly fragmented) message is here
                        await self.inbox.put((time.perf_counter(), json.loads(b"".join(parts))))
                        parts = []
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    async def next_frame(self, timeout: float) -> dict:
        return (await asyncio.wait_for(self.inbox.get(), timeout))[1]

    async def close(self) -> None:
        self.reader_task.cancel()
        self.writer.close()


# --------------------------------------------------------------------------------------------
# Measurement
# --------------------------------------------------------------------------------------------


def post(base: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as e:  # an err frame comes back with a 4xx status
        return json.loads(e.read() or b"{}")


def account(base: str, user: str, password: str) -> str:
    post(base, "/api/register", {"user": user, "password": password})
    res = post(base, "/api/login", {"user": user, "password": password})
    if "token" not in res:
        raise RuntimeError(f"login failed for {user}: {res}")
    return res["token"]


def summary(samples: list[float]) -> dict:
    s = sorted(samples)
    pick = lambda q: s[min(len(s) - 1, int(q * len(s)))]  # noqa: E731
    return {"mean": statistics.fmean(s), "p50": pick(0.50), "p95": pick(0.95), "p99": pick(0.99)}


async def run_mode(a: Phone, b: Phone, chat: str, box, count: int, text: str, encrypted: bool, tag: str) -> dict:
    e2e, ack_rtt, frame_bytes, body_bytes = [], [], 0, 0
    acks: dict[str, float] = {}
    for i in range(count):
        cid = f"{a.name}-{tag}-{i}"
        t0 = time.perf_counter()
        body = encrypt(box, text) if encrypted else text
        frame_bytes += await a.send({"t": "msg", "cid": cid, "chat": chat, "body": body, "enc": encrypted, "ts": int(time.time() * 1000)})
        body_bytes += len(body.encode())
        # B receives and decrypts
        while True:
            t_rx, frame = await asyncio.wait_for(b.inbox.get(), 10)
            if frame.get("t") == "msg" and frame.get("cid") == cid:
                break
        plain = decrypt(box, frame["body"]) if encrypted else frame["body"]
        assert plain == text, "round trip changed the message"
        e2e.append((time.perf_counter() - t0) * 1000)
        # A's ack (usually already queued)
        while cid not in acks:
            t_ack, f = await asyncio.wait_for(a.inbox.get(), 10)
            if f.get("t") == "ack":
                acks[f["cid"]] = t_ack
        ack_rtt.append((acks.pop(cid) - t0) * 1000)
    return {
        "e2e": summary(e2e),
        "ack": summary(ack_rtt),
        "body_bytes": body_bytes / count,
        "frame_bytes": frame_bytes / count,
    }


def crypto_only(box, count: int, text: str) -> dict:
    t0 = time.perf_counter()
    bodies = [encrypt(box, text) for _ in range(count)]
    t1 = time.perf_counter()
    for body in bodies:
        decrypt(box, body)
    t2 = time.perf_counter()
    return {"encrypt_us": (t1 - t0) / count * 1e6, "decrypt_us": (t2 - t1) / count * 1e6, "body_bytes": len(bodies[0])}


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--count", type=int, default=1000)
    p.add_argument("--size", type=int, default=100, help="plaintext size in bytes")
    p.add_argument("--offline", action="store_true", help="measure crypto cost and sizes only, no server")
    args = p.parse_args()

    text = ("hello from csen503 " * (args.size // 19 + 1))[: args.size]
    rid = secrets.token_hex(3)
    ua, ub = f"enc_a_{rid}", f"enc_b_{rid}"
    chat = "dm:" + "|".join(sorted([ua, ub]))

    t0 = time.perf_counter()
    key = derive_key("correct horse battery staple", chat)
    kdf_ms = (time.perf_counter() - t0) * 1000
    box = nacl.secret.SecretBox(key)
    local = crypto_only(box, args.count, text)

    print(f"Plaintext {args.size} B, {args.count} messages")
    print(f"Key derivation ({KDF_ROUNDS} x SHA-512, once per chat): {kdf_ms:.1f} ms")
    print(f"Crypto only: encrypt {local['encrypt_us']:.1f} us, decrypt {local['decrypt_us']:.1f} us per message")
    print(f"Body size: plain {len(text.encode())} B, encrypted {local['body_bytes']} B (+{local['body_bytes'] - len(text.encode())} B)")

    row = {
        "when": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": args.count,
        "size": args.size,
        "kdf_ms": round(kdf_ms, 2),
        "encrypt_us": round(local["encrypt_us"], 2),
        "decrypt_us": round(local["decrypt_us"], 2),
    }

    if not args.offline:
        base = f"http://{args.host}:{args.port}"
        a, b = Phone(ua), Phone(ub)
        await a.connect(args.host, args.port, account(base, ua, "bench-pass-1"))
        await b.connect(args.host, args.port, account(base, ub, "bench-pass-1"))
        results = {}
        for mode, enc in (("plain", False), ("encrypted", True)):
            results[mode] = r = await run_mode(a, b, chat, box, args.count, text, enc, mode)
            print(
                f"\n{mode:>9}: end-to-end mean {r['e2e']['mean']:.3f} ms  p50 {r['e2e']['p50']:.3f}  p95 {r['e2e']['p95']:.3f}  p99 {r['e2e']['p99']:.3f}"
                f"\n{'':>9}  ack round trip mean {r['ack']['mean']:.3f} ms  p95 {r['ack']['p95']:.3f}"
                f"\n{'':>9}  body {r['body_bytes']:.0f} B, msg frame {r['frame_bytes']:.0f} B"
            )
            for k in ("mean", "p50", "p95", "p99"):
                row[f"{mode}_e2e_{k}_ms"] = round(r["e2e"][k], 3)
            row[f"{mode}_ack_mean_ms"] = round(r["ack"]["mean"], 3)
            row[f"{mode}_body_bytes"] = round(r["body_bytes"], 1)
            row[f"{mode}_frame_bytes"] = round(r["frame_bytes"], 1)
        pl, en = results["plain"], results["encrypted"]
        print(
            f"\nEncryption adds {en['e2e']['mean'] - pl['e2e']['mean']:+.3f} ms per message end to end "
            f"and {en['frame_bytes'] - pl['frame_bytes']:+.0f} B per frame ({en['frame_bytes'] / pl['frame_bytes'] - 1:+.0%})."
        )
        await a.close()
        await b.close()

    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / ("encryption_offline.csv" if args.offline else "encryption.csv")
    new = not out.exists()
    with out.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)
    print(f"\nSaved to {out}")


if __name__ == "__main__":
    asyncio.run(main())
