# Wire protocol

This file is the contract between `client/` and `server/`. Both application-layer protocols carry
the **same JSON frames**. They differ in how the frames travel (see the last section).

## 1. Accounts (plain HTTP, used by both protocols)

| Request | Body | Success | Errors |
|---|---|---|---|
| `POST /api/register` | `{"username","password"}` | `201 {"token","username"}` | `400` bad name/password, `409` name taken |
| `POST /api/login` | `{"username","password"}` | `200 {"token","username"}` | `401` wrong name or password |
| `GET /api/users` | header `Authorization: Bearer <token>` | `200 {"users":[{"name","online"}]}` | `401` bad token |

- Username: 2 to 24 letters, digits, `_`, `.` or `-`. Password: at least 4 characters.
- Passwords are stored as `scrypt(password, random 16-byte salt)`, never in plain text.
- The token is a random 256-bit string. It is stored in SQLite, so it survives a server restart.

## 2. Frames

Every frame is one JSON object with a type field `t`. Text is UTF-8. Line breaks, tabs, quotes and
backslashes inside a message travel as normal JSON string escapes, so a body arrives exactly as typed.

### Client → server

| `t` | Fields | Meaning |
|---|---|---|
| `hello` | `lastSeq` (int), `token` (WebSocket only) | "I am back; send me everything after `lastSeq`." |
| `msg` | `id` (client UUID), `to` `{kind:"user"\|"group", id}`, `body` (string), `enc` (bool), `ts` (ms) | Send a message. |
| `group.create` | `id` (client UUID = group id), `name`, `members` [names] | Create a group. The creator is always a member. |
| `group.add` | `id` (request UUID), `group` (group id), `members` [names] | Add members. Only the group's creator may do this. |
| `ping` | none | Heartbeat (WebSocket only). |

### Server → client

| `t` | Fields | Meaning |
|---|---|---|
| `welcome` | `me`, `latestSeq`, `users` [{name, online}], `groups` [group] | Reply to `hello`; followed by the replayed `msg` frames. |
| `msg` | `id`, `seq`, `from`, `to`, `body`, `enc`, `ts` | A stored message. `seq` is the server's global number. |
| `ack` | `id`, `seq` (for `msg`) | "I stored your frame `id`." Sent again if the same `id` arrives twice. |
| `group` | `id`, `name`, `creator`, `members` | A group you are in was created or changed. |
| `presence` | `user`, `online` | Someone came online or went offline. |
| `pong` | none | Reply to `ping`. |
| `error` | `code`, `message`, `id` (if known) | The frame was rejected (bad format, unknown user, not a member...). |

## 3. Rules

1. **Ordering:** the server numbers every stored message with one global counter `seq` (1, 2, 3...).
   Clients show messages in `seq` order. A client sees gaps for messages that were not meant for it.
2. **No loss (at-least-once):** the client keeps every `msg` in an outbox (saved in `localStorage`)
   until it gets an `ack`. It resends after every reconnect and every 3 s.
3. **No duplication:** the server stores a message once per `(from, id)` (SQLite `UNIQUE`). A resend
   only gets the same `ack` again. The client also ignores any message `id` it already shows.
4. **Sync after offline:** on every (re)connect the client sends `hello{lastSeq}`. The server replies
   `welcome` and then every message the user may see with `seq > lastSeq`, plus the full history of
   any group the user was added to since then (new members see old group messages).
5. **Who may see what:** a direct message goes to the sender and the recipient (all their devices).
   A group message goes to all current members.
6. **Encryption:** when `enc` is true, `body` is `base64(nonce) "." base64(ciphertext)`
   (XSalsa20-Poly1305). The server stores and forwards it without being able to read it.

## 4. Protocol A: WebSocket

- `GET /ws` upgrades to a WebSocket. One text frame = one JSON frame (the WebSocket layer marks
  where each message starts and ends, so messages are never merged or split).
- The first frame must be `hello` with the `token`, or the server closes the socket.
- The server pushes frames the moment they exist.
- **Heartbeat:** the client sends `ping` every 4 s. Either side treats 10 s of silence as a dead
  connection and closes it. The client reconnects (backoff 0.5 s to 5 s, at once when the phone's
  network comes back).

## 5. Protocol B: HTTP with long-polling

All requests carry `Authorization: Bearer <token>`.

| Request | Body / query | Reply |
|---|---|---|
| `POST /api/session` | none | `{"sid"}`: opens a delivery queue for this device |
| `POST /api/send?sid=S` | one client frame | `{"frames":[...]}`: the direct replies (`ack`, `welcome` + replay, `error`) |
| `GET /api/poll?sid=S&ack=N` | none | `{"frames":[...], "last":M}`: waits up to 6 s for new frames |

- One HTTP request = one frame (`Content-Length` marks where it ends).
- Frames for a device wait in its queue, each with a number. A poll returns the frames numbered
  above `ack` and the client passes back the highest number it got (`last`) in its next poll. The
  server then drops those frames. If a poll reply is lost, the same frames come back next time.
- A session with no poll for 10 s is closed and counted as offline. An unknown `sid` returns `404`;
  the client then opens a new session and sends `hello` again.

## 6. How the two protocols differ

| | A: WebSocket | B: HTTP long-polling |
|---|---|---|
| Connection | One TCP connection, kept open | A new request for each send and each poll (keep-alive may reuse TCP) |
| Delivery to phone | Server pushes at once | Phone asks; server holds the request until a frame exists |
| Who starts | Either side | Always the phone |
| Framing | WebSocket frame boundary | HTTP request/response with `Content-Length` |
| Identity | Token once, in `hello` | Token on every request |
| Liveness | `ping`/`pong` every 4 s | The poll itself; no poll for 10 s = offline |
| Overhead per message | 2 to 14 bytes of WebSocket header | Several hundred bytes of HTTP headers |
