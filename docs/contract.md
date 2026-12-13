# Contract: the one document every part depends on

Status: FINAL. It is built from the 33 decisions in `docs/decisions.pdf` and the measured results in `bench/benchmarks.md`.
Change it only through a pull request that all four members approve. If the code and this file disagree, this file wins.

## 1. Big picture
- One Python server process (asyncio, one DB-writer thread, SQLite). HTTP and WebSocket are hand-written (A1, A2, D1).
- Phones are web clients. The server serves the page over HTTP and carries messages over **WebSocket** (default) or **SSE + POST** (A3, A4). The user picks in the app's settings; default WebSocket (C6).
- Every message is one **JSON object** (A5). The same frame objects are used on every transport.
- The server stores and forwards ciphertext. It never has the key and never decrypts (C2 to C4).

## 2. Endpoints (plain HTTP, no TLS: A7, B13)
| Endpoint | Purpose |
|---|---|
| `GET /` and static files | the web client |
| `POST /api/register` body `{user,password}` | create an account (B1, B11). Returns `{ok:true}` or an `err` frame |
| `POST /api/login` body `{user,password}` | returns `{token,user}` (B12) |
| `GET /ws` | WebSocket upgrade (RFC 6455). First client frame must be `hello` |
| `GET /events?token=T&lastSeq=N` | SSE stream (`text/event-stream`). Each event is `data: <frame JSON>\n\n` |
| `POST /api/send` header `Authorization: Bearer T`, body = one client frame | the SSE-mode way to send. Response body = the resulting `ack` (or `err`) frame as JSON |
| `GET /metrics` | JSON metrics (A8) |
| `GET /dashboard` | live HTML metrics page (A8) |

Rules for registration (B11): username 3 to 20 characters of letters, digits or `_`, unique, case-insensitive. Password at least 6 characters, stored as PBKDF2-HMAC-SHA256 with a random salt (B10).
Browsers cannot set headers on a WebSocket or SSE connection, so the token goes in the `hello` frame (WS) or the URL query (SSE) (B12).

## 3. Frames
All frames have `"t"` (type). Unknown types are ignored. Every client-to-server frame that changes state carries `cid`.

### Client to server
| Frame | Fields | Notes |
|---|---|---|
| `hello` | `token`, `lastSeq` | WS only. `lastSeq` is the highest `seq` the phone holds, `0` on a new device (B6, B14) |
| `msg` | `cid`, `chat`, `body`, `enc`, `ts` | `cid` = unique id made on the phone (for example `userId-counter-random`). `enc:true` means `body` is `base64(nonce).base64(ciphertext+tag)` |
| `group.create` | `cid`, `name`, `members` | the creator is added automatically (B8) |
| `group.add` | `cid`, `chat`, `members` | any member may add (B8) |
| `ping` | | sent every 4 s by the client (A6) |

### Server to client
| Frame | Fields | Notes |
|---|---|---|
| `welcome` | `user`, `chats` (list of `{chat,name,members}`) | after a valid `hello` |
| `msg` | `seq`, `cid`, `chat`, `from`, `body`, `enc`, `ts` | `seq` is the global number (B2) |
| `synced` | `seq` | sent once after the replay; live messages follow (rule 5 below) |
| `ack` | `cid`, `seq` | the message is saved. Sent also for a duplicate `cid`, with the original `seq` (B3, B4) |
| `group` | `chat`, `name`, `members` | created, or membership changed |
| `history` | `chat`, `msgs` (list of `msg` frames) | sent to a new group member: the whole chat history (B9). Do not move the cursor from this frame |
| `err` | `code`, `msg` | codes: `bad_token`, `bad_frame`, `not_member`, `rate`, `server` |
| `pong` | | answer to `ping` |

### Chat ids
- Direct chat: `dm:` + the two usernames sorted and joined with `|`, for example `dm:ahmed|sara` (B7). Created on first message.
- Group: `g:` + a number given by the server.

## 4. The 10 numbering and delivery rules (B2, B3, B4, B6)
1. The **server** gives each saved message a number `seq` from one global counter. Phones never invent numbers.
2. Numbering, saving and delivery run on **one ordered path** (the single DB-writer thread decides the order).
3. **Save first.** A message is written to SQLite before its `ack` is sent or any copy is pushed.
4. The phone's cursor is the **highest `seq` it has received**. It is sent as `lastSeq` on connect (`hello`, or the SSE URL) (B6).
5. **Replay then live, as one step.** On connect the server sends every message with `seq > lastSeq` for the user's chats, then `synced`, and only then live pushes. A live message that arrives during the replay waits in the connection's queue until the replay is done. Phones must also ignore a frame whose `seq` they already hold.
6. Frames inside one connection are delivered **in `seq` order**.
7. **Duplicates are harmless.** Server: `UNIQUE(sender, cid)`; a repeated `cid` gets the original `ack` and is not stored again. Phone: skip a `msg` whose `seq` is already stored (B3).
8. **Gaps are normal.** Other people's chats use numbers too, so a phone must not treat a gap as missing data.
9. **Single server process.** Several processes would break the one counter.
10. Required integration test (`tests/test_integration.py`): drop connections randomly during 10,000 messages; at the end **0 lost and 0 shown twice**.

Delivery (B4): the phone keeps an **outbox** (in browser storage, C5). It resends every unacked message every 3 s and on reconnect, with the **same `cid`**, until it receives the `ack`. This is at-least-once; rule 7 removes the duplicates.

## 5. Connection health (A6)
Client sends `ping` every 4 s. The server closes any WebSocket connection with no frame for 10 s and cleans up that connection only; other clients are not affected. The client reconnects with backoff 0.5 s to 5 s and also on the browser `online` event.

## 6. Encryption (C2 to C5, C7)
Optional shared passphrase per chat. Key = repeated SHA-512 with the chat id as salt (as in `client/crypto.js`), TweetNaCl `secretbox`. The server only stores `body` as given. A phone without the passphrase shows "encrypted" and keeps the text (C7).

## 7. Server interface between the teams
```
on_connect(conn)                     called by the transport when a hello/stream is valid; conn.user and conn.last_seq are set
on_message(conn, frame)              called for each client frame
on_disconnect(conn)                  called when the socket closes or times out
conn.send(frame)                     queue a frame; never blocks the caller
conn.user, conn.last_seq, conn.protocol   "ws", "sse" (or "post" for one POST /api/send)
```
Transport (`server/transport/`) parses bytes and calls these. The chat logic (`server/app/`) implements them and calls `conn.send`.

## 8. Metrics (A8)
`GET /metrics` returns JSON: `uptime_s`, `connections_total`, `connections_active`, `active_by_protocol {ws,sse}`, `msgs_in`, `msgs_out`, `msgs_per_s`, `bytes_in`, `bytes_out`, `sockets_closed_clean`, `sockets_closed_error`, `acks_sent`, `duplicates_dropped`.

## 9. Fixed numbers
Ping 4 s, timeout 10 s, outbox retry 3 s, SQLite WAL with batched commit (about every 100 messages or 20 ms), WebSocket frames must support payloads over 65,535 bytes and fragmented messages.
