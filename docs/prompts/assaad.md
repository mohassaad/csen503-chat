# Instructions for Assaad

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
git checkout -b assaad/chat-logic
# ... work, commit often, small commits with clear messages ...
git add -A && git commit -m "your message"
git push -u origin assaad/chat-logic
```
Then open a pull request from `assaad/chat-logic` into `main` on GitHub, ask one other member to review, merge it, and run `git pull` on `main` again. Never push to `main` directly. Never edit files owned by someone else. Your commits count towards your grade: commit your own work from your own account, in several commits.

Merge order into `main`: Ahmed, then Mostafa, then Assaad, then Omar. If you finish early, keep testing against the contract and wait for earlier merges; then `git pull` and rebase your branch on `main`.

## Your area
**Role:** chat logic and database (the heart of the server).

**Your files (only these):**
- `server/app/chat_service.py`, `messages.py`, `chats.py`, `users.py`, `sessions.py`, `store.py`
- tests: `server/app/tests/*`, `tests/test_integration.py`

**Decisions you own:** B1 username and password, B2 global counter and the 10 rules, B3 no duplicates, B4 acknowledge and retry, B5 SQLite, B7 chat model, B8 group membership, B9 whole history for new members, B10 PBKDF2.

**Build, in this order:**
1. `store.py`: SQLite in WAL mode (`PRAGMA journal_mode=WAL; synchronous=NORMAL`). Tables: users, messages (`seq INTEGER PRIMARY KEY`, `cid`, `sender`, `chat`, `body`, `enc`, `ts`, `UNIQUE(sender,cid)`), chats, members. **One writer thread** takes all writes from a queue, assigns `seq` from the single global counter, commits in batches (about every 100 messages or 20 ms), then reports back to the event loop.
2. `users.py`: register (3 to 20 letters, digits or `_`, unique; password at least 6) and login with PBKDF2-HMAC-SHA256 and a random salt. `sessions.py`: random token (`secrets.token_urlsafe`) in an in-memory dict.
3. `messages.py` and `chat_service.py`: implement `on_connect`, `on_message`, `on_disconnect` (contract section 7). On a valid `msg`: queue to the writer, **save first**, then `ack{cid,seq}` to the sender and push `msg` to the other members who are online. A repeated `(sender,cid)` returns the original ack and is not stored again.
4. **Replay then live (rule 5):** on connect read messages with `seq > lastSeq` from the user's chats in order, send them, send `synced`, then release live pushes that waited in the queue. `lastSeq = 0` sends everything.
5. `chats.py`: direct chat id `dm:a|b`, groups `g:N`, `group.create`, `group.add` (any member), and on adding a member send them a `history` frame with the whole chat history.
6. Tests: duplicates, sync after reconnect, replay-then-live ordering, groups, bad tokens. `tests/test_integration.py`: 20 users, 10,000 messages, random disconnects, then everyone reconnects: **0 lost, 0 shown twice** (contract rule 10). You can copy the idea from `bench/benchmarks.md` (B2 and B6 tests).

**Done when:** all tests pass with a fake `Conn` object and your pull request is merged after Mostafa's.
