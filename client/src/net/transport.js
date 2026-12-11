// The transport interface. The chat logic (state/chatStore.js) only talks to this, never to
// WebSocket or fetch directly, so switching protocol is one line: createTransport(kind, token).
//
// Every transport:
//   start()              connect, and keep reconnecting by itself whenever the link drops
//   stop()               disconnect for good (logout)
//   send(frame) -> bool  true if handed to the network, false while offline (the outbox retries later)
//   on(event, fn)        'open'         connected; the store now sends hello
//                        'close'        link lost; reconnecting in the background
//                        'frame'        one server frame (object)
//                        'unauthorized' the token was rejected; the user must log in again
//
// Both protocols carry the same JSON frames (docs/protocol.md); only how they travel differs.

import { WsTransport } from './wsTransport.js';
import { HttpTransport } from './httpTransport.js';

export const PROTOCOLS = {
  ws: 'WebSocket',
  http: 'HTTP long-polling',
};

export function createTransport(kind, token) {
  if (kind === 'ws') return new WsTransport(token);
  if (kind === 'http') return new HttpTransport(token);
  throw new Error(`Unknown protocol: ${kind}`);
}
