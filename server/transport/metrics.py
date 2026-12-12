"""Counters and JSON for GET /metrics (contract section 8, A8). Owner: Mostafa."""
import json
import time
from pathlib import Path

DASHBOARD = Path(__file__).with_name("dashboard.html")
_start = time.monotonic()
_last = (_start, 0)  # (time, message total) at the previous rate sample
_rate = 0.0
active = {"ws": 0, "sse": 0}
counters = dict.fromkeys((
    "connections_total", "connections_active", "msgs_in", "msgs_out", "bytes_in",
    "bytes_out", "sockets_closed_clean", "sockets_closed_error", "acks_sent",
    "duplicates_dropped"), 0)


def inc(name, n=1):
    counters[name] += n


def snapshot():
    global _last, _rate
    now = time.monotonic()
    total = counters["msgs_in"] + counters["msgs_out"]
    if now - _last[0] >= 1:
        _rate = (total - _last[1]) / (now - _last[0])
        _last = (now, total)
    return {**counters, "uptime_s": round(now - _start, 1),
            "active_by_protocol": dict(active), "msgs_per_s": round(_rate, 1)}


def json_bytes():
    return json.dumps(snapshot()).encode()
