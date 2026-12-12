"""Entry point: python -m server.main (A1, A8). Owner: Mostafa; wiring by the integration merge.

Pieces: Store (SQLite + one writer thread, Assaad) -> ChatService (Assaad) -> Router (Ahmed, HTTP/WS/SSE)
-> tcp_server (Mostafa, asyncio sockets + byte counters) with Conn (Mostafa) per phone.
"""
import asyncio
import os

from server.app.chat_service import ChatService
from server.app.store import Store
from server.transport import http_proto, metrics, tcp_server
from server.transport.router import Router

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Metrics:
    """Lets ChatService count acks and dropped duplicates in the server metrics."""
    def incr(self, name, n=1):
        if name in metrics.counters:
            metrics.inc(name, n)


def build(db_path="chat.db", static_dir=None):
    """Create (store, service, router). Used by main() and by the end-to-end tests."""
    store = Store(db_path)
    store.start()
    service = ChatService(store, metrics=_Metrics())
    static_dir = static_dir or os.path.join(ROOT, "client", "dist")

    async def metrics_json(req):
        return http_proto.response(200, metrics.json_bytes(), "application/json")

    async def dashboard(req):
        return http_proto.response(200, metrics.DASHBOARD.read_bytes(), "text/html; charset=utf-8")

    router = Router(service, service, static_dir=static_dir, extra_routes={"/metrics": metrics_json, "/dashboard": dashboard})
    return store, service, router


async def main():
    store, service, router = build(os.environ.get("CHAT_DB", "chat.db"))
    server = await tcp_server.start(router.handle)
    print(f"listening on http://{tcp_server.HOST}:{tcp_server.PORT}  (dashboard: /dashboard)")
    try:
        async with server:
            await server.serve_forever()
    finally:
        router.shutdown()
        await service.aclose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
