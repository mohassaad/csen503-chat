"""Live counters for the metrics page (rubric: "server real-time metrics and statistics").

Rates (per second) are averaged over a sliding window of the last WINDOW seconds, so they rise
while people chat and fall back to zero a few seconds after they stop.
"""

from __future__ import annotations

import time
from collections import deque

WINDOW = 5.0
PROTOCOLS = ("ws", "http")


class Metrics:
    def __init__(self):
        self.started = time.time()
        self.events: deque[tuple[float, str, str, int]] = deque()  # (time, kind, protocol, amount)
        self.bytes_in = dict.fromkeys(PROTOCOLS, 0)
        self.bytes_out = dict.fromkeys(PROTOCOLS, 0)
        self.opened = dict.fromkeys(PROTOCOLS, 0)
        self.closed = dict.fromkeys(PROTOCOLS, 0)
        self.messages = 0
        self.handle_ms: deque[float] = deque(maxlen=200)  # time the hub took to store + route a message

    # ---- recorded by the protocol handlers and the hub ----

    def connection_opened(self, protocol: str) -> None:
        self.opened[protocol] += 1

    def connection_closed(self, protocol: str) -> None:
        self.closed[protocol] += 1

    def frame_in(self, protocol: str, nbytes: int) -> None:
        self.bytes_in[protocol] += nbytes
        self._event("in", protocol, nbytes)

    def frame_out(self, protocol: str, nbytes: int) -> None:
        self.bytes_out[protocol] += nbytes
        self._event("out", protocol, nbytes)

    def message_stored(self, handle_ms: float) -> None:
        self.messages += 1
        self.handle_ms.append(handle_ms)
        self._event("msg", "", 1)

    # ---- read by /api/metrics ----

    def snapshot(self, hub) -> dict:
        now = time.time()
        self._trim(now)
        window = min(WINDOW, max(now - self.started, 1e-6))

        def rate(kind, protocol=None, count=False):
            total = sum(1 if count else n for _, k, p, n in self.events if k == kind and (protocol is None or p == protocol))
            return round(total / window, 2)

        sinks = hub.all_sinks()
        return {
            "uptime_s": round(now - self.started),
            "connections": {p: sum(1 for s in sinks if s.protocol == p) for p in PROTOCOLS} | {"total": len(sinks)},
            "online_users": sorted(hub.sinks),
            "registered_users": len(hub.db.user_names()),
            "messages_total": hub.db.max_seq(),
            "messages_this_run": self.messages,
            "messages_per_s": rate("msg", count=True),
            "frames_in_per_s": {p: rate("in", p, count=True) for p in PROTOCOLS},
            "frames_out_per_s": {p: rate("out", p, count=True) for p in PROTOCOLS},
            "bytes_in_per_s": {p: rate("in", p) for p in PROTOCOLS},
            "bytes_out_per_s": {p: rate("out", p) for p in PROTOCOLS},
            "bytes_in_total": self.bytes_in,
            "bytes_out_total": self.bytes_out,
            "connections_opened": self.opened,
            "connections_closed": self.closed,
            "avg_handle_ms": round(sum(self.handle_ms) / len(self.handle_ms), 3) if self.handle_ms else 0,
        }

    def _event(self, kind: str, protocol: str, amount: int) -> None:
        now = time.time()
        self.events.append((now, kind, protocol, amount))
        self._trim(now)

    def _trim(self, now: float) -> None:
        while self.events and now - self.events[0][0] > WINDOW:
            self.events.popleft()
