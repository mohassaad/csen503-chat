"""GET /api/metrics (JSON snapshot) and GET /metrics (live page that refreshes itself every second)."""

from pathlib import Path

from aiohttp import web

from ..context import HUB, METRICS

DASHBOARD = Path(__file__).with_name("dashboard.html")


async def metrics_json(request: web.Request) -> web.Response:
    return web.json_response(request.app[METRICS].snapshot(request.app[HUB]))


async def dashboard(request: web.Request) -> web.FileResponse:
    return web.FileResponse(DASHBOARD)


def add_routes(app: web.Application) -> None:
    app.router.add_get("/api/metrics", metrics_json)
    app.router.add_get("/metrics", dashboard)
