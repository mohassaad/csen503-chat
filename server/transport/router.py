"""Routes HTTP requests and runs the WebSocket and SSE sessions (contract section 2).

Owner: Ahmed. It talks to the rest of the server through two small interfaces, so it can be
tested alone and Mostafa's tcp_server.py and Assaad's chat code plug in without changes here.

handler  (Assaad's chat_service)           auth  (Assaad's users.py + sessions.py)
  on_connect(conn)        sync or async        register(user, password) -> None, raises ValueError(msg) if refused
  on_message(conn, frame) sync or async        login(user, password)   -> token or None
  on_disconnect(conn)     sync or async        user_for(token)         -> user name or None
conn (what the handler sees): conn.user, conn.protocol ('ws' | 'sse' | 'post'), conn.last_seq,
  conn.send(frame) queues a frame and never blocks. Mostafa's connection.py may supply its own
  class through conn_factory(user, protocol, last_seq, send_raw) -> conn.

Use:  router = Router(handler, auth, static_dir="client/dist");  asyncio.start_server(router.handle, ...)
"""
import asyncio
import inspect
import json
import mimetypes
import os
import re

from . import http_proto as http
from . import websocket_proto as ws

WS_IDLE_TIMEOUT_S = 75        # contract section 5
SSE_KEEPALIVE_S = 25
HELLO_TIMEOUT_S = 10
POST_ACK_TIMEOUT_S = 10
USER_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")


async def _call(fn, *args):
    r = fn(*args)
    if inspect.isawaitable(r):
        r = await r
    return r


class SimpleConn:
    """Default connection object. send() only queues; a writer task drains the queue."""

    def __init__(self, user, protocol, last_seq=0, sink=None):
        self.user, self.protocol, self.last_seq = user, protocol, last_seq
        self.queue = asyncio.Queue()
        self.closed = False
        self._sink = sink                    # used by 'post': collects frames instead of a socket

    def send(self, frame):
        if not self.closed:
            self.queue.put_nowait(frame)

    def close(self):
        if not self.closed:
            self.closed = True
            self.queue.put_nowait(None)


def _conn_factory(user, protocol, last_seq, sink=None):
    return SimpleConn(user, protocol, last_seq, sink)


class Router:
    def __init__(self, handler, auth, static_dir=None, extra_routes=None, conn_factory=None, max_ws_idle=WS_IDLE_TIMEOUT_S):
        self.handler, self.auth = handler, auth
        self.static_dir = os.path.abspath(static_dir) if static_dir else None
        self.extra = extra_routes or {}      # {"/metrics": async fn(request) -> bytes}
        self.make_conn = conn_factory or _conn_factory
        self.max_ws_idle = max_ws_idle
        self._writers = set()                # open sockets, so shutdown() can close them all

    # -- one TCP connection: HTTP keep-alive loop, may turn into a WebSocket or SSE stream ----------
    async def handle(self, reader, writer):
        self._writers.add(writer)
        try:
            while True:
                try:
                    req = await http.read_request(reader)
                except http.HttpError as e:
                    writer.write(http.response(e.status, str(e), keep_alive=False)); await writer.drain()
                    return
                if req is None:
                    return
                try:
                    keep = await self._dispatch(req, reader, writer)
                except http.HttpError as e:
                    writer.write(http.json_response({"t": "err", "code": "bad_frame", "msg": str(e)}, e.status, req.keep_alive))
                    await writer.drain(); keep = req.keep_alive
                except (ConnectionError, asyncio.IncompleteReadError):
                    return
                if not keep:
                    return
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self._writers.discard(writer)
            try:
                writer.close()
            except Exception:
                pass

    def shutdown(self):
        """Close every open socket (graceful stop of the whole server)."""
        for w in list(self._writers):
            try:
                w.close()
            except Exception:
                pass

    async def _dispatch(self, req, reader, writer):
        p = req.path
        if p == "/ws" and ws.is_upgrade(req.headers):
            await self._websocket(req, reader, writer); return False
        if p == "/events" and req.method == "GET":
            await self._sse(req, reader, writer); return False
        if p == "/api/register" and req.method == "POST":
            return await self._register(req, writer)
        if p == "/api/login" and req.method == "POST":
            return await self._login(req, writer)
        if p == "/api/send" and req.method == "POST":
            return await self._post_send(req, writer)
        if p in self.extra:
            writer.write(await _call(self.extra[p], req)); await writer.drain(); return req.keep_alive
        if req.method in ("GET", "HEAD"):
            return await self._static(req, writer)
        raise http.HttpError(405)

    # -- REST: register / login ---------------------------------------------------------------------
    async def _register(self, req, writer):
        body = req.json()
        user, pw = str(body.get("user", "")), str(body.get("password", ""))
        if not USER_RE.match(user) or len(pw) < 6:
            writer.write(http.json_response({"t": "err", "code": "bad_frame", "msg": "username 3-20 letters, digits or _; password at least 6"}, 400, req.keep_alive))
        else:
            try:
                await _call(self.auth.register, user, pw)
                writer.write(http.json_response({"ok": True}, 200, req.keep_alive))
            except ValueError as e:
                writer.write(http.json_response({"t": "err", "code": "bad_frame", "msg": str(e)}, 409, req.keep_alive))
        await writer.drain(); return req.keep_alive

    async def _login(self, req, writer):
        body = req.json()
        user = str(body.get("user", ""))
        token = await _call(self.auth.login, user, str(body.get("password", "")))
        if token:
            writer.write(http.json_response({"token": token, "user": user}, 200, req.keep_alive))
        else:
            writer.write(http.json_response({"t": "err", "code": "bad_token", "msg": "wrong username or password"}, 401, req.keep_alive))
        await writer.drain(); return req.keep_alive

    # -- POST /api/send: one frame in, the ack (or err) frame out ----------------------------------
    async def _post_send(self, req, writer):
        token = req.bearer()
        user = await _call(self.auth.user_for, token) if token else None
        if not user:
            writer.write(http.json_response({"t": "err", "code": "bad_token", "msg": "bad token"}, 401, req.keep_alive))
            await writer.drain(); return req.keep_alive
        frame = req.json()
        if not isinstance(frame, dict) or "t" not in frame:
            raise http.HttpError(400, "frame needs a type")
        conn = self.make_conn(user, "post", 0)
        await _call(self.handler.on_message, conn, frame)
        out = {"t": "err", "code": "server", "msg": "no reply"}
        try:
            while True:
                f = await asyncio.wait_for(conn.queue.get(), POST_ACK_TIMEOUT_S)
                if f is None or f.get("t") in ("ack", "err"):
                    out = f or out; break
        except asyncio.TimeoutError:
            pass
        writer.write(http.json_response(out, 200, req.keep_alive)); await writer.drain()
        return req.keep_alive

    # -- WebSocket session --------------------------------------------------------------------------
    async def _websocket(self, req, reader, writer):
        writer.write(ws.handshake_response(req.headers["sec-websocket-key"])); await writer.drain()
        send_raw = writer.write
        conn = None
        try:
            # first frame must be hello
            msg = await asyncio.wait_for(ws.read_message(reader, send_raw), HELLO_TIMEOUT_S)
            frame = _parse(msg)
            token = frame.get("token") if frame and frame.get("t") == "hello" else None
            user = await _call(self.auth.user_for, token) if token else None
            if not user:
                send_raw(ws.encode_frame(_dumps({"t": "err", "code": "bad_token", "msg": "bad token"})))
                send_raw(ws.close_frame(1008)); await writer.drain(); return
            conn = self.make_conn(user, "ws", _seq(frame.get("lastSeq")))
            sender = asyncio.create_task(self._pump(conn, writer, "ws"))
            await _call(self.handler.on_connect, conn)
            while True:
                try:
                    msg = await asyncio.wait_for(ws.read_message(reader, send_raw), self.max_ws_idle)
                except asyncio.TimeoutError:
                    break                                   # 75 s of silence: dead phone (A6)
                if msg is None:
                    break
                frame = _parse(msg)
                if frame is None or "t" not in frame:
                    conn.send({"t": "err", "code": "bad_frame", "msg": "not a frame"}); continue
                if frame["t"] == "ping":
                    conn.send({"t": "pong"}); continue
                await _call(self.handler.on_message, conn, frame)
        except ws.WsError as e:
            try:
                send_raw(ws.close_frame(e.code))
            except Exception:
                pass
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError):
            pass
        finally:
            if conn is not None:
                conn.close()
                await _call(self.handler.on_disconnect, conn)
                sender.cancel()
            try:
                await writer.drain()
            except Exception:
                pass

    # -- SSE session ---------------------------------------------------------------------------------
    async def _sse(self, req, reader, writer):
        token = req.query.get("token") or req.bearer()
        user = await _call(self.auth.user_for, token) if token else None
        if not user:
            writer.write(http.json_response({"t": "err", "code": "bad_token", "msg": "bad token"}, 401, False))
            await writer.drain(); return
        writer.write(http.sse_headers()); await writer.drain()
        conn = self.make_conn(user, "sse", _seq(req.query.get("lastSeq")))
        sender = asyncio.create_task(self._pump(conn, writer, "sse"))
        watcher = asyncio.create_task(reader.read(1))      # returns b"" when the phone disconnects
        try:
            await _call(self.handler.on_connect, conn)
            await asyncio.wait({watcher, sender}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            conn.close()
            await _call(self.handler.on_disconnect, conn)
            sender.cancel(); watcher.cancel()

    async def _pump(self, conn, writer, kind):
        """Drain conn.queue to the socket. SSE also sends a keep-alive comment every 25 s."""
        try:
            while True:
                try:
                    f = await asyncio.wait_for(conn.queue.get(), SSE_KEEPALIVE_S if kind == "sse" else None)
                except asyncio.TimeoutError:
                    writer.write(http.SSE_KEEPALIVE); await writer.drain(); continue
                if f is None:
                    return
                writer.write(http.sse_event(f) if kind == "sse" else ws.encode_frame(_dumps(f)))
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass

    # -- static files ---------------------------------------------------------------------------------
    async def _static(self, req, writer):
        if not self.static_dir:
            raise http.HttpError(404)
        rel = os.path.normpath(req.path.lstrip("/")) if req.path != "/" else "index.html"
        full = os.path.abspath(os.path.join(self.static_dir, rel))
        if not full.startswith(self.static_dir + os.sep) and full != self.static_dir:
            raise http.HttpError(403)
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            full = os.path.join(self.static_dir, "index.html")    # single-page app fallback
            if not os.path.isfile(full):
                raise http.HttpError(404)
        with open(full, "rb") as fh:
            data = fh.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        writer.write(http.response(200, data if req.method == "GET" else b"", ctype, keep_alive=req.keep_alive))
        await writer.drain(); return req.keep_alive


def _dumps(frame):
    return json.dumps(frame, separators=(",", ":")).encode("utf-8")


def _parse(text):
    if text is None:
        return None
    try:
        v = json.loads(text)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def _seq(v):
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0
