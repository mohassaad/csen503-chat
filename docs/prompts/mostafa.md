# Instructions for Mostafa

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
git checkout -b mostafa/server-core
# ... work, commit often, small commits with clear messages ...
git add -A && git commit -m "your message"
git push -u origin mostafa/server-core
```
Then open a pull request from `mostafa/server-core` into `main` on GitHub, ask one other member to review, merge it, and run `git pull` on `main` again. Never push to `main` directly. Never edit files owned by someone else. Your commits count towards your grade: commit your own work from your own account, in several commits.

Merge order into `main`: Ahmed, then Mostafa, then Assaad, then Omar. If you finish early, keep testing against the contract and wait for earlier merges; then `git pull` and rebase your branch on `main`.

## Your area
**Role:** server core, metrics and benchmarks.

**Your files (only these):**
- `server/main.py`, `server/transport/tcp_server.py`, `server/transport/connection.py`, `server/transport/metrics.py`, `server/transport/dashboard.html`
- `server/transport/tests/test_echo.py`
- `bench/latency.py`, `bench/protocol_compare.py`, `bench/scalability.py`

**Decisions you own:** A1 asyncio plus one DB-writer thread, A6 ping/pong with timeout, A7 plain HTTP, A8 metrics, B13 accept and state the plain-HTTP limitation, D1 libraries allowed, D2 what to report, D4 git workflow.

**Build, in this order:**
1. `tcp_server.py`: `asyncio.start_server` on `0.0.0.0:8000`, backlog 2048, one task per connection. It hands each connection to Ahmed's HTTP/WebSocket code (`server/transport/router.py`). Until Ahmed merges, write your echo test against a plain TCP echo.
2. `connection.py`: class `Conn` with `user`, `protocol` (`ws` or `sse`), `send(frame)` that only puts the frame in a queue (never blocks the sender), a writer task that drains the queue, and `last_seen`. After 75 s without a frame the connection is closed and `on_disconnect` is called. A failure on one socket must not affect others.
3. `metrics.py`: the counters in contract section 8, and `GET /metrics` JSON. `dashboard.html` fetches it every second and shows connections per protocol, messages per second, bytes in and out, closed sockets and uptime. A8.
4. `main.py`: start the server, the metrics, and Assaad's `store.py` writer thread. `python -m server.main`.
5. Benchmarks (D2, your three metrics): latency (average and p99), protocol comparison WebSocket vs SSE+POST on real phones if possible, scalability with 5, 50, 250 clients. Write results to `bench/results/` and add a table to `bench/benchmarks.md`. Reuse the method of the A3/A4 tests already in that file. Encrypted vs unencrypted is Omar's script; you run it.
6. Write the "Plain HTTP is a known limitation" paragraph for the report (B13).

**Done when:** `python -m server.main` runs, 250 simulated clients connect, killing one client's socket does not disturb others, `/metrics` and `/dashboard` work, and your pull request is merged after Ahmed's.
