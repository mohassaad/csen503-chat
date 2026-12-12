"""Shared test helpers (Ahmed): a fake chat handler, a fake auth, a started server and raw clients."""
import asyncio
import base64
import json
import os
import re

from server.transport import websocket_proto as ws
from server.transport.router import Router


class FakeAuth:
    """Same shape as ChatService's account calls: frames in, frames out."""
    def __init__(self):
        self.users, self.tokens = {}, {"tok-sara": "sara", "tok-ali": "ali"}

    def register(self, user, password):
        if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", user) or len(password) < 6:
            return {"t": "err", "code": "bad_frame", "msg": "username 3-20 letters, digits or _; password at least 6"}
        if user in self.users:
            return {"t": "err", "code": "bad_frame", "msg": "username is already taken"}
        self.users[user] = password
        return {"ok": True}

    def login(self, user, password):
        if self.users.get(user) == password:
            self.tokens[f"tok-{user}"] = user
            return {"token": f"tok-{user}", "user": user}
        return {"t": "err", "code": "bad_frame", "msg": "wrong username or password"}

    def user_for_token(self, token):
        return self.tokens.get(token)


class FakeHandler:
    """Acks every msg with seq = counter and forwards it to every other connected user."""
    def __init__(self):
        self.conns, self.seq, self.events, self.received = {}, 0, [], []

    def on_connect(self, conn, user, last_seq):
        self.conns[id(conn)] = conn
        self.events.append(("connect", user, conn.protocol, last_seq))
        conn.send({"t": "welcome", "user": user, "chats": []})

    def on_message(self, conn, frame):
        self.received.append(frame)
        if frame["t"] == "msg":
            self.seq += 1
            for c in list(self.conns.values()):
                if c is not conn and c.user != conn.user:
                    c.send({"t": "msg", "seq": self.seq, "cid": frame["cid"], "chat": frame["chat"],
                            "from": conn.user, "body": frame["body"], "enc": frame.get("enc", False), "ts": frame.get("ts", 0)})
            conn.send({"t": "ack", "cid": frame["cid"], "seq": self.seq})

    def on_disconnect(self, conn):
        if self.conns.pop(id(conn), None) is not None:
            self.events.append(("disconnect", conn.user, conn.protocol))


class _Running:
    """`async with` wrapper: on exit close every socket first, so wait_closed() cannot hang."""
    def __init__(self, server, router):
        self.server, self.router = server, router

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        self.router.shutdown()
        await asyncio.wait_for(self.server.wait_closed(), 5)


async def start(max_ws_idle=75, static_dir=None, extra=None):
    handler, auth = FakeHandler(), FakeAuth()
    router = Router(handler, auth, static_dir=static_dir, extra_routes=extra, max_ws_idle=max_ws_idle)
    server = await asyncio.start_server(router.handle, "127.0.0.1", 0, limit=2 ** 20)
    return _Running(server, router), server.sockets[0].getsockname()[1], handler, auth


async def http_request(port, method, path, body=None, headers=None, raw=False):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    data = json.dumps(body).encode() if body is not None else b""
    h = {"Host": "x", "Content-Length": str(len(data)), "Connection": "close", **(headers or {})}
    w.write((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode() + data)
    await w.drain()
    resp = await r.read()
    w.close()
    head, _, rest = resp.partition(b"\r\n\r\n")
    status = int(head.split(b" ")[1])
    return (status, head, rest) if raw else (status, json.loads(rest) if rest.startswith(b"{") else rest)


class WsClient:
    def __init__(self, r, w):
        self.r, self.w = r, w

    @classmethod
    async def connect(cls, port, hello=None):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        key = base64.b64encode(os.urandom(16)).decode()
        w.write((f"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                 f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = await r.readuntil(b"\r\n\r\n")
        assert b"101" in head.split(b"\r\n")[0]
        assert ws.accept_key(key).encode() in head
        c = cls(r, w)
        if hello is not None:
            c.send(hello)
        return c

    def send(self, obj, fragments=1, opcode=ws.OP_TEXT):
        data = json.dumps(obj).encode() if not isinstance(obj, bytes) else obj
        if fragments == 1:
            self.w.write(ws.encode_frame(data, opcode, mask=True)); return
        step = max(1, len(data) // fragments)
        pieces = [data[i:i + step] for i in range(0, len(data), step)]
        for i, p in enumerate(pieces):
            self.w.write(ws.encode_frame(p, opcode if i == 0 else ws.OP_CONT, mask=True, fin=(i == len(pieces) - 1)))

    async def recv(self, timeout=3):
        """Next text frame as an object; control frames returned as ('ctl', opcode, payload)."""
        async def go():
            b0, b1 = await self.r.readexactly(2)
            n = b1 & 0x7F
            if n == 126: n = int.from_bytes(await self.r.readexactly(2), "big")
            elif n == 127: n = int.from_bytes(await self.r.readexactly(8), "big")
            data = await self.r.readexactly(n)
            op = b0 & 0x0F
            return json.loads(data) if op == ws.OP_TEXT else ("ctl", op, data)
        return await asyncio.wait_for(go(), timeout)

    async def closed(self, timeout=3):
        return (await asyncio.wait_for(self.r.read(), timeout)) is not None
