"""Typed keys for the objects shared through the aiohttp application (app[KEY])."""

from aiohttp import web

from .core.auth import Auth
from .core.db import Database
from .core.hub import ChatHub
from .metrics.collector import Metrics

DB = web.AppKey("db", Database)
AUTH = web.AppKey("auth", Auth)
HUB = web.AppKey("hub", ChatHub)
METRICS = web.AppKey("metrics", Metrics)
