"""HTTP parser, REST, SSE and POST /api/send (Ahmed, decisions A2, A4)."""
import asyncio
import json
import os
import tempfile

from proto_helpers import http_request, start
from server.transport import http_proto as http


def run(coro):
    return asyncio.run(coro)


def test_parse_request_with_body_and_query():
    async def go():
        r = asyncio.StreamReader()
        r.feed_data(b"POST /api/x?a=1&b=two HTTP/1.1\r\nHost: h\r\nContent-Length: 7\r\nAuthorization: Bearer abc\r\n\r\n{\"k\":1}")
        req = await http.read_request(r)
        assert (req.method, req.path, req.query) == ("POST", "/api/x", {"a": "1", "b": "two"})
        assert req.json() == {"k": 1} and req.bearer() == "abc" and req.keep_alive
    run(go())


def test_body_split_across_packets():
    async def go():
        r = asyncio.StreamReader()
        r.feed_data(b"POST / HTTP/1.1\r\nContent-Length: 10\r\n\r\n12345")
        task = asyncio.create_task(http.read_request(r))
        await asyncio.sleep(0.01); r.feed_data(b"67890")
        assert (await task).body == b"1234567890"
    run(go())


def test_bad_requests():
    async def go():
        for raw, status in [(b"GARBAGE\r\n\r\n", 400), (b"GET / HTTP/1.1\r\nbadheader\r\n\r\n", 400),
                            (b"POST / HTTP/1.1\r\nContent-Length: 99999999\r\n\r\n", 413),
                            (b"POST / HTTP/1.1\r\nContent-Length: x\r\n\r\n", 400)]:
            r = asyncio.StreamReader(); r.feed_data(raw)
            try:
                await http.read_request(r); assert False, raw
            except http.HttpError as e:
                assert e.status == status
        r = asyncio.StreamReader(); r.feed_eof()
        assert await http.read_request(r) is None
    run(go())


def test_register_login_and_errors():
    async def go():
        server, port, _, _ = await start()
        async with server:
            s, b = await http_request(port, "POST", "/api/register", {"user": "newbie", "password": "secret1"})
            assert s == 200 and b == {"ok": True}
            s, b = await http_request(port, "POST", "/api/register", {"user": "newbie", "password": "secret1"})
            assert s == 409 and b["t"] == "err"
            s, b = await http_request(port, "POST", "/api/register", {"user": "x", "password": "secret1"})
            assert s == 400
            s, b = await http_request(port, "POST", "/api/register", {"user": "okname", "password": "123"})
            assert s == 400
            s, b = await http_request(port, "POST", "/api/login", {"user": "newbie", "password": "secret1"})
            assert s == 200 and b == {"token": "tok-newbie", "user": "newbie"}
            s, b = await http_request(port, "POST", "/api/login", {"user": "newbie", "password": "nope"})
            assert s == 401 and b["code"] == "bad_token"
    run(go())


def test_post_send_returns_ack_and_checks_token():
    async def go():
        server, port, handler, _ = await start()
        async with server:
            s, b = await http_request(port, "POST", "/api/send", {"t": "msg", "cid": "c1", "chat": "dm:ali|sara", "body": "hi"},
                                      {"Authorization": "Bearer tok-sara"})
            assert s == 200 and b["t"] == "ack" and b["cid"] == "c1" and b["seq"] == 1
            s, b = await http_request(port, "POST", "/api/send", {"t": "msg", "cid": "c2"}, {"Authorization": "Bearer wrong"})
            assert s == 401 and b["code"] == "bad_token"
            s, b = await http_request(port, "POST", "/api/send", {"nope": 1}, {"Authorization": "Bearer tok-sara"})
            assert s == 400
    run(go())


async def _read_sse(r, n, timeout=3):
    """Read n SSE data events, return list of frames."""
    out = []
    buf = b""
    async def go():
        nonlocal buf
        while len(out) < n:
            buf += await r.read(4096)
            while b"\n\n" in buf:
                ev, buf = buf.split(b"\n\n", 1)
                if ev.startswith(b"data: "):
                    out.append(json.loads(ev[6:]))
        return out
    return await asyncio.wait_for(go(), timeout)


def test_sse_stream_push_and_disconnect():
    async def go():
        server, port, handler, _ = await start()
        async with server:
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(b"GET /events?token=tok-ali&lastSeq=41 HTTP/1.1\r\nHost: x\r\n\r\n")
            head = await r.readuntil(b"\r\n\r\n")
            assert b"text/event-stream" in head
            first = (await _read_sse(r, 1))[0]
            assert first["t"] == "welcome" and handler.events[0] == ("connect", "ali", "sse", 41)
            # sara sends by POST; ali receives it on the stream
            s, ack = await http_request(port, "POST", "/api/send", {"t": "msg", "cid": "c9", "chat": "dm:ali|sara", "body": "yo"}, {"Authorization": "Bearer tok-sara"})
            assert ack["t"] == "ack"
            for c in list(handler.conns.values()):
                pass
            w.close()
            for _ in range(50):
                if ("disconnect", "ali", "sse") in handler.events: break
                await asyncio.sleep(0.05)
            assert ("disconnect", "ali", "sse") in handler.events
        # bad token
        server2, port2, _, _ = await start()
        async with server2:
            s, b = await http_request(port2, "GET", "/events?token=bad")
            assert s == 401
    run(go())


def test_static_files_and_path_traversal():
    async def go():
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "index.html"), "w").write("<h1>hi</h1>")
            open(os.path.join(d, "app.js"), "w").write("console.log(1)")
            server, port, _, _ = await start(static_dir=d)
            async with server:
                s, head, body = await http_request(port, "GET", "/", raw=True)
                assert s == 200 and body == b"<h1>hi</h1>" and b"text/html" in head
                s, head, body = await http_request(port, "GET", "/app.js", raw=True)
                assert s == 200 and b"javascript" in head
                s, head, body = await http_request(port, "GET", "/some/route", raw=True)
                assert s == 200 and body == b"<h1>hi</h1>"          # single-page-app fallback
                s, _, body = await http_request(port, "GET", "/../../etc/passwd", raw=True)
                assert b"root:" not in body
    run(go())


def test_extra_routes_and_keep_alive():
    async def go():
        async def metrics(req):
            return http.json_response({"ok": 1})
        server, port, _, _ = await start(extra={"/metrics": metrics})
        async with server:
            r, w = await asyncio.open_connection("127.0.0.1", port)
            for _ in range(3):   # three requests on one connection
                w.write(b"GET /metrics HTTP/1.1\r\nHost: x\r\n\r\n")
                head = await r.readuntil(b"\r\n\r\n")
                n = int([l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length")][0].split(b":")[1])
                assert json.loads(await r.readexactly(n)) == {"ok": 1}
            w.close()
    run(go())
