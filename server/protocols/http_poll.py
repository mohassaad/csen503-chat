"""Protocol B: plain HTTP request/response with long-polling (docs/protocol.md section 5).

HTTP has no open connection the server could push into, so each phone opens a *session*: a
numbered queue of frames waiting for it.

POST /api/session            -> {sid}                 open a queue for this device
POST /api/send?sid=S         body: one client frame   -> {frames}: direct replies (ack, welcome + replay)
GET  /api/poll?sid=S&ack=N   -> {frames, last}        frames numbered above N; waits up to POLL_HOLD s

Reliability: a frame stays in the queue until the phone confirms it by sending its number back as
`ack` in the next poll. If a poll reply is lost on the way, the same frames are returned again.

Liveness: a session whose last poll started more than SESSION_TIMEOUT s ago is closed and the user
counted offline. A healthy phone starts a new poll at least every POLL_HOLD s.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time

from aiohttp import web

from ..context import HUB, METRICS
from .frames import FrameError, encode, parse
from .rest import bearer_user

log = logging.getLogger("chat.http")

POLL_HOLD = 6.0  # longest time the server holds a poll open with nothing to send
SESSION_TIMEOUT = 10.0  # no poll for this long = phone gone
MAX_QUEUE = 5000  # frames waiting for one device before the session is dropped


class HttpSession:
    """One phone using the HTTP protocol, as seen by the hub."""

    protocol = "http"

    def __init__(self, sid: str, user: str):
        self.sid = sid
        self.user = user
        self.queue: list[tuple[int, dict]] = []  # (number, frame), numbers increase
        self.counter = 0
        self.wakeup = asyncio.Event()
        self.last_seen = time.monotonic()
        self.closed = False

    def push(self, frame: dict) -> None:
        self.counter += 1
        self.queue.append((self.counter, frame))
        self.wakeup.set()

    def confirm(self, ack: int) -> None:
        """The phone has every frame numbered <= ack: forget them."""
        self.queue = [(n, f) for n, f in self.queue if n > ack]

    async def wait(self, timeout: float) -> None:
        if self.queue or self.closed:
            return
        self.wakeup.clear()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.wakeup.wait(), timeout)


class Sessions:
    def __init__(self, app: web.Application):
        self.app = app
        self.by_sid: dict[str, HttpSession] = {}
        self.sweeper: asyncio.Task | None = None

    def open(self, user: str) -> HttpSession:
        session = HttpSession(secrets.token_urlsafe(16), user)
        self.by_sid[session.sid] = session
        self.app[HUB].connect(session)
        return session

    def get(self, sid: str | None, user: str) -> HttpSession:
        session = self.by_sid.get(sid or "")
        if session is None or session.user != user:
            raise web.HTTPNotFound(text='{"error":"Unknown session."}', content_type="application/json")
        return session

    def close(self, session: HttpSession, reason: str) -> None:
        if self.by_sid.pop(session.sid, None) is None:
            return
        session.closed = True
        session.wakeup.set()  # release a poll that is still waiting
        log.info("session of %s closed (%s)", session.user, reason)
        self.app[HUB].disconnect(session)

    async def sweep_forever(self) -> None:
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            for s in list(self.by_sid.values()):
                if now - s.last_seen > SESSION_TIMEOUT:
                    self.close(s, f"no poll for {SESSION_TIMEOUT:.0f} s")
                elif len(s.queue) > MAX_QUEUE:
                    self.close(s, "queue overflow")


SESSIONS = web.AppKey("http_sessions", Sessions)


def _reply(request: web.Request, payload: dict) -> web.Response:
    text = encode(payload)
    request.app[METRICS].frame_out("http", len(text.encode()))
    return web.Response(text=text, content_type="application/json")


async def open_session(request: web.Request) -> web.Response:
    user = bearer_user(request)
    session = request.app[SESSIONS].open(user)
    return _reply(request, {"sid": session.sid})


async def send(request: web.Request) -> web.Response:
    user = bearer_user(request)
    session = request.app[SESSIONS].get(request.query.get("sid"), user)
    session.last_seen = time.monotonic()
    raw = await request.read()
    request.app[METRICS].frame_in("http", len(raw))
    try:
        frame = parse(raw)
    except FrameError as e:
        return _reply(request, {"frames": [e.to_frame()]})
    return _reply(request, {"frames": request.app[HUB].handle(session, frame)})


async def poll(request: web.Request) -> web.Response:
    user = bearer_user(request)
    session = request.app[SESSIONS].get(request.query.get("sid"), user)
    try:
        ack = int(request.query.get("ack", "0"))
    except ValueError:
        raise web.HTTPBadRequest(text='{"error":"ack must be an integer."}', content_type="application/json")

    session.last_seen = time.monotonic()
    session.confirm(ack)
    await session.wait(POLL_HOLD)
    if session.closed:
        raise web.HTTPNotFound(text='{"error":"Unknown session."}', content_type="application/json")
    frames = [f for _, f in session.queue]
    last = session.queue[-1][0] if session.queue else ack
    return _reply(request, {"frames": frames, "last": last})


async def _start_sweeper(app: web.Application) -> None:
    app[SESSIONS].sweeper = asyncio.create_task(app[SESSIONS].sweep_forever())


async def _stop_sweeper(app: web.Application) -> None:
    sessions = app[SESSIONS]
    if sessions.sweeper:
        sessions.sweeper.cancel()
    for s in list(sessions.by_sid.values()):
        sessions.close(s, "server stopping")


def add_routes(app: web.Application) -> None:
    app[SESSIONS] = Sessions(app)
    app.on_startup.append(_start_sweeper)
    app.on_shutdown.append(_stop_sweeper)
    app.router.add_post("/api/session", open_session)
    app.router.add_post("/api/send", send)
    app.router.add_get("/api/poll", poll)
