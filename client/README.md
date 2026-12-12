# Phone web client (Omar)

React + Vite (C1). Follows `docs/contract.md`; if they disagree, the contract wins.

```
cd client
npm ci              # once
npm run build       # writes client/dist, which the Python server serves: do this before the demo
npm run dev         # hot reload on :5173, forwards /api /ws /events /metrics to the server on :8000
```

## Layout
| Path | What |
|---|---|
| `src/state/chatStore.js` | all chat state and the client side of the 10 rules: seq dedupe, `lastSeq`, outbox, decryption |
| `src/crypto/e2ee.js` | passphrase -> key (5,000 x SHA-512, chat id as salt), TweetNaCl secretbox (C2-C4) |
| `src/net/api.js` | `POST /api/register` and `/api/login`, registration rules (B11) |
| `src/net/transport.js` | **Ahmed's**: WebSocket or SSE+POST. Interface in `src/net/README.md` |
| `src/net/devTransport.js` | stand-in used only until `transport.js` is merged; delete then |
| `src/components/` | screens: login, chat list, chat view, new chat, new group, add members, passphrase, settings |
| `legacy/` | the old plain-JS client, kept for reference |

## How the delivery rules look from the phone
- Messages are kept by `seq` and shown in `seq` order; a `msg` whose `seq` is already held is skipped.
- `lastSeq` = highest `seq` received in a `msg` frame. Sent on every connect. `history` frames and acks never move it.
- Outbox (C5): every `msg`, `group.create`, `group.add` is saved in `localStorage` and resent every 3 s and on
  reconnect with the same `cid` until its `ack`. A 🕓 shows until then, ✓ after.
- Cache: received messages (encrypted ones stay ciphertext) and `lastSeq` are saved together, so a reload asks
  only for what is new. A new device starts at `lastSeq: 0` and gets everything (B14).
- Encryption: per-chat passphrase via the 🔑 button. Keys live in memory only. Without one, an encrypted message
  shows "encrypted" (C7).

## Settings
Protocol switch saved in `localStorage.protocol` (`ws` default, or `sse`); switching reconnects at once.
`window.__chat` is the store, for debugging in the browser console.

## Open points for the server side
- Direct chat ids use lower-case usernames: `dm:` + sorted lower-case names joined with `|` (usernames are case-insensitive, B11).
- `group.create` / `group.add`: the phone clears them from the outbox on an `ack` with their `cid`, or on a `group` frame that matches.
- An `err` that answers a frame should carry that frame's `cid`, so the phone can stop retrying it.
