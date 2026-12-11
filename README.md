<img src="client/public/zajel-icon.png" alt="Zajel logo" width="64" align="left" />

# Zajel

**Zajel** is our CSEN 503 project: a real-time messaging app for phones on the same Wi-Fi. A laptop runs the server; each phone opens
the chat in its browser. Messages travel over **two application-layer protocols that you pick per
phone**: a WebSocket protocol, and a plain-HTTP request/response protocol with long-polling. Both
can be used at the same time, so a WebSocket phone can chat with an HTTP phone.

**Additional features (graded):** group chat and symmetric end-to-end encryption.
**Also included:** accounts with hashed passwords and SQLite storage (history survives restarts and
appears on a second device), a live metrics page, and benchmark scripts.

## Run it

You need Python 3.10+ and Node.js 18+ on the laptop. Nothing is installed on the phones.

```bash
# 1. Server dependencies (once)
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. Build the web client (once, and after changing client/)
npm --prefix client install
npm --prefix client run build

# 3. Start the server
python -m server
```

The server prints two addresses, for example:

```
  Zajel chat: http://192.168.1.43:8080/
  Metrics:    http://192.168.1.43:8080/metrics
```

- **Phones:** join the same Wi-Fi or hotspot and open the Chat address. Register, pick
  *WebSocket* or *HTTP long-polling*, and chat. The protocol can be switched later from the top bar.
- **Metrics:** open the Metrics address on the laptop. It updates every second.
- Options: `python -m server --port 9000 --db data/chat.db`. Use `--db :memory:` for a throwaway
  database, and `--quiet` to hide the per-message log.

**Before the demo:**
- Set every phone's auto-lock to 10 minutes or more.
- Allow Python through the laptop's firewall. macOS asks on the first run.
- Check that the hotspot does not isolate clients: each phone must be able to open the Chat address.

**Client development with hot reload:** run `python -m server` and `npm --prefix client run dev`,
then open the address Vite prints. Vite forwards `/api` and `/ws` to the Python server.

## How it is organised

```
server/                  Python, aiohttp + asyncio: one process, one port
  __main__.py            entry point (python -m server)
  app.py                 wires the routes and serves the built client
  core/                  chat logic, the same for both protocols
    db.py                SQLite: users, tokens, groups, messages (global seq, UNIQUE(sender, id))
    auth.py              scrypt password hashing and login tokens
    hub.py               ChatHub: ack, dedupe, fan-out, offline replay, groups, presence
  protocols/             the application-layer protocols
    frames.py            JSON frame validation, shared by both
    websocket.py         Protocol A: WebSocket at /ws
    http_poll.py         Protocol B: HTTP POST + long-poll GET
    rest.py              register / login / users
  metrics/               live statistics: JSON at /api/metrics, page at /metrics
client/                  React + Vite web app (mobile first)
  src/net/               one transport interface, a WebSocket and an HTTP implementation
  src/state/             ChatStore: outbox, sync, dedupe, groups, encryption
  src/crypto/            end-to-end encryption (TweetNaCl)
  src/components/        screens and dialogs
tests/                   pytest: hub rules and both protocols end to end
bench/                   latency, protocol comparison, scalability, encrypted vs plain
docs/protocol.md         the wire protocol: every frame, field and rule
```

## Design in brief

Full details are in [docs/protocol.md](docs/protocol.md).

- **One frame format, two protocols.** Every frame is a JSON object with a type `t`. The protocols
  differ only in how frames travel:
  - **WebSocket:** one persistent connection; the server pushes; one WebSocket frame = one message.
  - **HTTP:** every send is a `POST`. Receiving is a `GET` that the server holds open for up to 6 s
    until something arrives. One request body = one frame.
- **No loss.** The phone keeps each message in an outbox (saved in `localStorage`) until the server
  acknowledges it, and resends after every reconnect and every 3 s.
- **No duplicates.**
  - The phone gives every message a UUID.
  - The server stores each `(sender, id)` only once and answers a resend with the same ack.
  - The phone also ignores any id it already shows.
- **Order and offline sync.**
  - The server numbers every stored message with one global counter (`seq`).
  - On every reconnect the phone sends `hello{lastSeq}`, and the server replays everything newer.
  - That is how missed messages appear by themselves after airplane mode.
- **Dead connections.**
  - WebSocket: the phone pings every 4 s, and 10 s of silence closes the socket.
  - HTTP: a device that has not polled for 10 s is dropped.
  - Either way the user shows as offline within about 10 s.
- **Groups.**
  - The creator picks the members, and only the creator can add more later.
  - New members receive the group's full history.
  - Group messages never appear in one-to-one chats.
- **End-to-end encryption.**
  - Per chat, everyone types the same passphrase on their own phone (agreed in person).
  - The key is derived from it (5,000 × SHA-512, salted with the chat id) and never sent anywhere.
  - Bodies are encrypted with XSalsa20-Poly1305 (TweetNaCl `secretbox`).
  - The server log shows only ciphertext.

## Tests and benchmarks

```bash
pytest                                                  # 21 tests, about 5 s

# Benchmarks: start a separate throwaway server so bench users do not fill the real database
python -m server --port 8090 --db :memory: --quiet
python -m bench.latency            --url http://localhost:8090 --count 100
python -m bench.scalability        --url http://localhost:8090 --protocol ws   --clients 2 5 10 20 40
python -m bench.scalability        --url http://localhost:8090 --protocol http --clients 2 5 10 20 40
python -m bench.encryption_compare --url http://localhost:8090 --count 100
```

Results are printed as tables and saved to `bench/results/`. Run them from a second laptop on the
Wi-Fi (`--url http://<server-ip>:8090`) to include the real network.

## Known limits

- Plain HTTP on the local network: the login and token are not protected by TLS. Message contents
  are protected only in chats that have a key.
- The passphrase-to-key step is slower to guess than a plain hash but weaker than PBKDF2 or Argon2.
  Everyone in the chat must type the same passphrase.
- A group's creator cannot remove members, and members cannot leave.
- After a full page reload the phone downloads the whole history again (it keeps no local copy).
