// Protocol A: WebSocket. One connection stays open; the server pushes frames as they happen.
//
// Staying connected through airplane mode (rubric: "missed messages appear by themselves"):
//   - ping every 4 s; if nothing at all arrived for 10 s the socket is dead even if the browser
//     has not noticed (airplane mode does not close TCP), so drop it and reconnect;
//   - when the phone's network comes back ('online' event) reconnect at once, because the old
//     socket is almost certainly dead;
//   - otherwise retry with backoff (0.5 s ... 5 s).

import { Emitter, backoff } from './emitter.js';

const PING_EVERY = 4000;
const DEAD_AFTER = 10000;
const CLOSE_UNAUTHORIZED = 4401; // server's close code for a bad token

export class WsTransport extends Emitter {
  constructor(token) {
    super();
    this.token = token;
    this.url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`;
    this.ws = null;
    this.attempt = 0;
    this.running = false;
    this.onOnline = () => this.#reconnectNow();
    this.onVisible = () => document.visibilityState === 'visible' && this.#checkAlive();
  }

  start() {
    this.running = true;
    window.addEventListener('online', this.onOnline);
    document.addEventListener('visibilitychange', this.onVisible);
    this.#open();
  }

  stop() {
    this.running = false;
    window.removeEventListener('online', this.onOnline);
    document.removeEventListener('visibilitychange', this.onVisible);
    clearTimeout(this.retryTimer);
    this.#drop(false);
  }

  send(frame) {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    // The token goes once, inside hello; later frames are tied to the authenticated socket.
    const out = frame.t === 'hello' ? { ...frame, token: this.token } : frame;
    this.ws.send(JSON.stringify(out));
    return true;
  }

  #open() {
    clearTimeout(this.retryTimer);
    if (!this.running || this.ws) return;
    const ws = new WebSocket(this.url);
    this.ws = ws;

    ws.onopen = () => {
      this.attempt = 0;
      this.lastRx = Date.now();
      this.pingTimer = setInterval(() => this.#checkAlive(), PING_EVERY);
      this.emit('open');
    };
    ws.onmessage = (ev) => {
      this.lastRx = Date.now();
      let frame;
      try {
        frame = JSON.parse(ev.data);
      } catch {
        return; // a malformed frame is ignored instead of breaking the app
      }
      if (frame.t === 'error' && frame.code === 'auth') this.emit('unauthorized');
      else this.emit('frame', frame);
    };
    ws.onclose = (ev) => {
      if (this.ws !== ws) return; // an old socket we already replaced
      if (ev.code === CLOSE_UNAUTHORIZED) {
        this.running = false;
        this.emit('unauthorized');
      }
      this.#drop(true);
    };
    ws.onerror = () => {}; // always followed by onclose
  }

  /** Ping, or give up on a socket that has been silent too long. */
  #checkAlive() {
    if (this.ws?.readyState !== WebSocket.OPEN) return;
    if (Date.now() - this.lastRx > DEAD_AFTER) this.#reconnectNow();
    else this.send({ t: 'ping' });
  }

  #reconnectNow() {
    if (!this.running) return;
    this.attempt = 0;
    this.#drop(false);
    this.#open();
  }

  /** Forget the current socket without waiting for a closing handshake that may never come. */
  #drop(scheduleRetry) {
    clearInterval(this.pingTimer);
    const ws = this.ws;
    if (!ws) return;
    this.ws = null;
    ws.onopen = ws.onmessage = ws.onclose = null;
    if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) ws.close();
    this.emit('close');
    if (scheduleRetry && this.running) this.retryTimer = setTimeout(() => this.#open(), backoff(this.attempt++));
  }
}
