"""Entry point: python -m server.main (A1, A8). Owner: Mostafa."""
import asyncio
from functools import partial

from server.app import chat_service, store
from server.transport import router, tcp_server


async def main():
    db = None
    handler = tcp_server.fallback
    # Agreed with Assaad and Ahmed: Store(path).start()/stop(),
    # ChatService(store), router.handle(reader, writer, service).
    if hasattr(store, "Store") and hasattr(chat_service, "ChatService") and hasattr(router, "handle"):
        db = store.Store("chat.db")
        db.start()
        handler = partial(router.handle, service=chat_service.ChatService(db))
    else:
        print("router/store not merged yet: echo mode")
    server = await tcp_server.start(handler)
    print(f"listening on http://{tcp_server.HOST}:{tcp_server.PORT}  (dashboard: /dashboard)")
    try:
        async with server:
            await server.serve_forever()
    finally:
        if db:
            db.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
