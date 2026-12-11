"""ChatHub: the chat logic, shared by both application-layer protocols.

The hub never touches a socket. Each connected device is a *sink*: any object with
`user`, `protocol` and a non-blocking `push(frame)`. The WebSocket handler and the HTTP session
both implement it (server/protocols/). So the rules below are written once and behave the same on
both protocols:

- hello        -> welcome + every message the user missed (docs/protocol.md rule 4)
- msg          -> store once per (sender, id), ack the sender, push to every device of every recipient
- group.create -> store the group, tell every member
- group.add    -> creator only (decision B8); new members also receive the group's history (B9)
- ping         -> pong

`handle()` returns the frames meant for the device that sent the request. Frames for other devices
are pushed to their sinks. A sink must never block, so one slow phone cannot hold up the others.
"""

from __future__ import annotations

import logging
import time
from typing import Protocol

from .db import Database, message_frame

log = logging.getLogger("chat")


class Sink(Protocol):
    user: str
    protocol: str  # "ws" or "http"

    def push(self, frame: dict) -> None: ...


def error(code: str, message: str, frame_id: str | None = None) -> dict:
    out = {"t": "error", "code": code, "message": message}
    if frame_id is not None:
        out["id"] = frame_id
    return out


class ChatHub:
    def __init__(self, db: Database, metrics=None):
        self.db = db
        self.metrics = metrics
        self.sinks: dict[str, set[Sink]] = {}  # user -> that user's connected devices

    # ---- connections and presence ----

    def connect(self, sink: Sink) -> None:
        devices = self.sinks.setdefault(sink.user, set())
        first = not devices
        devices.add(sink)
        log.info("connect    %-12s via %-4s (%d device(s))", sink.user, sink.protocol, len(devices))
        if self.metrics:
            self.metrics.connection_opened(sink.protocol)
        if first:
            self._broadcast({"t": "presence", "user": sink.user, "online": True}, skip=sink)

    def disconnect(self, sink: Sink) -> None:
        devices = self.sinks.get(sink.user)
        if not devices or sink not in devices:
            return
        devices.discard(sink)
        log.info("disconnect %-12s via %-4s (%d device(s) left)", sink.user, sink.protocol, len(devices))
        if self.metrics:
            self.metrics.connection_closed(sink.protocol)
        if not devices:
            del self.sinks[sink.user]
            self._broadcast({"t": "presence", "user": sink.user, "online": False})

    def is_online(self, user: str) -> bool:
        return bool(self.sinks.get(user))

    def all_sinks(self) -> list[Sink]:
        return [s for devices in self.sinks.values() for s in devices]

    def users(self) -> list[dict]:
        return [{"name": n, "online": self.is_online(n)} for n in self.db.user_names()]

    # ---- frames ----

    def handle(self, sink: Sink, frame: dict) -> list[dict]:
        """Apply one validated client frame (see server/protocols/frames.py). Returns the replies for `sink`."""
        handler = {
            "hello": self._hello,
            "msg": self._msg,
            "group.create": self._group_create,
            "group.add": self._group_add,
            "ping": lambda _s, _f: [{"t": "pong"}],
        }[frame["t"]]
        return handler(sink, frame)

    def _hello(self, sink: Sink, f: dict) -> list[dict]:
        welcome = {
            "t": "welcome",
            "me": sink.user,
            "latestSeq": self.db.max_seq(),  # lets the client tell old history from new messages
            "users": self.users(),
            "groups": self.db.groups_of(sink.user),
        }
        missed = [message_frame(r) for r in self.db.messages_for(sink.user, f["lastSeq"])]
        if missed:
            log.info("replay     %-12s %d message(s) after seq %d", sink.user, len(missed), f["lastSeq"])
        return [welcome, *missed]

    def _msg(self, sink: Sink, f: dict) -> list[dict]:
        started = time.perf_counter()
        user, to = sink.user, f["to"]

        dup = self.db.find_message(user, f["id"])
        if dup is not None:  # resent after a lost ack: do not store or forward again
            log.info("duplicate  %-12s id=%s (already seq %d)", user, f["id"], dup["seq"])
            return [{"t": "ack", "id": f["id"], "seq": dup["seq"]}]

        if to["kind"] == "user":
            if self.db.get_user(to["id"]) is None:
                return [error("unknown_user", f"No user named {to['id']!r}.", f["id"])]
            recipients = {user, to["id"]}
        else:
            members = self.db.group_members(to["id"])
            if user not in members:
                return [error("not_member", "You are not a member of that group.", f["id"])]
            recipients = set(members)

        row = self.db.insert_message(f["id"], user, to["kind"], to["id"], f["body"], f["enc"], f["ts"])
        out = message_frame(row)
        # The server log shows exactly what the server holds: ciphertext when enc is true.
        log.info("msg #%-5d %s -> %s:%s enc=%s body=%s", row["seq"], user, to["kind"], to["id"], f["enc"], _preview(f["body"]))

        for r in recipients:
            for device in self.sinks.get(r, ()):
                if device is not sink:  # the sender's other devices get it too, this one gets the ack
                    device.push(out)

        if self.metrics:
            self.metrics.message_stored((time.perf_counter() - started) * 1000)
        return [{"t": "ack", "id": f["id"], "seq": row["seq"]}]

    def _group_create(self, sink: Sink, f: dict) -> list[dict]:
        user = sink.user
        members = list(dict.fromkeys([user, *f["members"]]))
        unknown = [m for m in members if self.db.get_user(m) is None]
        if unknown:
            return [error("unknown_user", f"Unknown user(s): {', '.join(unknown)}.", f["id"])]

        if not self.db.create_group(f["id"], f["name"], user, members):
            existing = self.db.get_group(f["id"])
            if existing["creator"] != user:
                return [error("bad_id", "A group with that id already exists.", f["id"])]
            return [{"t": "group", **existing}, {"t": "ack", "id": f["id"]}]  # resent create: same answer

        group = {"t": "group", **self.db.get_group(f["id"])}
        log.info("group      %s created %r with %s", user, f["name"], ", ".join(group["members"]))
        self._push_to_members(group, group["members"], skip=sink)
        return [group, {"t": "ack", "id": f["id"]}]

    def _group_add(self, sink: Sink, f: dict) -> list[dict]:
        group = self.db.get_group(f["group"])
        if group is None:
            return [error("unknown_group", "No such group.", f["id"])]
        if group["creator"] != sink.user:
            return [error("forbidden", "Only the group's creator can add members.", f["id"])]
        unknown = [m for m in f["members"] if self.db.get_user(m) is None]
        if unknown:
            return [error("unknown_user", f"Unknown user(s): {', '.join(unknown)}.", f["id"])]

        new = self.db.add_members(group["id"], f["members"])
        updated = {"t": "group", **self.db.get_group(group["id"])}
        if new:
            log.info("group      %s added %s to %r", sink.user, ", ".join(new), group["name"])
        self._push_to_members(updated, updated["members"], skip=sink)

        history = [message_frame(r) for r in self.db.group_history(group["id"])]
        for m in new:  # online new members get the old messages now; offline ones get them on hello
            for device in self.sinks.get(m, ()):
                for msg in history:
                    device.push(msg)
        return [updated, {"t": "ack", "id": f["id"]}]

    # ---- helpers ----

    def _push_to_members(self, frame: dict, members: list[str], skip: Sink | None = None) -> None:
        for m in members:
            for device in self.sinks.get(m, ()):
                if device is not skip:
                    device.push(frame)

    def _broadcast(self, frame: dict, skip: Sink | None = None) -> None:
        for device in self.all_sinks():
            if device is not skip:
                device.push(frame)


def _preview(body: str, limit: int = 60) -> str:
    text = repr(body)
    return text if len(text) <= limit else text[: limit - 3] + "..."
