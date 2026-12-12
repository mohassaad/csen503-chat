"""Server accepts many clients, echoes, and survives a killed socket. Owner: Mostafa."""
import asyncio

from server.transport import metrics, tcp_server
from server.transport.connection import Conn


def test_250_clients_and_one_killed():
    async def run():
        server = await tcp_server.start(tcp_server.fallback, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        clients = await asyncio.gather(*(asyncio.open_connection("127.0.0.1", port) for _ in range(250)))
        clients[0][1].transport.abort()

        async def echo(i, reader, writer):
            writer.write(b"hi %d\n" % i)
            assert await reader.readline() == b"hi %d\n" % i

        await asyncio.wait_for(asyncio.gather(*(echo(i, *c) for i, c in enumerate(clients) if i)), 10)
        for _, writer in clients:
            writer.close()
        server.close()

    asyncio.run(run())


def test_idle_connection_is_closed_once():
    async def run():
        gone = []

        async def handler(reader, writer):
            Conn(writer, "ws", lambda f: b"x", gone.append, timeout=0.2)
            await reader.read()

        server = await tcp_server.start(handler, "127.0.0.1", 0)
        reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
        try:
            assert await asyncio.wait_for(reader.read(), 2) == b""
        except ConnectionError:
            pass  # abort may show as a reset
        assert len(gone) == 1 and metrics.active["ws"] == 0
        writer.close()
        server.close()

    asyncio.run(run())
