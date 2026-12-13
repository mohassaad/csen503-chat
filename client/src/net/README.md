# client/src/net

`transport.js` in this folder is **Ahmed's** file (decisions A3, A4, C6). Everything else in `client/` is Omar's.

## What the app expects from `transport.js`

```js
// client/src/net/transport.js
export function createTransport({ token, getLastSeq }) {
  // returns an object with:
  //   connect()            start; keep reconnecting by itself (backoff 0.5 s to 5 s, at once on 'online')
  //   send(frame) -> bool  true if handed to the network, false while offline (the app's outbox retries)
  //   close()              stop for good (logout or protocol switch)
  //   on(event, fn)        'open'    connected and ready for frames
  //                        'close'   link lost; reconnecting in the background
  //                        'message' one server frame, already parsed from JSON
}
```

- Protocol from `localStorage.protocol`: `ws` (default) or `sse` (contract section 2).
- On every connect read `getLastSeq()` fresh. WS: send `hello{token,lastSeq}` as the first frame, then emit
  `'open'`. SSE: open `/events?token=T&lastSeq=N`, emit `'open'`; `send()` POSTs to `/api/send` with
  `Authorization: Bearer T` and emits the reply frame (`ack` or `err`) as a `'message'`.
- Ping every 4 s (A6); 10 s of silence means the link is dead.
- A class as the default export also works; see `connection.js`.

The app (`state/chatStore.js`) never touches WebSocket or fetch for frames; it only uses this interface.

A bad or expired token must reach the app as an `err{code:'bad_token'}` frame on `'message'` (the app then
asks the user to log in again and keeps the outbox). Over SSE a 401 on `/events` is invisible to
`EventSource`, so the stand-in transport checks the token with a `ping` POST to `/api/send` when the stream
fails before it ever opened.
