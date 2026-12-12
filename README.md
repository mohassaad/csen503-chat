# CSEN 503 chat

Real-time web chat. A laptop runs the server; phones are web clients on the same Wi-Fi.
HTTP and WebSocket are hand-written on raw sockets (Python, asyncio). SQLite for storage. Group chat and end-to-end encryption.

- Final decisions: `docs/decisions.pdf`
- Rules everything follows: `docs/contract.md`
- Test results behind the decisions: `bench/benchmarks.md`
- Instructions for each member (copy into your AI tool): `docs/prompts/`

## Run (once built)
    python -m server.main        # then open http://<laptop-ip>:8000 on a phone

## Team and files
| Member | Area | Files |
|---|---|---|
| Mostafa | server core, metrics, benchmarks | `server/main.py`, `server/transport/{tcp_server,connection,metrics}.py`, `dashboard.html`, `bench/{latency,protocol_compare,scalability}.py` |
| Ahmed | protocols and client transport | `server/transport/{router,http_proto,websocket_proto}.py`, `client/transport.js`, `docs/contract.md` |
| Assaad | chat logic and database | `server/app/*`, `tests/test_integration.py` |
| Omar | phone app and encryption | `client/*` (except `transport.js`), `bench/encryption_compare.py` |

## Git workflow (everyone)
1. `git checkout main && git pull`
2. `git checkout -b <yourname>/<topic>` (for example `assaad/chat-logic`)
3. Work only in your own files. Commit often with clear messages. Push your branch: `git push -u origin <yourname>/<topic>`
4. Open a pull request into `main`. Another member reviews. Merge. Then `git pull` again.
5. Never push straight to `main`, and never edit someone else's files. To change the contract, open a pull request that edits `docs/contract.md`.
