"""Frame encoding and validation, shared by both protocols (docs/protocol.md section 2).

`parse()` turns one received text payload into a checked dict or raises FrameError. After this
point the hub can trust every field's type and size. `encode()` is the only place frames become
text, so both protocols put exactly the same bytes on the wire.
"""

from __future__ import annotations

import json

MAX_BODY = 64 * 1024  # characters in a message body
MAX_ID = 64
MAX_NAME = 40
MAX_MEMBERS = 50


class FrameError(ValueError):
    def __init__(self, message: str, frame_id: str | None = None):
        super().__init__(message)
        self.frame_id = frame_id

    def to_frame(self) -> dict:
        out = {"t": "error", "code": "bad_frame", "message": str(self)}
        if self.frame_id is not None:
            out["id"] = self.frame_id
        return out


def encode(frame: dict) -> str:
    # ensure_ascii=False keeps Arabic and emoji as UTF-8 instead of \uXXXX escapes (smaller, readable in logs).
    return json.dumps(frame, ensure_ascii=False, separators=(",", ":"))


def parse(text: str | bytes, *, ws: bool = False) -> dict:
    try:
        f = json.loads(text)
    except (ValueError, UnicodeDecodeError) as exc:
        raise FrameError("Frame is not valid JSON.") from exc
    if not isinstance(f, dict):
        raise FrameError("Frame must be a JSON object.")

    t = f.get("t")
    fid = f.get("id") if isinstance(f.get("id"), str) else None
    check = _CHECKS.get(t)
    if check is None:
        raise FrameError(f"Unknown frame type {t!r}.", fid)
    if t == "ping" and not ws:
        raise FrameError("ping is only used over WebSocket.", fid)
    return check(f, fid, ws)


# ---- one checker per client frame type ----


def _hello(f, fid, ws):
    last = f.get("lastSeq", 0)
    if not _is_int(last) or last < 0:
        raise FrameError("hello.lastSeq must be a non-negative integer.")
    out = {"t": "hello", "lastSeq": last}
    if ws:
        if not isinstance(f.get("token"), str):
            raise FrameError("hello.token is required over WebSocket.")
        out["token"] = f["token"]
    return out


def _msg(f, fid, ws):
    _need_id(f, fid)
    to = f.get("to")
    if not (isinstance(to, dict) and to.get("kind") in ("user", "group") and _short_str(to.get("id"), MAX_ID)):
        raise FrameError("msg.to must be {kind: 'user'|'group', id}.", fid)
    body = f.get("body")
    if not isinstance(body, str) or body == "" or len(body) > MAX_BODY:
        raise FrameError(f"msg.body must be a non-empty string of at most {MAX_BODY} characters.", fid)
    enc = f.get("enc", False)
    ts = f.get("ts", 0)
    if not isinstance(enc, bool) or not _is_int(ts):
        raise FrameError("msg.enc must be a boolean and msg.ts an integer.", fid)
    return {"t": "msg", "id": f["id"], "to": {"kind": to["kind"], "id": to["id"]}, "body": body, "enc": enc, "ts": ts}


def _group_create(f, fid, ws):
    _need_id(f, fid)
    name = f.get("name")
    if not (_short_str(name, MAX_NAME) and name.strip()):
        raise FrameError(f"group.create.name must be 1-{MAX_NAME} characters.", fid)
    return {"t": "group.create", "id": f["id"], "name": name.strip(), "members": _members(f, fid)}


def _group_add(f, fid, ws):
    _need_id(f, fid)
    if not _short_str(f.get("group"), MAX_ID):
        raise FrameError("group.add.group must be a group id.", fid)
    return {"t": "group.add", "id": f["id"], "group": f["group"], "members": _members(f, fid)}


def _ping(f, fid, ws):
    return {"t": "ping"}


_CHECKS = {"hello": _hello, "msg": _msg, "group.create": _group_create, "group.add": _group_add, "ping": _ping}


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _short_str(v, limit: int) -> bool:
    return isinstance(v, str) and 0 < len(v) <= limit


def _need_id(f, fid):
    if not _short_str(fid, MAX_ID):
        raise FrameError(f"{f['t']}.id must be a string of 1-{MAX_ID} characters.")


def _members(f, fid) -> list[str]:
    members = f.get("members")
    if not (isinstance(members, list) and len(members) <= MAX_MEMBERS and all(_short_str(m, 24) for m in members)):
        raise FrameError(f"members must be a list of at most {MAX_MEMBERS} usernames.", fid)
    return list(dict.fromkeys(members))
