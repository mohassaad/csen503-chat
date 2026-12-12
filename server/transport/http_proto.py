"""HTTP/1.1 by hand (decision A2): request parser, response builders, Server-Sent Events (A4).

Owner: Ahmed. Spec: docs/contract.md section 2. Standard library only.
"""
import asyncio
import json
from urllib.parse import parse_qsl, urlsplit

MAX_HEADER_BYTES = 16 * 1024
MAX_BODY_BYTES = 1024 * 1024

REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
           404: "Not Found", 405: "Method Not Allowed", 408: "Request Timeout", 409: "Conflict",
           413: "Payload Too Large", 500: "Internal Server Error"}


class HttpError(Exception):
    def __init__(self, status, message=""):
        super().__init__(message or REASONS.get(status, ""))
        self.status = status


class Request:
    __slots__ = ("method", "path", "query", "headers", "body", "version")

    def __init__(self, method, path, query, headers, body, version):
        self.method, self.path, self.query = method, path, query
        self.headers, self.body, self.version = headers, body, version

    @property
    def keep_alive(self):
        conn = self.headers.get("connection", "").lower()
        if self.version == "HTTP/1.0":
            return conn == "keep-alive"
        return conn != "close"

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "bad json")

    def bearer(self):
        auth = self.headers.get("authorization", "")
        return auth[7:].strip() if auth[:7].lower() == "bearer " else None


async def read_request(reader):
    """Read one request. Returns None if the peer closed before sending anything."""
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError as e:
        if not e.partial:
            return None
        raise HttpError(400, "truncated request")
    except asyncio.LimitOverrunError:
        raise HttpError(413, "headers too large")
    if len(head) > MAX_HEADER_BYTES:
        raise HttpError(413, "headers too large")
    try:
        lines = head[:-4].decode("latin-1").split("\r\n")
        method, target, version = lines[0].split(" ")
    except ValueError:
        raise HttpError(400, "bad request line")
    headers = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep:
            raise HttpError(400, "bad header")
        headers[name.strip().lower()] = value.strip()
    parts = urlsplit(target)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    body = b""
    if "content-length" in headers:
        try:
            n = int(headers["content-length"])
        except ValueError:
            raise HttpError(400, "bad content-length")
        if n < 0 or n > MAX_BODY_BYTES:
            raise HttpError(413, "body too large")
        try:
            body = await reader.readexactly(n)
        except asyncio.IncompleteReadError:
            raise HttpError(400, "truncated body")
    return Request(method.upper(), parts.path, query, headers, body, version)


def response(status, body=b"", ctype="text/plain; charset=utf-8", headers=None, keep_alive=True):
    if isinstance(body, str):
        body = body.encode("utf-8")
    h = [f"HTTP/1.1 {status} {REASONS.get(status, 'OK')}",
         f"Content-Type: {ctype}", f"Content-Length: {len(body)}",
         f"Connection: {'keep-alive' if keep_alive else 'close'}", "Cache-Control: no-store"]
    for k, v in (headers or {}).items():
        h.append(f"{k}: {v}")
    return ("\r\n".join(h) + "\r\n\r\n").encode("latin-1") + body


def json_response(obj, status=200, keep_alive=True):
    return response(status, json.dumps(obj, separators=(",", ":")), "application/json", keep_alive=keep_alive)


# --- Server-Sent Events -------------------------------------------------------------------------

def sse_headers():
    return (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n"
            b"Connection: keep-alive\r\nX-Accel-Buffering: no\r\n\r\n")


def sse_event(frame):
    """One SSE event carrying a JSON frame (contract section 2)."""
    return b"data: " + json.dumps(frame, separators=(",", ":")).encode("utf-8") + b"\n\n"


SSE_KEEPALIVE = b": ping\n\n"
