"""asyncio listening socket, one task per connection (A1). Owner: Mostafa."""
import asyncio
import os

from server.transport import metrics

HOST, PORT, BACKLOG = "0.0.0.0", int(os.environ.get("PORT", 8000)), 2048


class CountingReader:
    """StreamReader wrapper that counts bytes_in."""
    def __init__(self, reader):
        self._r = reader

    async def _count(self, coro):
        data = await coro
        metrics.inc("bytes_in", len(data))
        return data

    def read(self, n=-1):
        return self._count(self._r.read(n))

    def readexactly(self, n):
        return self._count(self._r.readexactly(n))

    def readline(self):
        return self._count(self._r.readline())

    def readuntil(self, sep=b"\n"):
        return self._count(self._r.readuntil(sep))

    def __getattr__(self, name):
        return getattr(self._r, name)


class CountingWriter:
    """StreamWriter wrapper that counts bytes_out."""
    def __init__(self, writer):
        self._w = writer

    def write(self, data):
        metrics.inc("bytes_out", len(data))
        self._w.write(data)

    def writelines(self, parts):
        self.write(b"".join(parts))

    def __getattr__(self, name):
        return getattr(self._w, name)


async def start(handler, host=HOST, port=PORT):
    """handler(reader, writer) is a coroutine that owns one TCP connection."""
    async def on_client(reader, writer):
        metrics.inc("connections_total")
        metrics.inc("connections_active")
        try:
            await handler(CountingReader(reader), CountingWriter(writer))
        except (ConnectionError, asyncio.IncompleteReadError, TimeoutError):
            pass
        except Exception as e:  # one bad client must not affect the others
            print("connection error:", repr(e))
        finally:
            metrics.inc("connections_active", -1)
            writer.close()

    return await asyncio.start_server(on_client, host, port, backlog=BACKLOG)


async def fallback(reader, writer):
    """Used until router.py exists: serves /metrics and /dashboard, else echoes."""
    data = await reader.read(4096)
    for path, kind in ((b"/metrics", "application/json"), (b"/dashboard", "text/html")):
        if data.startswith(b"GET " + path + b" "):
            body = metrics.json_bytes() if path == b"/metrics" else metrics.DASHBOARD.read_bytes()
            writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: {kind}; charset=utf-8\r\n"
                         f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
            return await writer.drain()
    while data:
        writer.write(data)
        await writer.drain()
        data = await reader.read(4096)
