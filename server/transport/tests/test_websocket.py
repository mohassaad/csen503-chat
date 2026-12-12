"""WebSocket by hand: handshake, big payloads, fragments, ping/pong, close, errors, timeouts (Ahmed, A2)."""
import asyncio
import json
import os

from proto_helpers import WsClient, start
from server.transport import websocket_proto as ws


def run(coro):
    return asyncio.run(coro)


def test_accept_key_matches_rfc_example():
    assert ws.accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def test_frame_length_encodings_round_trip():
    async def go():
        for n in (0, 1, 125, 126, 127, 65535, 65536, 100_000, 1_000_000):
            payload = os.urandom(n)
            r = asyncio.StreamReader(); r.feed_data(ws.encode_frame(payload, ws.OP_BINARY, mask=True))
            fin, op, data = await ws._read_frame(r)
            assert fin and op == ws.OP_BINARY and data == payload, n
    run(go())


def test_hello_welcome_msg_ack_between_two_phones():
    async def go():
        server, port, handler, _ = await start()
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "tok-sara", "lastSeq": 7})
            b = await WsClient.connect(port, {"t": "hello", "token": "tok-ali", "lastSeq": 0})
            assert (await a.recv())["t"] == "welcome" and (await b.recv())["t"] == "welcome"
            assert ("connect", "sara", "ws", 7) in handler.events
            a.send({"t": "msg", "cid": "c1", "chat": "dm:ali|sara", "body": "hello", "enc": False, "ts": 1})
            ack = await a.recv(); got = await b.recv()
            assert ack == {"t": "ack", "cid": "c1", "seq": 1}
            assert got["t"] == "msg" and got["from"] == "sara" and got["body"] == "hello" and got["seq"] == 1
    run(go())


def test_big_message_and_fragmented_message():
    async def go():
        server, port, handler, _ = await start()
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "tok-sara", "lastSeq": 0}); await a.recv()
            big = "x" * 150_000
            a.send({"t": "msg", "cid": "big", "chat": "c", "body": big})
            assert (await a.recv(5))["cid"] == "big"
            assert handler.received[-1]["body"] == big
            a.send({"t": "msg", "cid": "frag", "chat": "c", "body": "é" * 3000}, fragments=3)   # utf-8 split mid-character is fine
            assert (await a.recv())["cid"] == "frag"
            assert handler.received[-1]["body"] == "é" * 3000
    run(go())


def test_ping_pong_both_kinds():
    async def go():
        server, port, _, _ = await start()
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "tok-sara", "lastSeq": 0}); await a.recv()
            a.send({"t": "ping"})
            assert await a.recv() == {"t": "pong"}                       # app-level ping (contract)
            a.w.write(ws.encode_frame(b"abc", ws.OP_PING, mask=True))    # protocol-level ping
            assert await a.recv() == ("ctl", ws.OP_PONG, b"abc")
    run(go())


def test_bad_token_and_bad_first_frame():
    async def go():
        server, port, handler, _ = await start()
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "nope", "lastSeq": 0})
            assert (await a.recv())["code"] == "bad_token"
            assert (await a.recv())[1] == ws.OP_CLOSE
            b = await WsClient.connect(port, {"t": "msg", "cid": "x"})
            assert (await b.recv())["code"] == "bad_token"
            assert not any(e[0] == "connect" for e in handler.events)
    run(go())


def test_garbage_frame_gets_err_not_a_crash():
    async def go():
        server, port, _, _ = await start()
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "tok-sara", "lastSeq": 0}); await a.recv()
            a.send(b"this is not json")
            assert (await a.recv())["code"] == "bad_frame"
            a.send({"t": "ping"})
            assert await a.recv() == {"t": "pong"}                         # still alive
    run(go())


def test_unmasked_client_frame_closes_that_connection_only():
    async def go():
        server, port, handler, _ = await start()
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "tok-sara", "lastSeq": 0}); await a.recv()
            b = await WsClient.connect(port, {"t": "hello", "token": "tok-ali", "lastSeq": 0}); await b.recv()
            a.w.write(ws.encode_frame(b'{"t":"ping"}', ws.OP_TEXT, mask=False))
            assert (await a.recv())[1] == ws.OP_CLOSE
            b.send({"t": "ping"})
            assert await b.recv() == {"t": "pong"}                         # the other client is unaffected
            for _ in range(50):
                if ("disconnect", "sara", "ws") in handler.events: break
                await asyncio.sleep(0.05)
            assert ("disconnect", "sara", "ws") in handler.events
    run(go())


def test_client_close_and_abrupt_drop_call_on_disconnect():
    async def go():
        server, port, handler, _ = await start()
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "tok-sara", "lastSeq": 0}); await a.recv()
            a.w.write(ws.encode_frame(b"\x03\xe8", ws.OP_CLOSE, mask=True))
            assert (await a.recv())[1] == ws.OP_CLOSE
            b = await WsClient.connect(port, {"t": "hello", "token": "tok-ali", "lastSeq": 0}); await b.recv()
            b.w.transport.abort()                                           # airplane mode: no close frame
            for _ in range(60):
                if ("disconnect", "ali", "ws") in handler.events and ("disconnect", "sara", "ws") in handler.events: break
                await asyncio.sleep(0.05)
            assert ("disconnect", "sara", "ws") in handler.events and ("disconnect", "ali", "ws") in handler.events
    run(go())


def test_idle_timeout_closes_dead_connection():
    async def go():
        server, port, handler, _ = await start(max_ws_idle=0.3)
        async with server:
            a = await WsClient.connect(port, {"t": "hello", "token": "tok-sara", "lastSeq": 0}); await a.recv()
            assert await a.closed(3)
            assert ("disconnect", "sara", "ws") in handler.events
    run(go())


def test_many_connections_at_once():
    async def go():
        server, port, handler, auth = await start()
        for i in range(200):
            auth.tokens[f"t{i}"] = f"user{i}"
        async with server:
            cs = [await WsClient.connect(port, {"t": "hello", "token": f"t{i}", "lastSeq": 0}) for i in range(200)]
            for c in cs:
                assert (await c.recv())["t"] == "welcome"
            assert len(handler.conns) == 200
            for c in cs: c.w.transport.abort()
            for _ in range(100):
                if not handler.conns: break
                await asyncio.sleep(0.05)
            assert not handler.conns
    run(go())
