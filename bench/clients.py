"""Scripted chat clients for the benchmarks: one per protocol, same interface.

    phone = await make_phone("ws" | "http", session, url, name)
    await phone.send(to, body, enc=False) -> message id
    frame = await phone.inbox.get()      # (perf_counter time received, msg frame)
    await phone.close()

They speak exactly the protocol in docs/protocol.md, like the React client does.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import aiohttp

PASSWORD = "bench-password"


async def account(session: aiohttp.ClientSession, url: str, name: str) -> str:
    """Register (or log in if the name exists) and return the token."""
    creds = {"username": name, "password": PASSWORD}
    async with session.post(f"{url}/api/register", json=creds) as r:
        if r.status == 201:
            return (await r.json())["token"]
    async with session.post(f"{url}/api/login", json=creds) as r:
        r.raise_for_status()
        return (await r.json())["token"]


def msg_frame(to: str, body: str, enc: bool) -> dict:
    return {"t": "msg", "id": str(uuid.uuid4()), "to": {"kind": "user", "id": to}, "body": body, "enc": enc, "ts": int(time.time() * 1000)}


class WsPhone:
    protocol = "ws"

    def __init__(self, session, url, name, token):
        self.session, self.url, self.name, self.token = session, url, name, token
        self.inbox: asyncio.Queue = asyncio.Queue()

    async def connect(self):
        self.ws = await self.session.ws_connect(self.url.replace("http", "ws", 1) + "/ws")
        await self.ws.send_json({"t": "hello", "token": self.token, "lastSeq": 0})
        welcome = await self.ws.receive_json()
        assert welcome["t"] == "welcome", welcome
        self.reader = asyncio.create_task(self._read())
        self.pinger = asyncio.create_task(self._ping())

    async def _read(self):
        async for m in self.ws:
            if m.type != aiohttp.WSMsgType.TEXT:
                break
            f = m.json()
            if f["t"] == "msg" and f["from"] != self.name:
                self.inbox.put_nowait((time.perf_counter(), f))

    async def _ping(self):
        while True:
            await asyncio.sleep(4)
            await self.ws.send_json({"t": "ping"})

    async def send(self, to, body, enc=False):
        f = msg_frame(to, body, enc)
        await self.ws.send_json(f)
        return f["id"]

    async def close(self):
        self.reader.cancel()
        self.pinger.cancel()
        await self.ws.close()


class HttpPhone:
    protocol = "http"

    def __init__(self, session, url, name, token):
        self.session, self.url, self.name = session, url, name
        self.headers = {"Authorization": f"Bearer {token}"}
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.ack = 0

    async def connect(self):
        async with self.session.post(f"{self.url}/api/session", headers=self.headers) as r:
            self.sid = (await r.json())["sid"]
        await self._post({"t": "hello", "lastSeq": 0})
        self.poller = asyncio.create_task(self._poll())

    async def _post(self, frame):
        async with self.session.post(f"{self.url}/api/send?sid={self.sid}", json=frame, headers=self.headers) as r:
            r.raise_for_status()
            return (await r.json())["frames"]

    async def _poll(self):
        while True:
            async with self.session.get(f"{self.url}/api/poll?sid={self.sid}&ack={self.ack}", headers=self.headers) as r:
                body = await r.json()
            now = time.perf_counter()
            self.ack = body["last"]
            for f in body["frames"]:
                if f["t"] == "msg" and f["from"] != self.name:
                    self.inbox.put_nowait((now, f))

    async def send(self, to, body, enc=False):
        f = msg_frame(to, body, enc)
        await self._post(f)
        return f["id"]

    async def close(self):
        self.poller.cancel()


async def make_phone(protocol: str, session, url: str, name: str):
    token = await account(session, url, name)
    phone = (WsPhone if protocol == "ws" else HttpPhone)(session, url, name, token)
    await phone.connect()
    return phone


def stats(samples_ms: list[float]) -> dict:
    s = sorted(samples_ms)
    n = len(s)
    return {
        "n": n,
        "mean": sum(s) / n,
        "median": s[n // 2],
        "p95": s[min(n - 1, int(n * 0.95))],
        "min": s[0],
        "max": s[-1],
    }


def run_id() -> str:
    return uuid.uuid4().hex[:6]
