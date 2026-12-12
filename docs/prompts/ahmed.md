# Instructions for Ahmed

Paste this whole file into your AI coding tool (Claude Code or similar) at the start of your session, in the root of the repository.

## Project in one paragraph
CSEN 503 real-time chat. A laptop runs a Python server (asyncio, standard library only, hand-written HTTP and WebSocket on raw sockets, SQLite). Phones are web clients on the same Wi-Fi. Features: many clients at once, offline sync with no loss and no duplicates, server metrics, graceful closed sockets, group chat, end-to-end encryption, registration and saved history. Goal: fast, efficient, low power. The assignment allows libraries, but we decided to hand-write the protocols because it measured faster.

## Read first (do not skip)
1. `docs/contract.md`: the frames, endpoints and the 10 rules. It is the law. Do not change it in your branch.
2. `docs/decisions.pdf`: all 33 final decisions.
3. `README.md`: git workflow.

## Git: exactly what to type
```
git clone https://github.com/mohassaad/csen503-chat   # skip if you have it
cd csen503-chat
git checkout main && git pull
git checkout -b ahmed/protocols
# ... work, commit often, small commits with clear messages ...
git add -A && git commit -m "your message"
git push -u origin ahmed/protocols
```
Then open a pull request from `ahmed/protocols` into `main` on GitHub, ask one other member to review, merge it, and run `git pull` on `main` again. Never push to `main` directly. Never edit files owned by someone else. Your commits count towards your grade: commit your own work from your own account, in several commits.

Merge order into `main`: Ahmed, then Mostafa, then Assaad, then Omar. If you finish early, keep testing against the contract and wait for earlier merges; then `git pull` and rebase your branch on `main`.

## Your area
**Role:** protocols and the client transport.

**Your files (only these):**
- `server/transport/http_proto.py`, `server/transport/websocket_proto.py`, `server/transport/router.py`
- tests: `server/transport/tests/test_http.py`, `server/transport/tests/test_websocket.py`
- `client/src/net/transport.js` (create it; Omar sets up the React app around it)

**Decisions you own:** A2 hand-written, A3 WebSocket main, A4 SSE to receive and POST to send, A5 JSON, B6 `lastSeq`, B12 token, C6 protocol setting, D3 report.

**Build, in this order:**
1. `http_proto.py`: read an HTTP/1.1 request from an asyncio stream (request line, headers, `Content-Length` body), write responses, keep-alive, and an SSE writer (`text/event-stream`, `data: <json>\n\n`).
2. `websocket_proto.py`: handshake (`Sec-WebSocket-Accept` = base64 of SHA-1 of key + the RFC GUID), read masked client frames, write unmasked server frames, ping/pong, close, **payloads above 65,535 bytes** (8-byte length) and **fragmented messages**. Text frames carry one JSON object.
3. `router.py`: the endpoints in contract section 2. Static files from `client/dist`. Parse `hello`, SSE `token`/`lastSeq`, `POST /api/send` with a Bearer token, and call Mostafa's `Conn`/handler interface from contract section 7. Until it exists, use a tiny fake handler in your tests.
4. `client/src/net/transport.js`: one interface for both protocols: `connect()`, `send(frame)`, `close()`, `on('open'|'close'|'message')`. WebSocket by default; SSE+POST if the settings say so (read `localStorage.protocol`, values `ws` or `sse`). Backoff reconnect 0.5 s to 5 s, reconnect on the browser `online` event, ping every 25 s. It always sends `lastSeq` on connect.
5. Tests with raw sockets for every item above, including a 100 KB message and a message split in three fragments.

**Done when:** your tests pass, a browser can connect on both protocols to the fake handler, and your pull request is merged first.
