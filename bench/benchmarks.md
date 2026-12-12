# Benchmarks and decision log

One section per decision. Every number comes from a test in `bench/`, not from an estimate. Where a metric was not measured it says so.

Parent metrics used everywhere: **Errors** (gate), **Latency**, **Capacity**, **Energy**, **Data**.
Scores run from 1 (worst) to 5 (best). Capacity and Data scores = 5 × best ÷ value, rounded. Errors: 0 lost = 5, 1.9% lost = 2, 18% lost = 1.

---

## B2. How messages are numbered

**Decision taken: one global counter, with all 10 rules below (the "global, rules kept" option).**

The global counter is listed twice on purpose, because the same numbering behaves very differently depending on one rule:
- **Global, rules kept:** 0 messages lost.
- **Global, rule 5 broken** (a live push overtakes the replay): 224 messages lost of 22,957 (about 1%), with no warning. This is the version we must not build.

### Test setup
- Script: `bench/bench_b2.py` (Python standard library only, real SQLite). Run time about 8 seconds.
- World: 20 users, 30 chats (18 direct, 12 groups of 3 to 6), 10,000 messages of about 100 bytes.
- Storage: SQLite in WAL mode, commit every 100 messages (the batching the design uses).
- Faults: before each message a random user may drop (10%) or reconnect (30%). A dropping connection loses its last 0 to 3 in-flight pushes. At the end every user reconnects and syncs once, and lost messages are counted.
- 765 reconnects per run, 22,957 recipient deliveries expected per run, 3 runs with different seeds (throughput: median of 5 runs).
- Machine: cloud sandbox, 4 cores, Python 3.13, SQLite 3.53. No network, no real server loop, no phones.

### Results

| Parent | Sub-metric | Global | Per-chat | Timestamps (clock off ~50 ms) | Timestamps (~500 ms) | Global, rule 5 broken |
|---|---|---|---|---|---|---|
| **Errors** | Messages lost (of 22,957) | **0** | **0** | 439 (1.9%) | 4,155 (18%) | 224 |
| | Duplicate deliveries (before phone dedupe) | 0 | 0 | 0 | 0 | 0 |
| **Latency** | Replay time per reconnect, mean | 0.039 ms | 0.034 ms | 0.039 ms | 0.025 ms | 0.029 ms |
| | Replay time per reconnect, p99 | 0.138 ms | 0.122 ms | 0.134 ms | 0.096 ms | 0.104 ms |
| | Rows returned per replay | 13.4 | 14.9 | 12.5 | 5.5 | 12.8 |
| **Capacity** | Numbering + insert per message | 4.2 µs | 4.8 µs | 5.8 µs | 5.4 µs | 4.3 µs |
| | Throughput of that step | 237,000 msg/s | 209,000 msg/s | 173,000 msg/s | 184,000 msg/s | 233,000 msg/s |
| **Energy** | not measured | - | - | - | - | - |
| **Data** | `hello` size on reconnect (bytes, mean) | **45** | **98** | 46 | 46 | 45 |
| | Digits in the message number | 3.9 | 2.7 | 4.8 | 4.8 | 3.9 |

### Scores (weights: Errors 5, Latency 3, Capacity 3, Data 2; Energy left out because it was not measured)

| | Errors | Latency | Capacity | Energy | Data | Weighted |
|---|---|---|---|---|---|---|
| **Global, rules kept** | 5 | 5 | 5 | - | 5 | **5.0** |
| Global, rule 5 broken | 2 | 5 | 5 | - | 5 | fails (loses messages) |
| Per-chat counter | 5 | 5 | 4 | - | 2 | 4.3 |
| Timestamps (~50 ms) | 2 | 5 | 4 | - | 5 | fails (loses messages) |
| Timestamps (~500 ms) | 1 | 5 | 4 | - | 5 | fails (loses messages) |

### What the results mean
- **Timestamps are out.** They lose messages, and the loss grows with clock error.
- **Global and per-chat both lost 0.** Speed is a tie: the 4.2 versus 4.8 µs gap is noise and neither limits throughput.
- **The one real difference is Data:** the per-chat `hello` is 2.2 times bigger and grows with the number of chats a user has.
- **The global counter needs its rules.** With rule 5 broken on purpose, it lost 224 messages and nothing flagged it. A gap in global numbers looks normal, so a loss can't be seen from the numbers.

### Rules of the decision (all must be implemented)
1. **The server assigns the number.** Clients never choose or change `seq`.
2. **One ordered path.** `seq` is assigned in one place (ChatService, on the event loop) and committed by the single DB writer thread in that same order. No second writer.
3. **Save before ack or push.** The ack to the sender and every push to recipients happen only after the commit. The sender's Outbox keeps the message and resends with the same id until the ack arrives.
4. **The phone's cursor is the highest `seq` it has received.** It starts at 0 and is sent in `hello{user, lastSeq}` on every (re)connect.
5. **Replay, then live, as one step.** On `hello` the server sends every message with `seq` above `lastSeq` for that user's chats, in order. New messages for that phone are held in a small queue during the replay and released afterwards in order. A live push must never reach the phone before the replay finishes.
6. **In order inside a connection.** Pushes on one connection go out in `seq` order (TCP keeps the order). A message lost in flight on a dying connection is never skipped, because the phone's cursor didn't move past it.
7. **Duplicates are harmless.** The server drops a repeated (sender, message id) and re-sends the old ack. The phone skips ids and numbers it already stored.
8. **Gaps are normal.** The phone must not treat a gap in `seq` as an error. It can't tell a lost message from another chat's message.
9. **Single server process.** One process owns the counter. Running several would need a different design.
10. **Required test.** The integration test (two or more fake phones, kill a connection mid-chat, random drops over thousands of messages) must show 0 lost and 0 shown twice. This is the check that rules 1 to 7 are coded correctly.

### Open items linked to this decision
- Optional later: a per-chat position sent with each message, used only to log "gap in chat X" (detection, not delivery).
- C5: keep the Outbox in the phone's local storage, so an unacked message survives a closed tab. Without it, the "sender still holds it" guarantee is weaker.
- Energy for B2 is expected to be the same for every option (no extra wake-ups), but this was not tested.

### Limits of this test
- It measures numbering, SQLite and sync logic only. The throughput numbers are the ceiling of this step, not of the server.
- Phone clock errors (50 and 500 ms) are an assumption.
- Run again on your own laptop with `python3 bench/bench_b2.py`, and replace these numbers before the design document uses them.

---

### Scaling results (`bench/bench_scale.py`, graphs in `b2_scaling.png`)
Same simulation at larger sizes. One seed per point, so single points are noisy. Lost-message percentages for "rule 5 broken" and timestamps are meaningful only as "clearly above zero".

| Test | Global, rules kept | Global, rule 5 broken | Per-chat | Timestamps (~50 ms) |
|---|---|---|---|---|
| Chats per user 1.5 → 454 (10 → 3,000 chats): `hello` size | 45 B flat | 45 B flat | 58 B → **3,758 B** | 45 B flat |
| Same: catch-up time per reconnect | 0.029 → 0.26 ms | 0.025 → 0.26 ms | 0.018 → **1.0 ms** | 0.026 → 0.29 ms |
| Same: messages lost | 0% | 0.5% to 1.4% | 0% | 1.4% to 2.1% |
| Messages stored 1,000 → 200,000: save speed | 611k → 134k msg/s | - | 421k → 136k msg/s | - |
| Same: catch-up time | 0.020 → 0.035 ms | - | 0.027 → 0.039 ms | - |
| Group size 3 → 50 members: catch-up time | 0.022 → 0.172 ms | 0.021 → 0.139 ms | 0.023 → 0.213 ms | 0.023 → 0.161 ms |
| Same: messages lost | 0% | 0.2% → **6.8%** | 0% | 0.5% → 1.3% |

What this shows:
- **Per-chat gets worse as chats grow**: its reconnect message grows with the number of chats (3.7 KB at ~450 chats per user) and catch-up is about 4 times slower than global. Global's reconnect message stays at 45 bytes at any size.
- **Global's catch-up time also grows with chats** (0.03 to 0.26 ms), because the query lists every chat of the user. It is still far below one millisecond. A faster query (an index on membership) is possible if needed.
- **Save speed falls for both options as the history grows** (about 600k to 134k msg/s from 1,000 to 200,000 messages) and they end up equal. The cause is the database growing, not the numbering.
- **Breaking rule 5 gets worse with bigger groups** (6.8% lost at 50 members), because more reconnecting phones are hit by live pushes. Keeping the rule keeps it at 0 at every size tested.
- **Timestamps stay at 1% to 2% lost at every size.**
- Limits: 20 to 60 simulated users, no network, one machine, and "chats each user is in" counts all of a user's chats whether or not they are active.

## A3 and A4. How phones and server exchange messages

**Decision taken (2026-12-12):** WebSocket is the main protocol. If the TA says one message protocol is enough, use WebSocket alone. If the TA says a second one is needed, add SSE (receive) with POST (send). Measured results are below. A custom TCP protocol was not tested: a browser page cannot open raw TCP, so it fails the requirement outright.

### Test setup
- Scripts: `proto_server.py` (hand-written server: HTTP parser, WebSocket handshake and frames, SSE, long-poll, short poll; asyncio used only as the socket layer) and `proto_bench.py` (hand-written clients). Run each with `python3 proto_bench.py ws|longpoll|sse|shortpoll`. About 100 seconds per protocol.
- Server in its own process, clients in another, **loopback only**. No Wi-Fi, no phones. Messages carry a 100-byte body.
- **Load:** 5, 50 and 250 sender/receiver pairs, each sender 2 messages/s for 6 s (10, 100, 500 msg/s). **Bytes:** 1 pair, 100 messages at 10/s, all bytes both ways counted (includes polling traffic). **Idle:** 100 connections, nobody typing, 50 s (WebSocket pings every 25 s, SSE heartbeat every 25 s, long-poll timeout 20 s, short poll every 1 s). **Memory:** server RSS change when 1,000 connections open.

### Results

| Parent | Sub-metric | WebSocket | SSE (+POST to send) | Long-poll | Short poll (1 s) |
|---|---|---|---|---|---|
| **Errors** | Delivered / sent, 500 msg/s | 3000/3000 | 3000/3000 | 3000/3000 | 3000/3000 |
| **Latency** | Median, 10 / 100 / 500 msg/s | 0.80 / 0.55 / 0.45 ms | 0.82 / 0.55 / 0.50 ms | 0.95 / 0.60 / 0.60 ms | 451 / 485 / 501 ms |
| | 99th percentile, same loads | 1.4 / 1.0 / 1.0 ms | 2.4 / 1.1 / 1.8 ms | 2.1 / 2.8 / 2.4 ms | 816 / 959 / 982 ms |
| **Capacity** | Server memory per connection | 8.0 KB | 7.3 KB | 9.0 KB | 8.0 KB |
| | Server CPU, 100 idle connections | 0.02% | 0.02% | 0.02% | 0.40% |
| **Energy** (proxy) | Idle requests or pings per minute | ~2.4 | ~2.4 | ~3 | 60 |
| | Idle bytes per connection per minute | 19 | 14 | 429 | 10,469 |
| **Data** | Bytes on the wire per message (both directions) | 350 | 526 | 695 | 539 |

### Scores (weights: Errors 5, Latency 3, Capacity 3, Energy 4, Data 2)
Latency differences under 5 ms count as a tie, because Wi-Fi adds far more than that. Energy is scored from requests per minute (best ÷ value), as a proxy. Data = 5 × best ÷ value.

| | Errors | Latency | Capacity | Energy | Data | Weighted |
|---|---|---|---|---|---|---|
| **WebSocket** | 5 | 5 | 5 | 5 | 5 | **5.0** |
| SSE (+POST) | 5 | 5 | 5 | 5 | 3 | 4.8 |
| Long-poll | 5 | 5 | 5 | 4 | 3 | 4.5 |
| Short poll | 5 | 1 | 1 | 1 | 3 | 2.4 |

### What the results mean
- **All four delivered every message.** Correctness does not separate them.
- **Short polling is out:** about 0.5 s average delay, 20 times the idle CPU, and 10 KB per connection per minute.
- **WebSocket, SSE and long-poll tie on speed** (about 0.5 ms median here). The real differences are bytes and idle cost.
- **WebSocket is the cheapest per message** (350 bytes against 526 and 695). SSE and long-poll pay for HTTP headers on every send.
- **SSE and WebSocket are nearly free when idle** (14 to 19 bytes per minute). Long-poll costs 429 bytes per minute, about 30 times more, because it re-asks every 20 s.
- **Memory is about 7 to 9 KB per connection for all of them**, so 1,000 phones need about 8 MB and a million would need about 8 GB (this part is a rough extrapolation).

### Limits
- Loopback on one machine: no real network delay, and the client process shares the CPU. The 0.5 ms figures are not Wi-Fi latency. Occasional maximum values of 10 to 27 ms are measurement noise from the single client process.
- Energy and battery were **not measured**. Requests per minute is a stand-in for radio wake-ups.
- SSE here is receive-only. Sending uses a normal POST, so it counts as an HTTP-based pair, not a separate message protocol.

### The two combinations (graph: `a3a4_combinations.png`)
A combination means every phone can use WebSocket or the second protocol. "Typical" = 80% of messages on WebSocket and 20% on the second protocol (my assumption). "Worst case" = a phone that is on the second protocol all the time. Scores are not rounded here.

| | Errors | Latency | Capacity | Energy | Data | Weighted |
|---|---|---|---|---|---|---|
| WebSocket alone | 5.0 | 5.0 | 5.0 | 5.0 | 5.0 | 5.00 |
| SSE alone | 5.0 | 5.0 | 5.0 | 5.0 | 3.3 | 4.80 |
| Long-poll alone | 5.0 | 5.0 | 5.0 | 4.0 | 2.5 | 4.47 |
| **WebSocket + SSE, typical** | 5.0 | 5.0 | 5.0 | 5.0 | 4.5 | **4.95** |
| WebSocket + SSE, worst case | 5.0 | 5.0 | 5.0 | 5.0 | 3.3 | 4.80 |
| **WebSocket + long-poll, typical** | 5.0 | 5.0 | 5.0 | 4.8 | 4.2 | **4.85** |
| WebSocket + long-poll, worst case | 5.0 | 5.0 | 5.0 | 4.0 | 2.5 | 4.47 |

The combination can't beat WebSocket alone, because the second protocol only adds cost. It is needed because the assignment asks for two. Between the two pairs the difference is small (4.95 against 4.85 typical).

### Recommendation (now the decision above)
- **Main protocol: WebSocket.**
- **Second protocol: SSE with POST for sending** (best numbers after WebSocket), or **long-poll** (what the current client already has, and the simplest fallback). Both are HTTP.
- Open question for the TA: does "HTTP for the page plus WebSocket for messages" count as two protocols, and does an HTTP second protocol need to be a distinct message path?

---

## A5. Wire format

**Decision taken (2026-12-12): JSON.** Reason given by Ahmed: it is native and about 8 times faster to parse in the browser than MessagePack, even though MessagePack is smaller. The encoding stays in one place so MessagePack could be added for WebSocket later.

### Test setup
- Scripts in `a5/`: `fmt.py` (JSON, a hand-written MessagePack subset, and a naive custom line format `M|id|seq|from|to|ts|enc|body`), `fuzz.py` (round trips and Python speed), `fmt.js` and `bench.js` (the same formats in JavaScript, run with Node).
- Frame: a chat message with a 36-character id, sequence number, sender, receiver, timestamp and an encrypted body of about 110 characters (24-byte nonce + 56-byte ciphertext, base64). MessagePack was written by hand because the server may only use the Python standard library, and the browser has no built-in MessagePack.
- **Round trip:** 10,000 random frames (half encrypted bodies, half typed text with `|`, newlines, quotes, backslashes, Arabic, emoji and NUL), encode then decode, compare with the original. Speed: 100,000 repetitions in Python, 200,000 in Node.

### Results

| Parent | Sub-metric | JSON | MessagePack (strings) | MessagePack (raw bytes) | Custom line |
|---|---|---|---|---|---|
| **Errors** | Round-trip failures per 10,000 | **0** | **0** | 0 (of 1,000) | **532** (5.3%) |
| **Latency** | Encode + decode, server (Python) | 5.3 µs | 10.6 µs | 11.3 µs | 1.0 µs |
| | Encode + decode, phone (JavaScript) | 3.3 µs | 27.3 µs | not measured | 3.1 µs |
| | 50-message replay decode (Python) | 60 µs | 336 µs | - | - |
| **Capacity** | Messages per second per core (encode + decode) | ~190,000 | ~95,000 | ~89,000 | ~1,000,000 |
| **Energy** | not measured (phone CPU used as a stand-in) | - | - | - | - |
| **Data** | Bytes per chat message | 265 | 223 | **174** | 183 |
| | Bytes per acknowledgement | 68 | 57 | 37 | 46 |
| | 50-message replay | 13,316 | 11,158 | - | - |

### Scores (weights: Errors 5, Latency 3, Capacity 3, Energy 4, Data 2)
CPU costs under 20 µs per frame count as a tie, because even the slowest option handles about 95,000 messages a second per core. Data = 5 × best ÷ value.

| | Errors | Latency | Capacity | Energy | Data | Weighted |
|---|---|---|---|---|---|---|
| JSON | 5 | 5 | 5 | 5 | 3.3 | **4.80** |
| MessagePack (strings) | 5 | 5 | 5 | 5 | 3.9 | 4.87 |
| MessagePack (raw bytes) | 5 | 5 | 5 | 5 | 5.0 | 5.00 |
| Custom line | 1 | 5 | 5 | 5 | 4.8 | fails (5.3% of frames break) |

### What the results mean
- **The custom line format is out.** 5.3% of frames break (more than 10% of typed text), because a `|` or newline in a message corrupts it. Fixing it means adding escaping, which is what JSON already does.
- **JSON and MessagePack are close.** MessagePack saves 16% (strings) to 34% (raw bytes) of each frame. JSON is about twice as fast on the server and 8 times faster on the phone in JavaScript (the browser's JSON is native code, a hand-written MessagePack is not). All of it is microseconds, so none of it limits throughput.
- **Frames this small fit in one network packet either way** (my reasoning, not measured), so the byte saving mostly matters for big history loads.
- **Constraints that the numbers don't show:**
  - SSE can only carry text, so MessagePack would need base64 on the SSE path, which cancels the saving. MessagePack on WebSocket plus JSON on the HTTP path means keeping two codecs.
  - MessagePack raw bytes needs the encryption module to output bytes instead of base64 text.
  - JSON can be read directly in the browser's network tab, which helps debugging.

### Limits
- Hand-written MessagePack covers only the types the chat uses. Both codecs passed the fuzz test, but a general library would be better tested.
- Node on a desktop is much faster than a phone. Absolute phone times would be several times higher, but the ratios hold.
- Battery was not measured.

---

## B12. Session identity (token)

**Decision taken (2026-12-12): a random token kept in a table in server memory.** Reason given by Ahmed: much faster, and the only drawback (sessions are lost when the server restarts, so users log in again) is not an issue for this project.

### Test
- Script: `tokens.py` (results in `b12.json`, graph `b12_results.png`). 10,000 forgery attempts per option, 200,000 checks for speed, PBKDF2 at 200,000 rounds for the password option.

| Option | Check time | Forged logins accepted (of 10,000) | Extra bytes per request | Can be cancelled at logout |
|---|---|---|---|---|
| Trust the username | 0.03 µs | **10,000** | 0 | no |
| **Random token, table in memory** | **0.04 µs** | 0 | 43 | yes |
| Random token, table in SQLite | 1.3 µs | 0 | 43 | yes |
| Signed token (HMAC), no table | 2.4 µs | 0 | 45 | no, valid until it expires |
| Password on every request | 29,112 µs | 0 | 6 | yes |

Weighted scores: random token 4.95, signed token 4.66, password on every request 2.6, trust the username fails.

### Notes
- Browsers cannot set headers on WebSocket or SSE connections. The token goes in the first WebSocket frame (`hello{token, lastSeq}`), in an `Authorization: Bearer` header on POST, and for SSE in the URL query (or use a streaming `fetch`).
- Scaling: this works for one server process. Several servers would need signed tokens or a shared session store.
- Passwords themselves are still stored in the database (PBKDF2). Only sessions are in memory.

---

## C6. Protocol choice in the UI
**Decided: a protocol setting in the app's settings; default WebSocket (SSE+POST selectable).** No automatic fallback was requested.

## D3. Report format
**Decided: README.md converted to a PDF of at most 3 pages** (single-spaced, font 11-12), with a script that checks the page count.

## Decisions still to test
B1 (login), B3 and B4 (duplicates, ack and retry), B6 (sync), A1 (concurrency), B5 (storage), A6 (ping interval), B14 (history on a new device).

## B6. Sync after reconnect
**Decided: phone sends its last number.** Ahmed's reason: the server never has to resend everything, and a server-side cursor can drop many messages. This was already fixed by B2 rule 4 (the phone's cursor is sent in `hello{token,lastSeq}`); the test below confirms it.
Script `b6.py`, results `b6.json`, graph `b6_results.png`. 10,000 new messages, 20 users, 30 chats, real SQLite, 10% drops losing the last 0 to 3 pushes, ~790 reconnects, history of 1k / 10k / 30k messages.

| Option | Lost (of ~22,800) | Rows per reconnect (1k / 10k / 30k history) | Server ms per reconnect |
|---|---|---|---|
| Phone sends its last number | **0** | 13 / 12 / 13 | 0.015 / 0.022 / 0.029 |
| Server remembers last delivered | **~1,000-1,100** | 11 / 10 / 11 | 0.017 / 0.023 / 0.027 |
| Server replays everything | 0 | 988 / 2,426 / 5,809 | 0.5 / 1.6 / 5.7 |

Why the server cursor loses: the server marks a message delivered when it sends it, but a dropped connection can eat the last few. The phone is the only one that knows what it really holds.
Recommendation: phone sends its last number (`hello{token,lastSeq}`), replay before live.

## A2: hand-written WebSocket vs `websockets` library
**Decided: keep hand-written.** Ahmed's reason: same correctness but faster, and our priority is speed. (Tested after the assignment PDF turned out to allow libraries.) To do: handle frames over 65,535 bytes and fragmented messages.
Scripts `a2/bench.py`, `a2/lib_server.py`; results `a2_hand.json`, `a2_lib.json`, graph `a2_results.png`. Same client, same routes, same load; loopback, one run each.

| Measure | Hand-written | Library |
|---|---|---|
| Median latency at 5,000 msgs/s | 0.91 ms | 1.11 ms |
| Slowest 1% at 5,000 msgs/s | 2.8 ms | 4.3 ms |
| Server CPU per message at 5,000 msgs/s | ~52 µs | ~62 µs |
| Memory per connection (1,000 conns) | 8.0 KB | 13.7 KB |
| Bytes per message / idle bytes per minute | 350 / 19 | 350 / 19 |
| Idle CPU, 100 conns | 0.02% | 0.04% |
| Lost | 0 | 0 |
Caveat: single run, CPU timer in 10 ms ticks. The hand-written parser only handles frames up to 65,535 bytes, does not reassemble fragments, and does not validate; the library does.

---

# End-to-end results on the real server (merged build)

Scripts: `bench/latency.py`, `bench/protocol_compare.py`, `bench/scalability.py` (shared code in `bench/clients.py`). CSVs in `bench/results/`.
All numbers: loopback on one cloud machine, server and simulated phones on the same box, 100-byte messages, SQLite with batched commits, no real phones or Wi-Fi yet. Latency = sender's stamp to the receiver, after the database commit.

## Latency (one sender, one receiver, WebSocket, 50 msgs/s, 289 messages)
average 1.05 ms, p50 1.01, p95 1.36, p99 2.57, max 3.69; ack round trip p50 0.98 ms. 289 of 289 delivered.

## Protocol comparison (20 pairs, 5 msgs/s each, 10 s, median of 3 runs, 1,000 messages per run)
| | WebSocket | SSE + POST |
|---|---|---|
| p50 latency | 1.12 ms | 1.28 ms |
| p99 latency | 4.08 ms | 4.61 ms |
| ack round trip p50 | 1.09 ms | 1.23 ms |
| bytes per message (both directions, headers included) | 478 | 990 |
| server CPU per message | 600 µs | 620 µs |
| delivered / sent | 1000/1000 | 1000/1000 |
WebSocket is about 13% faster and uses about half the bytes; both lose nothing.

## Scalability (WebSocket, each sender 2 msgs/s for 8 s)
| Clients | Sent | Delivered | p50 | p99 | Server CPU | Server memory |
|---|---|---|---|---|---|---|
| 10 | 80 | 80 | 1.43 ms | 2.02 ms | 0.7% | 24.5 MB |
| 50 | 400 | 400 | 1.21 ms | 4.38 ms | 3.1% | 25.3 MB |
| 100 | 800 | 800 | 1.05 ms | 3.44 ms | 5.3% | 26.9 MB |
| 250 | 2000 | 2000 | 1.01 ms | 3.91 ms | 10.0% | 29.7 MB |
| 500 | 4000 | 4000 | 1.13 ms | 4.55 ms | 18.6% | 35.1 MB |
Latency stays flat from 10 to 500 clients; memory grows about 22 KB per extra client; CPU grows linearly (about 450 to 700 µs per message including the DB commit, ack and fan-out).

## Found while measuring
- The server keeps `ts` as whole milliseconds, so latency must be stamped in the message body, not in `ts`.
- The load generator itself runs on the same machine, so the server's headroom is larger than the 500-client row suggests; the real limit still has to be found on the laptop with phones.

## Repeat run on a laptop (Arch Linux, loopback, simulated clients)
Latency (WebSocket, 1 pair, 50 msgs/s): average 1.81 ms, p99 2.33 ms, 948/948 delivered.

| Protocol (20 pairs, median of 3) | p50 | p99 | Bytes/msg | CPU/msg | Delivered |
|---|---|---|---|---|---|
| WebSocket | 1.61 ms | 2.50 ms | 482 | 860 µs | 1000/1000 |
| SSE + POST | 1.74 ms | 2.99 ms | 996 | 1010 µs | 1000/1000 |

| Clients | Delivered | p50 | p99 | Server CPU | Memory |
|---|---|---|---|---|---|
| 10 | 80/80 | 2.19 ms | 3.00 ms | 1.2% | 28.8 MB |
| 50 | 400/400 | 1.52 ms | 2.20 ms | 4.2% | 29.8 MB |
| 100 | 800/800 | 1.49 ms | 2.45 ms | 7.5% | 30.9 MB |
| 250 | 2000/2000 | 1.45 ms | 3.40 ms | 14.4% | 34.0 MB |
| 500 | 4000/4000 | 1.27 ms | 2.66 ms | 23.1% | 39.3 MB |
