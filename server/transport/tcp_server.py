"""Owner: Mostafa. asyncio listening socket, one task per connection (A1). Reads bytes, picks HTTP or WebSocket, calls the router. Closes bad sockets without touching others (A6).

Spec: docs/contract.md and docs/decisions.pdf. Not implemented yet.
"""
