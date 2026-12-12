# CSEN 503 Real-Time Chat: Design and Evaluation

**Team:** Mostafa (server core, metrics), Ahmed (protocols, transport), Assaad (chat logic, database), Omar (phone app, encryption). Repository: github.com/mohassaad/csen503-chat

## 1. System overview
A laptop runs one Python server (asyncio, standard library only); phones open a React web app over the same Wi-Fi. The server serves the page, carries messages, stores history in SQLite, and exposes live metrics at `/dashboard`. Every message is one JSON frame, and the same frames are used on every protocol (`docs/contract.md`). The server stores and forwards only ciphertext when a chat has a passphrase.

*Transport layer:* one listening TCP socket, one asyncio task and one queued, non-blocking `Conn` per phone. A dead phone is found by a ping every 4 s and a 10 s silence timeout, so a phone cut off by airplane mode leaves the connection count in about 10 s; closing one socket never affects the others. *Application layer:* hand-written HTTP/1.1 and WebSocket (RFC 6455, including fragments and payloads over 64 KB) on raw sockets.

## 2. Application-layer protocols

| | Protocol 1: WebSocket | Protocol 2: HTTP (SSE + POST) |
|---|---|---|
| Receive | server pushes frames on `/ws` | `GET /events` stays open, server writes `data: {json}` events |
| Send | frames on the same socket | `POST /api/send` with a bearer token; the reply is the ack |
| Auth | first frame `hello{token,lastSeq}` | token and `lastSeq` in the URL, header on POST |

The user chooses the protocol in the app's Settings (default WebSocket). Registration and login are plain `POST /api/register` and `/api/login`. Both protocols share the frames `hello, msg, ack, synced, group, history, err, ping/pong`.

## 3. Reliability: no loss, no duplicates, instant sync
- **Numbering:** the server gives every saved message a number from one global counter, assigned on a single ordered path (one database-writer thread, batched commits). We tested 10,000 messages: a global counter and per-chat counters lost 0; timestamps lost 439 (clocks 50 ms apart) to 4,155 (500 ms apart).
- **Save before acknowledging:** the `ack` and any push are sent only after the commit, so an acknowledged message survives a crash of the connection.
- **At-least-once with dedupe:** a phone keeps unsent messages in browser storage and resends them with the same client id until acked; the server stores `(sender, id)` once and repeats the original ack. The phone skips any number it already holds.
- **Offline sync:** on reconnect the phone sends the highest number it holds (`lastSeq`). The server replays exactly the missed messages, then sends `synced`, then live messages. In a test the "server remembers what it sent" alternative lost about 1,000 of 22,800 messages, because a dropped connection swallows the last few pushes; "replay everything" lost none but resent 988 to 5,809 rows per reconnect and grows with history.
- **End-to-end check on the merged server:** 1,000 messages between two phones with random disconnects, over real sockets: 0 lost, 0 shown twice.

## 4. Additional features
1. **Group chat:** a creator picks members, any member can add more; new members receive the whole history (`history` frame).
2. **Symmetric end-to-end encryption:** optional shared passphrase per chat. Key = repeated SHA-512 over the chat id and passphrase; TweetNaCl `secretbox` (XSalsa20-Poly1305) with a random nonce per message. Keys live in memory only. A phone without the passphrase shows "encrypted".
3. **Registration and persistent history (SQLite):** PBKDF2-HMAC-SHA256 with a random salt, random session tokens held in server memory, full history retrievable from any device.

## 5. Design decisions and their evidence
We tested options before choosing (loopback, one machine). *Protocols:* WebSocket scored best (5.0 of 5 on our weighted scale); SSE+POST is the HTTP alternative and long-polling was worse (idle 429 bytes per connection per minute against 14 for SSE). *Format:* JSON, because a browser parses it about 8 times faster than MessagePack (3.3 vs 27.3 µs per message) even though MessagePack is smaller; a custom line format failed 5.3% of round trips. *Sessions:* a random token in a memory table checks in 0.04 µs with 0 forged logins in 10,000 tries; a password on every request costs 29,112 µs. *Hand-written vs the `websockets` library:* same correctness, about 15% less CPU and 40% less memory per connection (8.0 vs 13.7 KB). Limitation: plain HTTP means the password crosses the Wi-Fi unencrypted; message bodies stay encrypted.

## 6. Performance evaluation
All numbers: server and simulated phones on one machine over loopback, 100-byte messages, SQLite with batched commits, latency measured from the sender's stamp to the receiver after the commit.

**Latency.** One sender, one receiver, WebSocket, 289 messages at 50/s: average 1.05 ms, p50 1.01, p99 2.57, max 3.69 ms; ack round trip p50 0.98 ms; all delivered.

**Protocol comparison** (20 pairs at 5 msgs/s, median of 3 runs, 1,000 messages each):

| | WebSocket | SSE + POST |
|---|---|---|
| p50 / p99 latency | 1.12 / 4.08 ms | 1.28 / 4.61 ms |
| Ack round trip (p50) | 1.09 ms | 1.23 ms |
| Bytes per message (both directions, with headers) | 478 | 990 |
| Server CPU per message | 600 µs | 620 µs |
| Delivered | 1000/1000 | 1000/1000 |

WebSocket is about 13% faster and sends half the bytes because every POST repeats HTTP headers; neither loses a message.

**Scalability** (WebSocket, half senders, 2 msgs/s each, 8 s):

| Clients | Delivered | p50 | p99 | Server CPU | Memory |
|---|---|---|---|---|---|
| 10 | 80/80 | 1.43 ms | 2.02 ms | 0.7% | 24.5 MB |
| 100 | 800/800 | 1.05 ms | 3.44 ms | 5.3% | 26.9 MB |
| 250 | 2000/2000 | 1.01 ms | 3.91 ms | 10.0% | 29.7 MB |
| 500 | 4000/4000 | 1.13 ms | 4.55 ms | 18.6% | 35.1 MB |

Latency stays flat from 10 to 500 clients and memory grows about 22 KB per client.

**Encrypted vs unencrypted** (extra-feature comparison, 1,000 messages of 100 bytes, same pair of phones, WebSocket):

| | Plain | Encrypted |
|---|---|---|
| End-to-end mean / p50 / p99 | 0.673 / 0.595 / 2.71 ms | 0.706 / 0.657 / 1.56 ms |
| Ack round trip (mean) | 0.620 ms | 0.636 ms |
| Body / whole frame size | 100 B / 221 B | 189 B / 313 B |

Encryption costs 3.5 µs to encrypt and 3.1 µs to decrypt a message, adds 0.033 ms end to end and 92 bytes per frame (+42%, the nonce, the authentication tag and base64). Deriving a chat key takes 2.3 ms, once per chat.

**Limits of these results.** They were measured on one machine over loopback, so they show server cost, not Wi-Fi behaviour. Tests with real phones, distance from the access point and battery use are not done yet; the energy goal is covered only by CPU per message and bytes per message.

## 7. How to run
`cd client && npm ci && npm run build`, then `python -m server.main`, and open `http://<laptop-ip>:8000` on each phone. Tests: `python -m pytest -q` (66 tests). Benchmarks: `python bench/latency.py --spawn`, `protocol_compare.py`, `scalability.py`. Full decision log and every test: `bench/benchmarks.md`.
