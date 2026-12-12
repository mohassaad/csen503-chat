"""Test helpers: a fake Conn (contract section 7) and a harness that runs a scenario against a real ChatService."""

import asyncio
import json

from server.app.chat_service import ChatService
from server.app.store import Store


class FakeConn:
    """Stands in for the transport's Conn: records every frame; JSON round trip proves frames are serialisable."""

    def __init__(self, user=None, protocol="ws"):
        self.user = user
        self.protocol = protocol
        self.frames = []
        self.dead = False  # a dead connection silently loses everything sent to it (in-flight frames)

    def send(self, frame):
        if not self.dead:
            self.frames.append(json.loads(json.dumps(frame)))

    def of(self, t):
        return [f for f in self.frames if f["t"] == t]

    def types(self):
        return [f["t"] for f in self.frames]

    def clear(self):
        self.frames.clear()


class CountingMetrics:
    def __init__(self):
        self.counts = {}

    def incr(self, name, n=1):
        self.counts[name] = self.counts.get(name, 0) + n


def run_with_service(tmp_path, scenario, *, metrics=None, db_name="chat.db"):
    """Run `async def scenario(service)` with a fresh (or reopened) database file; low PBKDF2 cost keeps tests fast."""

    async def main():
        store = Store(tmp_path / db_name).start()
        service = ChatService(store, metrics=metrics, pbkdf2_iterations=1000)
        try:
            return await scenario(service)
        finally:
            await service.aclose()

    return asyncio.run(main())


async def signup(service, *names):
    for name in names:
        result = await service.register(name, "secret1")
        assert result == {"ok": True}, result


async def connect(service, user, last_seq=0):
    conn = FakeConn(user)
    await service.on_connect(conn, user, last_seq)
    return conn


async def send(service, conn, chat, body, cid, enc=False, ts=1000):
    await service.on_message(conn, {"t": "msg", "cid": cid, "chat": chat, "body": body, "enc": enc, "ts": ts})
