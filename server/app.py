"""Builds the aiohttp application: one process, one port, both protocols, the metrics page and the client.

Routes:
  /api/register /api/login /api/users     accounts (protocols/rest.py)
  /ws                                     Protocol A: WebSocket (protocols/websocket.py)
  /api/session /api/send /api/poll        Protocol B: HTTP long-polling (protocols/http_poll.py)
  /api/metrics /metrics                   live statistics (metrics/)
  / and /assets/...                       the built React client (client/dist)
"""

from __future__ import annotations

from pathlib import Path

from aiohttp import web

from .context import AUTH, DB, HUB, METRICS
from .core.auth import Auth
from .core.db import Database
from .core.hub import ChatHub
from .metrics import routes as metrics_routes
from .metrics.collector import Metrics
from .protocols import http_poll, rest, websocket

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CLIENT = ROOT / "client" / "dist"

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Zajel: client not built</title>
<p style="font-family:system-ui;padding:2rem">The server is running, but the client has not been built.
Run <code>npm --prefix client install</code> and <code>npm --prefix client run build</code>, then reload.
Live metrics: <a href="/metrics">/metrics</a></p>"""


def create_app(db_path: str | Path = ":memory:", client_dir: str | Path = DEFAULT_CLIENT) -> web.Application:
    app = web.Application(client_max_size=256 * 1024)
    db = Database(db_path)
    metrics = Metrics()
    app[DB] = db
    app[AUTH] = Auth(db)
    app[METRICS] = metrics
    app[HUB] = ChatHub(db, metrics)

    rest.add_routes(app)
    websocket.add_routes(app)
    http_poll.add_routes(app)
    metrics_routes.add_routes(app)
    _add_client(app, Path(client_dir))

    app.on_shutdown.append(_close_websockets)
    app.on_cleanup.append(_close_db)
    return app


def _add_client(app: web.Application, client_dir: Path) -> None:
    index = client_dir / "index.html"

    async def index_page(_request: web.Request) -> web.StreamResponse:
        if index.exists():
            return web.FileResponse(index, headers={"Cache-Control": "no-cache"})
        return web.Response(text=NOT_BUILT, content_type="text/html")

    app.router.add_get("/", index_page)
    if client_dir.exists():
        app.router.add_static("/", client_dir)  # registered last, so /api and /ws win


async def _close_websockets(app: web.Application) -> None:
    for sink in app[HUB].all_sinks():
        if sink.protocol == "ws":
            await sink.ws.close(code=1001, message=b"server shutdown")


async def _close_db(app: web.Application) -> None:
    app[DB].close()
