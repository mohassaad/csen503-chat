# CSEN 503 chat

Real-time web chat. A laptop runs the server; phones are web clients on the same Wi-Fi.
HTTP and WebSocket are hand-written on raw sockets (Python, asyncio). SQLite for storage. Group chat and end-to-end encryption.

- Final decisions: `docs/decisions.pdf`
- Rules everything follows: `docs/contract.md`
- Test results behind the decisions and the performance numbers: `bench/benchmarks.md`
- Instructions per member: `docs/prompts/`

## Run it (laptop)
Needs Python 3.11 or newer and Node 20 or newer.

    pip install -r requirements.txt            # only pytest, for the tests
    cd client && npm ci && npm run build && cd ..
    python -m server.main                      # listens on 0.0.0.0:8000 (set PORT=9000 to change)

Open `http://<laptop-ip>:8000` on each phone (same Wi-Fi). Find the laptop IP with `ipconfig` (Windows) or `ifconfig` / `ip a`.
Register two accounts, start a chat by typing the other username. The live metrics page is `http://<laptop-ip>:8000/dashboard` (JSON at `/metrics`).
The protocol is chosen in the app's Settings: WebSocket (default) or SSE + POST. The database is `chat.db` in the folder you start from (delete it to reset).
Windows may ask to allow Python through the firewall for private networks: allow it, or phones cannot connect.

## Tests and benchmarks

    python -m pytest -q                        # 66 tests, about 15 s: protocols, chat logic, end to end over real sockets
    python bench/latency.py --spawn            # latency
    python bench/protocol_compare.py --spawn   # WebSocket vs SSE + POST
    python bench/scalability.py --spawn        # 10 to 500 clients
    python bench/encryption_compare.py         # encrypted vs plain (needs: pip install pynacl; server must be running)

## How it fits together
    phone (React app, TweetNaCl encryption)
       |  WebSocket /ws   or   SSE /events + POST /api/send       (JSON frames, docs/contract.md)
    server/transport   tcp_server (asyncio) -> router -> http_proto / websocket_proto, Conn per phone, metrics
    server/app         ChatService -> Store (SQLite + one writer thread), users, sessions, chats, messages
Messages get a global number from the server, are saved before they are acknowledged, and a phone that reconnects sends its last number and receives exactly what it missed.

## Team and files
| Member | Area | Files |
|---|---|---|
| Mostafa | server core, metrics, benchmarks | `server/main.py`, `server/transport/{tcp_server,connection,metrics}.py`, `dashboard.html`, `bench/{latency,protocol_compare,scalability,clients}.py` |
| Ahmed | protocols and client transport | `server/transport/{router,http_proto,websocket_proto}.py`, `client/src/net/transport.js`, `docs/contract.md` |
| Assaad | chat logic and database | `server/app/*`, `tests/test_integration.py` |
| Omar | phone app and encryption | `client/*` (except `transport.js`), `bench/encryption_compare.py` |

## Git workflow (everyone)
1. `git checkout main && git pull`
2. `git checkout -b <yourname>/<topic>`
3. Work only in your own files. Commit often with clear messages. `git push -u origin <yourname>/<topic>`
4. Open a pull request into `main`, ask another member to review, merge, then `git pull` again.
5. Never push straight to `main`, and never edit someone else's files. To change the contract, open a pull request that edits `docs/contract.md`.
