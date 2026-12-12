# Instructions for Omar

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
git checkout -b omar/client
# ... work, commit often, small commits with clear messages ...
git add -A && git commit -m "your message"
git push -u origin omar/client
```
Then open a pull request from `omar/client` into `main` on GitHub, ask one other member to review, merge it, and run `git pull` on `main` again. Never push to `main` directly. Never edit files owned by someone else. Your commits count towards your grade: commit your own work from your own account, in several commits.

Merge order into `main`: Ahmed, then Mostafa, then Assaad, then Omar. If you finish early, keep testing against the contract and wait for earlier merges; then `git pull` and rebase your branch on `main`.

## Your area
**Role:** the phone web app and encryption.

**Your files (only these):**
- everything in `client/` except `client/src/net/transport.js` (Ahmed writes that one)
- `bench/encryption_compare.py`

**Decisions you own:** B11 registration rules (client side), B14 history on a new device (send everything after 0), C1 React + Vite, C2 optional shared passphrase per chat, C3 TweetNaCl secretbox, C4 repeated SHA-512 with chat id as salt, C5 outbox in browser storage, C7 show "encrypted" until the passphrase is typed.

**Build, in this order:**
1. **First, within the hour:** make a Vite + React app in `client/` (`npm create vite@latest`), keep the old plain client for reference in `client/legacy/`. Push this scaffold and open a pull request immediately so Ahmed can add `client/src/net/transport.js` without conflicts. The build output (`client/dist`) is served by the server; run `npm run build` before the demo. Note: `origin/v1` already has a React client you can use as a starting point (`git checkout origin/v1 -- client`), then change it to follow `docs/contract.md`.
2. Screens: register and login (calls `POST /api/register` and `/api/login`, keeps the token), chat list, chat view, new chat, new group, add members, a settings page with a **protocol switch** (`ws` default, or `sse`) saved in `localStorage.protocol`, a status bar showing connected or offline.
3. Frames exactly as in `docs/contract.md`: `hello{token,lastSeq}`, `msg{cid,chat,body,enc,ts}`, `group.create`, `group.add`, and handle `welcome`, `msg`, `synced`, `ack`, `group`, `history`, `err`. Note the old client used `id` and `to`; the contract uses `cid` and `chat`.
4. State: keep every message by `seq`, skip a `msg` whose `seq` you already hold, remember the highest `seq` as `lastSeq`, order by `seq`.
5. Outbox (C5): save unsent messages in `localStorage`, resend every 3 s and on reconnect with the **same `cid`** until the `ack`. Show a clock icon until acked.
6. Encryption: port `client/legacy/crypto.js`. When a chat has a passphrase, encrypt on send (`enc:true`, `base64(nonce).base64(ct)`), decrypt on receive; without the key show "encrypted" (C7). Keys live in memory only.
7. `bench/encryption_compare.py`: send 1,000 messages encrypted and plain, report latency and bytes (D2).

**Done when:** two browsers can register, chat, create a group, go offline in airplane mode and catch up with nothing missing or shown twice, and your pull request is merged last.
