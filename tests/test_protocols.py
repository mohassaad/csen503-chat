"""Both protocols end to end through a real aiohttp server, including WebSocket <-> HTTP chat."""

import asyncio

import pytest

from server.app import create_app
from server.protocols import http_poll


@pytest.fixture
async def client(aiohttp_client, tmp_path):
    return await aiohttp_client(create_app(tmp_path / "chat.db", tmp_path / "no-client"))


async def account(client, name, password="pass1234"):
    r = await client.post("/api/register", json={"username": name, "password": password})
    assert r.status == 201, await r.text()
    return (await r.json())["token"]


async def ws_connect(client, token, last_seq=0):
    ws = await client.ws_connect("/ws")
    await ws.send_json({"t": "hello", "token": token, "lastSeq": last_seq})
    welcome = await ws.receive_json(timeout=2)
    assert welcome["t"] == "welcome"
    return ws


async def ws_next(ws, t, timeout=2):
    """Next frame of type t (skipping presence and others)."""
    while True:
        f = await ws.receive_json(timeout=timeout)
        if f["t"] == t:
            return f


class HttpPhone:
    def __init__(self, client, token):
        self.client, self.headers, self.ack, self.sid = client, {"Authorization": f"Bearer {token}"}, 0, None

    async def open(self, last_seq=0):
        r = await self.client.post("/api/session", headers=self.headers)
        self.sid = (await r.json())["sid"]
        return await self.send({"t": "hello", "lastSeq": last_seq})

    async def send(self, frame):
        r = await self.client.post(f"/api/send?sid={self.sid}", json=frame, headers=self.headers)
        assert r.status == 200, await r.text()
        return (await r.json())["frames"]

    async def poll(self):
        r = await self.client.get(f"/api/poll?sid={self.sid}&ack={self.ack}", headers=self.headers)
        body = await r.json()
        self.ack = body["last"]
        return body["frames"]


def msg(mid, to, body, kind="user", enc=False):
    return {"t": "msg", "id": mid, "to": {"kind": kind, "id": to}, "body": body, "enc": enc, "ts": 1}


async def test_register_login_and_wrong_password(client):
    await account(client, "alice", "secret1")
    ok = await client.post("/api/login", json={"username": "alice", "password": "secret1"})
    assert ok.status == 200 and "token" in await ok.json()
    bad = await client.post("/api/login", json={"username": "alice", "password": "wrong"})
    assert bad.status == 401
    taken = await client.post("/api/register", json={"username": "alice", "password": "secret1"})
    assert taken.status == 409


async def test_ws_rejects_bad_token(client):
    ws = await client.ws_connect("/ws")
    await ws.send_json({"t": "hello", "token": "nope", "lastSeq": 0})
    err = await ws.receive_json(timeout=2)
    assert err["code"] == "auth"
    await ws.receive(timeout=2)  # close frame
    assert ws.closed


async def test_websocket_to_websocket(client):
    a, b = await account(client, "alice"), await account(client, "bob")
    wa, wb = await ws_connect(client, a), await ws_connect(client, b)
    text = 'مرحبا "x" {y} | \\ \\n\nline2\t😀'
    await wa.send_json(msg("m1", "bob", text))
    ack = await ws_next(wa, "ack")
    got = await ws_next(wb, "msg")
    assert ack == {"t": "ack", "id": "m1", "seq": 1}
    assert got["body"] == text and got["from"] == "alice" and got["seq"] == 1


async def test_websocket_and_http_talk_to_each_other(client):
    a, b = await account(client, "alice"), await account(client, "bob")
    wa = await ws_connect(client, a)
    hb = HttpPhone(client, b)
    welcome, *_ = await hb.open()
    assert welcome["t"] == "welcome"

    # WS -> HTTP: the waiting poll returns as soon as the message exists
    poll = asyncio.create_task(hb.poll())
    await asyncio.sleep(0.1)
    await wa.send_json(msg("m1", "bob", "to http"))
    frames = await asyncio.wait_for(poll, 2)
    assert [f["body"] for f in frames if f["t"] == "msg"] == ["to http"]

    # HTTP -> WS: the ack comes back in the POST reply, the message is pushed over the socket
    replies = await hb.send(msg("m2", "alice", "to ws"))
    assert replies == [{"t": "ack", "id": "m2", "seq": 2}]
    assert (await ws_next(wa, "msg"))["body"] == "to ws"


async def test_http_poll_returns_unconfirmed_frames_again(client):
    a, b = await account(client, "alice"), await account(client, "bob")
    wa = await ws_connect(client, a)
    hb = HttpPhone(client, b)
    await hb.open()
    await wa.send_json(msg("m1", "bob", "hello"))
    await ws_next(wa, "ack")
    first = await hb.poll()
    hb.ack = 0  # pretend the reply was lost: the next poll confirms nothing
    again = await hb.poll()
    assert [f["id"] for f in first if f["t"] == "msg"] == [f["id"] for f in again if f["t"] == "msg"] == ["m1"]


async def test_offline_phone_gets_missed_messages_on_reconnect(client):
    a, b = await account(client, "alice"), await account(client, "bob")
    wa = await ws_connect(client, a)
    for i in range(1, 4):
        await wa.send_json(msg(f"m{i}", "bob", f"#{i}"))
        await ws_next(wa, "ack")
    # bob was offline; on hello he gets all three, in order
    wb = await client.ws_connect("/ws")
    await wb.send_json({"t": "hello", "token": b, "lastSeq": 0})
    frames = [await wb.receive_json(timeout=2) for _ in range(4)]
    assert frames[0]["t"] == "welcome"
    assert [f["body"] for f in frames[1:]] == ["#1", "#2", "#3"]


async def test_duplicate_send_over_http_is_stored_once(client):
    a, b = await account(client, "alice"), await account(client, "bob")
    ha = HttpPhone(client, a)
    await ha.open()
    first = await ha.send(msg("same", "bob", "once"))
    second = await ha.send(msg("same", "bob", "once"))
    assert first == second
    m = await (await client.get("/api/metrics")).json()
    assert m["messages_total"] == 1


async def test_bad_frames_get_an_error_not_a_crash(client):
    a = await account(client, "alice")
    wa = await ws_connect(client, a)
    await wa.send_str("{not json")
    assert (await ws_next(wa, "error"))["code"] == "bad_frame"
    await wa.send_json({"t": "msg", "id": "x", "to": {"kind": "user", "id": "ghost"}, "body": "hi", "enc": False, "ts": 1})
    assert (await ws_next(wa, "error"))["code"] == "unknown_user"
    await wa.send_json({"t": "ping"})
    assert (await ws_next(wa, "pong"))["t"] == "pong"


async def test_metrics_count_connections_per_protocol(client):
    a, b = await account(client, "alice"), await account(client, "bob")
    wa = await ws_connect(client, a)
    hb = HttpPhone(client, b)
    await hb.open()
    m = await (await client.get("/api/metrics")).json()
    assert m["connections"] == {"ws": 1, "http": 1, "total": 2}
    assert m["online_users"] == ["alice", "bob"]
    await wa.close()
    await asyncio.sleep(0.1)
    m = await (await client.get("/api/metrics")).json()
    assert m["connections"]["ws"] == 0 and m["connections_closed"]["ws"] == 1


async def test_http_session_expires_without_polls(client, monkeypatch):
    monkeypatch.setattr(http_poll, "SESSION_TIMEOUT", 0.5)
    b = await account(client, "bob")
    hb = HttpPhone(client, b)
    await hb.open()
    await asyncio.sleep(2)  # the sweeper runs every second
    m = await (await client.get("/api/metrics")).json()
    assert m["connections"]["http"] == 0
    r = await client.get(f"/api/poll?sid={hb.sid}&ack=0", headers=hb.headers)
    assert r.status == 404  # the phone will open a new session and send hello again
