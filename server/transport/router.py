"""Routes HTTP requests and runs the WebSocket and SSE sessions (contract section 2).

Owner: Ahmed. It talks to the rest of the server through three small interfaces, so it can be
tested alone and the other parts plug in without changes here.

handler  (Assaad's ChatService)                      auth  (also ChatService)
  on_connect(conn, user, last_seq)                     register(user, password) -> {'ok': True} or an err frame
  on_message(conn, frame)                              login(user, password)    -> {'token','user'} or an err frame
  on_disconnect(conn)                                  user_for_token(token)    -> user name or None
  (any may return an awaitable; only POST waits for it)
conn_factory(writer, protocol, encode, on_disconnect) -> conn   (Mostafa's connection.Conn by default)
  conn has user, send(frame), touch(frame), close(clean). The router sets conn.user and conn.last_seq.

Use:  router = Router(service, service, static_dir="client/dist");  start_server(router.handle)
"""
import asyncio
import inspect
import json
import mimetypes
import os
import re

from . import http_proto as http
from . import websocket_proto as ws
from . import metrics
from .connection import Conn

WS_IDLE_TIMEOUT_S = 10        # contract section 5: the client pings every 4 s, so 10 s of silence is a cut-off phone
SSE_KEEPALIVE_S = 25
HELLO_TIMEOUT_S = 10
POST_ACK_TIMEOUT_S = 10
USER_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")


async def _call(fn, *args):
    r = fn(*args)
    if inspect.isawaitable(r):
        r = await r
    return r


class PostConn:
    """Collects the frames the handler sends for one POST /api/send, so the reply can carry the ack."""

    protocol = "post"

    def __init__(self, user):
        self.user, self.last_seq = user, 0
        self.queue = asyncio.Queue()

    def send(self, frame):
        self.queue.put_nowait(frame)

    def touch(self, frame=None):
        pass

    def close(self, clean=True):
        self.queue.put_nowait(None)


def _ws_encode(frame):
    return ws.encode_frame(_dumps(frame))


class Router:
    def __init__(self, handler, auth, static_dir=None, extra_routes=None, conn_factory=None, max_ws_idle=WS_IDLE_TIMEOUT_S):
        self.handler, self.auth = handler, auth
        self.static_dir = os.path.abspath(static_dir) if static_dir else None
        self.extra = extra_routes or {}      # {"/metrics": async fn(request) -> bytes}
        self.make_conn = conn_factory or Conn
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
        res = await _call(self.auth.register, str(body.get("user", "")), str(body.get("password", "")))
        status = 200 if res.get("ok") else (409 if "taken" in str(res.get("msg", "")) else 400)
        writer.write(http.json_response(res, status, req.keep_alive))
        await writer.drain(); return req.keep_alive

    async def _login(self, req, writer):
        body = req.json()
        res = await _call(self.auth.login, body.get("user", ""), body.get("password", ""))
        if "token" in res:
            writer.write(http.json_response(res, 200, req.keep_alive))
        else:
            res = {"t": "err", "code": "bad_token", "msg": res.get("msg", "wrong username or password")}
            writer.write(http.json_response(res, 401, req.keep_alive))
        await writer.drain(); return req.keep_alive

    # -- POST /api/send: one frame in, the ack (or err) frame out ----------------------------------
    async def _post_send(self, req, writer):
        token = req.bearer()
        user = await _call(self.auth.user_for_token, token) if token else None
        if not user:
            writer.write(http.json_response({"t": "err", "code": "bad_token", "msg": "bad token"}, 401, req.keep_alive))
            await writer.drain(); return req.keep_alive
        frame = req.json()
        if not isinstance(frame, dict) or "t" not in frame:
            raise http.HttpError(400, "frame needs a type")
        conn = PostConn(user)
        if frame.get("t") == "msg":
            metrics.inc("msgs_in")
        pending = self.handler.on_message(conn, frame)
        out = {"t": "err", "code": "server", "msg": "no reply"}
        try:
            while True:
                f = await asyncio.wait_for(conn.queue.get(), POST_ACK_TIMEOUT_S)
                if f is None or f.get("t") in ("ack", "err", "pong"):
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
            user = await _call(self.auth.user_for_token, token) if token else None
            if not user:
                send_raw(ws.encode_frame(_dumps({"t": "err", "code": "bad_token", "msg": "bad token"})))
                send_raw(ws.close_frame(1008)); await writer.drain(); return
            conn = self.make_conn(writer, "ws", _ws_encode, self._disconnected)
            conn.user, conn.last_seq = user, _seq(frame.get("lastSeq"))
            self.handler.on_connect(conn, user, conn.last_seq)      # runs in the background: replay, synced
            while True:
                try:
                    msg = await asyncio.wait_for(ws.read_message(reader, send_raw), self.max_ws_idle)
                except asyncio.TimeoutError:
                    break                                   # 10 s of silence: dead phone (A6)
                if msg is None:
                    break
                frame = _parse(msg)
                if frame is None or "t" not in frame:
                    conn.send({"t": "err", "code": "bad_frame", "msg": "not a frame"}); continue
                conn.touch(frame)
                if frame["t"] == "ping":
                    conn.send({"t": "pong"}); continue
                self.handler.on_message(conn, frame)        # not awaited: the ack comes when the DB commit is done
        except ws.WsError as e:
            try:
                send_raw(ws.close_frame(e.code))
            except Exception:
                pass
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError):
            pass
        finally:
            if conn is not None:
                conn.close(clean=False)

    def _disconnected(self, conn):
        """Called by Conn.close(): tell the chat service, once."""
        self.handler.on_disconnect(conn)

    # -- SSE session ---------------------------------------------------------------------------------
    async def _sse(self, req, reader, writer):
        token = req.query.get("token") or req.bearer()
        user = await _call(self.auth.user_for_token, token) if token else None
        if not user:
            writer.write(http.json_response({"t": "err", "code": "bad_token", "msg": "bad token"}, 401, False))
            await writer.drain(); return
        writer.write(http.sse_headers()); await writer.drain()
        conn = self.make_conn(writer, "sse", http.sse_event, self._disconnected)
        conn.user, conn.last_seq = user, _seq(req.query.get("lastSeq"))
        watcher = asyncio.create_task(reader.read(1))      # returns b"" when the phone disconnects
        try:
            self.handler.on_connect(conn, user, conn.last_seq)
            while not watcher.done() and not conn.closed:
                await asyncio.wait({watcher}, timeout=SSE_KEEPALIVE_S)
                if not watcher.done() and not conn.closed:
                    writer.write(http.SSE_KEEPALIVE)       # keeps proxies open and notices dead sockets
                    conn.touch()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            watcher.cancel()
            conn.close(clean=False)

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
