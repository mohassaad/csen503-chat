"""End to end over real sockets: real Router + ChatService + SQLite (the pieces merged together).
Register, login, chat over WebSocket and SSE+POST, go offline, catch up with 0 lost and 0 duplicated."""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server", "transport", "tests"))
from proto_helpers import WsClient, http_request  # noqa: E402
from server.main import build  # noqa: E402
from server.transport import tcp_server  # noqa: E402


async def boot(tmp):
    store, service, router = build(os.path.join(tmp, "t.db"), static_dir=tmp)
    server = await asyncio.start_server(router.handle, "127.0.0.1", 0, limit=2 ** 20)
    return server, server.sockets[0].getsockname()[1], store, service, router


async def account(port, name):
    s, b = await http_request(port, "POST", "/api/register", {"user": name, "password": "secret1"})
    assert s == 200, b
    s, b = await http_request(port, "POST", "/api/login", {"user": name, "password": "secret1"})
    assert s == 200 and b["token"], b
    return b["token"]


async def recv_until(c, t, timeout=5):
    """Collect frames until one of type t arrives; return all."""
    out = []
    while True:
        f = await c.recv(timeout)
        out.append(f)
        if isinstance(f, dict) and f["t"] == t:
            return out


async def read_sse_frames(r, until_t, timeout=5):
    out, buf = [], b""
    async def go():
        nonlocal buf
        while True:
            buf += await r.read(65536)
            while b"\n\n" in buf:
                ev, buf = buf.split(b"\n\n", 1)
                if ev.startswith(b"data: "):
                    f = json.loads(ev[6:]); out.append(f)
                    if f["t"] == until_t: return out
    return await asyncio.wait_for(go(), timeout)


def test_chat_offline_catch_up_dedupe_and_sse():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            server, port, store, service, router = await boot(tmp)
            try:
                tok_s, tok_a = await account(port, "sara"), await account(port, "ali")
                # bad token is refused
                bad = await WsClient.connect(port, {"t": "hello", "token": "nope", "lastSeq": 0})
                assert (await bad.recv())["code"] == "bad_token"

                a = await WsClient.connect(port, {"t": "hello", "token": tok_s, "lastSeq": 0})
                b = await WsClient.connect(port, {"t": "hello", "token": tok_a, "lastSeq": 0})
                await recv_until(a, "synced"); await recv_until(b, "synced")
                chat = "dm:ali|sara"
                a.send({"t": "msg", "cid": "s-1", "chat": chat, "body": "hello ali", "enc": False, "ts": 1})
                ack = (await recv_until(a, "ack"))[-1]
                got = (await recv_until(b, "msg"))[-1]
                assert ack["cid"] == "s-1" and got["body"] == "hello ali" and got["seq"] == ack["seq"] and got["from"] == "sara"
                last_seen = got["seq"]

                # a retry with the same cid is stored once and gets the same ack
                a.send({"t": "msg", "cid": "s-1", "chat": chat, "body": "hello ali", "enc": False, "ts": 1})
                again = (await recv_until(a, "ack"))[-1]
                assert again["seq"] == ack["seq"]

                # ali goes offline (airplane mode); sara sends 3 messages
                b.w.transport.abort()
                for i in range(3):
                    a.send({"t": "msg", "cid": f"s-{i + 2}", "chat": chat, "body": f"m{i}", "enc": False, "ts": 2})
                    await recv_until(a, "ack")

                # ali comes back on SSE with his last number: gets exactly the 3 missed, then synced, no duplicate of s-1
                r, w = await asyncio.open_connection("127.0.0.1", port)
                w.write(f"GET /events?token={tok_a}&lastSeq={last_seen} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
                await r.readuntil(b"\r\n\r\n")
                frames = await read_sse_frames(r, "synced")
                bodies = [f["body"] for f in frames if f["t"] == "msg"]
                assert bodies == ["m0", "m1", "m2"], frames

                # ali answers by POST; sara receives it live
                s, ack2 = await http_request(port, "POST", "/api/send", {"t": "msg", "cid": "a-1", "chat": chat, "body": "back", "enc": False, "ts": 3},
                                             {"Authorization": f"Bearer {tok_a}"})
                assert s == 200 and ack2["t"] == "ack" and ack2["cid"] == "a-1"
                live = (await recv_until(a, "msg"))[-1]
                assert live["body"] == "back" and live["from"] == "ali"
                s, dup = await http_request(port, "POST", "/api/send", {"t": "msg", "cid": "a-1", "chat": chat, "body": "back", "enc": False, "ts": 3},
                                            {"Authorization": f"Bearer {tok_a}"})
                assert dup["seq"] == ack2["seq"]

                # metrics endpoint is served by the same router
                w.close()
            finally:
                server.close(); router.shutdown(); await service.aclose()
    asyncio.run(go())


def test_group_and_big_encrypted_body():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            server, port, store, service, router = await boot(tmp)
            try:
                toks = {n: await account(port, n) for n in ("sara", "ali", "omar")}
                cs = {}
                for n, t in toks.items():
                    cs[n] = await WsClient.connect(port, {"t": "hello", "token": t, "lastSeq": 0})
                    await recv_until(cs[n], "synced")
                cs["sara"].send({"t": "group.create", "cid": "g1", "name": "team", "members": ["ali", "omar"]})
                grp = (await recv_until(cs["sara"], "group"))[-1]
                chat = grp["chat"]
                big = "A" * 100_000
                cs["sara"].send({"t": "msg", "cid": "g-1", "chat": chat, "body": big, "enc": True, "ts": 1})
                for n in ("ali", "omar"):
                    m = (await recv_until(cs[n], "msg", 8))[-1]
                    assert m["body"] == big and m["enc"] is True and m["chat"] == chat
            finally:
                server.close(); router.shutdown(); await service.aclose()
    asyncio.run(go())


def test_1000_messages_with_random_drops_over_real_sockets():
    import random
    async def go():
        rnd = random.Random(7)
        with tempfile.TemporaryDirectory() as tmp:
            server, port, store, service, router = await boot(tmp)
            try:
                tok = {n: await account(port, n) for n in ("sara", "ali")}
                chat, held, sent_ids = "dm:ali|sara", {"sara": {}, "ali": {}}, {"sara": set(), "ali": set()}
                last = {"sara": 0, "ali": 0}
                conns = {}

                async def connect(n):
                    c = await WsClient.connect(port, {"t": "hello", "token": tok[n], "lastSeq": last[n]})
                    conns[n] = c
                    return c

                async def drain(n, until_synced=False):
                    """Read what is waiting on n's connection; keep msgs by seq (a duplicate would show as count > 1)."""
                    c = conns[n]
                    while True:
                        try:
                            f = await c.recv(0.05 if not until_synced else 5)
                        except asyncio.TimeoutError:
                            return
                        if isinstance(f, dict) and f["t"] == "msg":
                            held[n].setdefault(f["seq"], []).append(f["cid"]); last[n] = max(last[n], f["seq"])
                        elif isinstance(f, dict) and f["t"] == "ack":
                            sent_ids[n].add(f["cid"])
                        if until_synced and isinstance(f, dict) and f["t"] == "synced":
                            return

                for n in conns or ("sara", "ali"):
                    await connect(n); await drain(n, True)
                N = 1000
                for i in range(N):
                    n = rnd.choice(("sara", "ali")); other = "ali" if n == "sara" else "sara"
                    if rnd.random() < 0.08:                              # the other phone drops and reconnects
                        await drain(other)                                # collect its acks first
                        conns[other].w.transport.abort(); await asyncio.sleep(0)
                        await connect(other); await drain(other, True)
                    conns[n].send({"t": "msg", "cid": f"{n}-{i}", "chat": chat, "body": "x", "enc": False, "ts": i})
                    if i % 20 == 19:
                        await drain("sara"); await drain("ali")
                await drain("sara"); await drain("ali")
                for n in ("sara", "ali"):
                    conns[n].w.transport.abort(); await connect(n); await drain(n, True)
                for n, other in (("sara", "ali"), ("ali", "sara")):
                    sent = {c for c in sent_ids[n]}
                    got = [cid for cids in held[other].values() for cid in cids if cid.startswith(n + "-")]   # (own messages come back too: other devices)
                    assert set(got) == sent, (n, len(sent), len(set(got)))          # 0 lost
                    assert len(got) == len(set(got)), "duplicate shown"             # 0 shown twice
                    assert len(sent) > 100
            finally:
                server.close(); router.shutdown(); await service.aclose()
    asyncio.run(go())
