"""Dev server for client/src/net/transport.e2e.mjs: real router, fake chat handler and auth, port 8123.
Run from the repo root:  python server/transport/tests/e2e_server.py   then   node client/src/net/transport.e2e.mjs"""
import asyncio, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))
sys.path.insert(0, HERE)
from proto_helpers import FakeAuth, FakeHandler
from server.transport.router import Router
async def main():
    r = Router(FakeHandler(), FakeAuth())
    s = await asyncio.start_server(r.handle, "127.0.0.1", 8123, limit=2**20)
    print("ready", flush=True)
    async with s: await s.serve_forever()
asyncio.run(main())
