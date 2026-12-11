"""Account endpoints over plain HTTP, used whichever messaging protocol the phone picks.

POST /api/register, POST /api/login -> {token, username}
GET  /api/users                      -> {users: [{name, online}]}
"""

from __future__ import annotations

from aiohttp import web

from ..context import AUTH, HUB
from ..core.auth import AuthError


def json_error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def bearer_user(request: web.Request) -> str:
    """The user owning the request's `Authorization: Bearer <token>`, or a 401."""
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else None
    user = request.app[AUTH].user_for(token)
    if user is None:
        raise web.HTTPUnauthorized(text='{"error":"Not logged in."}', content_type="application/json")
    return user


async def _credentials(request: web.Request) -> tuple[str, str]:
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='{"error":"Body must be JSON."}', content_type="application/json")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='{"error":"Body must be a JSON object."}', content_type="application/json")
    return body.get("username"), body.get("password")


async def register(request: web.Request) -> web.Response:
    name, password = await _credentials(request)
    try:
        token = await request.app[AUTH].register(name, password)
    except AuthError as e:
        return json_error(e.status, e.message)
    return web.json_response({"token": token, "username": name}, status=201)


async def login(request: web.Request) -> web.Response:
    name, password = await _credentials(request)
    try:
        token = await request.app[AUTH].login(name, password)
    except AuthError as e:
        return json_error(e.status, e.message)
    return web.json_response({"token": token, "username": name})


async def users(request: web.Request) -> web.Response:
    bearer_user(request)
    return web.json_response({"users": request.app[HUB].users()})


def add_routes(app: web.Application) -> None:
    app.router.add_post("/api/register", register)
    app.router.add_post("/api/login", login)
    app.router.add_get("/api/users", users)
