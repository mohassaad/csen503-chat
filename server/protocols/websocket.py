"""Protocol A: WebSocket at GET /ws (docs/protocol.md section 4).

One WebSocket text frame carries exactly one JSON frame. The connection stays open and the server
pushes frames the moment they exist.

Per connection:
- the first frame must be `hello` with a valid token, otherwise the socket is closed;
- a reader loop applies incoming frames through the hub;
- a writer task drains this connection's own queue (WsSink), so a slow or vanished phone only
  delays its own frames, never anyone else's;
- 10 s without any frame (the client pings every 4 s) means the phone is gone, e.g. airplane mode
  or Wi-Fi lost without a TCP close. The socket is closed and the user marked offline.
"""

from __future__ import annotations

import asyncio
import logging

from aiohttp import WSMsgType, web

from ..context import AUTH, HUB, METRICS
from .frames import FrameError, encode, parse

log = logging.getLogger("chat.ws")

IDLE_TIMEOUT = 10.0  # seconds of silence before a connection counts as dead
CLOSE_UNAUTHORIZED = 4401  # application-defined close code (4000-4999 range)


class WsSink:
    """One open WebSocket, as seen by the hub."""

    protocol = "ws"

    def __init__(self, user: str, ws: web.WebSocketResponse, metrics):
        self.user = user
        self.ws = ws
        self.metrics = metrics
        self.queue: asyncio.Queue[dict] = asyncio.Queue()
        self.writer = asyncio.create_task(self._write_loop())

    def push(self, frame: dict) -> None:
        self.queue.put_nowait(frame)  # never blocks the hub

    async def _write_loop(self) -> None:
        while True:
            text = encode(await self.queue.get())
            try:
                await self.ws.send_str(text)
            except (ConnectionError, RuntimeError):
                return  # socket closed; the reader loop notices and cleans up
            self.metrics.frame_out("ws", len(text.encode()))

    def stop(self) -> None:
        self.writer.cancel()


async def _send_now(ws: web.WebSocketResponse, metrics, frame: dict) -> None:
    text = encode(frame)
    await ws.send_str(text)
    metrics.frame_out("ws", len(text.encode()))


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    hub, auth, metrics = request.app[HUB], request.app[AUTH], request.app[METRICS]
    ws = web.WebSocketResponse(max_msg_size=256 * 1024)
    await ws.prepare(request)
    peer = request.remote
    sink: WsSink | None = None

    try:
        # ---- handshake: hello{token, lastSeq} ----
        first = await ws.receive(timeout=IDLE_TIMEOUT)
        if first.type != WSMsgType.TEXT:
            return ws
        metrics.frame_in("ws", len(first.data.encode()))
        try:
            hello = parse(first.data, ws=True)
            if hello["t"] != "hello":
                raise FrameError("The first frame must be hello.")
        except FrameError as e:
            await _send_now(ws, metrics, e.to_frame())
            await ws.close(code=CLOSE_UNAUTHORIZED, message=b"expected hello")
            return ws
        user = auth.user_for(hello["token"])
        if user is None:
            await _send_now(ws, metrics, {"t": "error", "code": "auth", "message": "Not logged in."})
            await ws.close(code=CLOSE_UNAUTHORIZED, message=b"bad token")
            return ws

        sink = WsSink(user, ws, metrics)
        hub.connect(sink)
        for reply in hub.handle(sink, hello):
            sink.push(reply)

        # ---- main loop ----
        while True:
            msg = await ws.receive(timeout=IDLE_TIMEOUT)
            if msg.type == WSMsgType.TEXT:
                metrics.frame_in("ws", len(msg.data.encode()))
                try:
                    frame = parse(msg.data, ws=True)
                except FrameError as e:
                    sink.push(e.to_frame())
                    continue
                for reply in hub.handle(sink, frame):
                    sink.push(reply)
            elif msg.type == WSMsgType.BINARY:
                sink.push({"t": "error", "code": "bad_frame", "message": "Send text frames."})
            else:  # CLOSE, CLOSING, CLOSED or ERROR
                break
    except asyncio.TimeoutError:
        log.info("%s (%s) silent for %.0f s, closing", sink.user if sink else "?", peer, IDLE_TIMEOUT)
    except (ConnectionError, asyncio.CancelledError):
        pass
    except Exception:  # one broken connection must never take the server down
        log.exception("WebSocket handler failed for %s", peer)
    finally:
        if sink is not None:
            hub.disconnect(sink)
            sink.stop()
        if not ws.closed:
            await ws.close()
    return ws


def add_routes(app: web.Application) -> None:
    app.router.add_get("/ws", ws_handler)
