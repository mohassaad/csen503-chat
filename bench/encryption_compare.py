"""Additional-feature metric: encrypted vs unencrypted messages.

Uses the same cipher as the phones (XSalsa20-Poly1305 secretbox, here from PyNaCl) and the same
wire format (base64 nonce "." base64 ciphertext). For each mode we send N messages A -> B over the
chosen protocol and time send -> receive -> readable plaintext, so the cost of encrypting and
decrypting is included. We also report how much bigger the body gets.

    python -m bench.encryption_compare --protocol ws --count 100 --size 100

Saved to bench/results/encryption.csv.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import time
from pathlib import Path

import aiohttp
import nacl.secret
import nacl.utils

from .clients import make_phone, run_id, stats

RESULTS = Path(__file__).with_name("results")


def encrypt(box: nacl.secret.SecretBox, text: str) -> str:
    nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
    sealed = box.encrypt(text.encode(), nonce).ciphertext
    return f"{base64.b64encode(nonce).decode()}.{base64.b64encode(sealed).decode()}"


def decrypt(box: nacl.secret.SecretBox, body: str) -> str:
    nonce, sealed = (base64.b64decode(part) for part in body.split("."))
    return box.decrypt(sealed, nonce).decode()


async def measure(url, protocol, count, size, encrypted) -> tuple[list[float], int]:
    box = nacl.secret.SecretBox(nacl.utils.random(nacl.secret.SecretBox.KEY_SIZE))
    text = "x" * size
    async with aiohttp.ClientSession() as session:
        rid = run_id()
        a = await make_phone(protocol, session, url, f"enc_a_{rid}")
        b = await make_phone(protocol, session, url, f"enc_b_{rid}")
        samples, wire_size = [], 0
        for _ in range(count):
            t0 = time.perf_counter()
            body = encrypt(box, text) if encrypted else text
            wire_size = len(body.encode())
            mid = await a.send(b.name, body, enc=encrypted)
            while True:
                _, frame = await asyncio.wait_for(b.inbox.get(), 10)
                if frame["id"] == mid:
                    break
            plain = decrypt(box, frame["body"]) if encrypted else frame["body"]
            assert plain == text
            samples.append((time.perf_counter() - t0) * 1000)
        await a.close()
        await b.close()
        return samples, wire_size


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--protocol", choices=["ws", "http"], default="ws")
    p.add_argument("--count", type=int, default=100)
    p.add_argument("--size", type=int, default=100, help="plaintext size in bytes")
    args = p.parse_args()

    rows = []
    for encrypted in (False, True):
        samples, wire = await measure(args.url, args.protocol, args.count, args.size, encrypted)
        s = stats(samples)
        rows.append({"mode": "encrypted" if encrypted else "plain", "body_bytes": wire, **{k: round(v, 2) for k, v in s.items()}})

    print(f"\nEncrypted vs plain over {args.protocol}, {args.count} messages, {args.size} B plaintext (ms, incl. crypto)\n")
    print("| mode | body bytes on wire | n | mean | median | p95 |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['mode']} | {r['body_bytes']} | {r['n']} | {r['mean']} | {r['median']} | {r['p95']} |")

    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / "encryption.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"\nSaved {out}")


if __name__ == "__main__":
    asyncio.run(main())
