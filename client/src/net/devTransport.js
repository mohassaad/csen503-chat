// Stand-in for Ahmed's client/src/net/transport.js, used only while that file is not on main
// (see connection.js). Built straight from docs/contract.md so the app can be tested end to end.
// Delete this file once transport.js is merged.
//
//   ws   one WebSocket at /ws; first frame hello{token,lastSeq}; JSON text frames both ways
//   sse  GET /events?token=T&lastSeq=N receives; POST /api/send (Bearer T) sends, its body is the ack/err
//
// Both: ping every 25 s (A6), reconnect with backoff 0.5 s to 5 s, at once on the browser 'online'
// event, and lastSeq is read fresh on every connect.

const PING_MS = 25000;
const DEAD_MS = 60000; // nothing received for this long (the server answers every ping): the link is dead
const backoff = (n) => Math.min(500 * 2 ** n, 5000);

class Emitter {
  #handlers = new Map();
  on(event, fn) {
    if (!this.#handlers.has(event)) this.#handlers.set(event, new Set());
    this.#handlers.get(event).add(fn);
    return () => this.#handlers.get(event).delete(fn);
  }
  emit(event, ...args) {
    for (const fn of this.#handlers.get(event) ?? []) fn(...args);
  }
}

class BaseTransport extends Emitter {
  constructor({ token, getLastSeq }) {
    super();
    this.token = token;
    this.getLastSeq = getLastSeq ?? (() => 0);
    this.running = false;
    this.isOpen = false;
    this.attempt = 0;
    this.onOnline = () => this.reconnectNow();
    this.onOffline = () => this.drop(true);
  }

  connect() {
    if (this.running) return;
    this.running = true;
    window.addEventListener('online', this.onOnline);
    window.addEventListener('offline', this.onOffline);
    this.open();
  }

  close() {
    this.running = false;
    window.removeEventListener('online', this.onOnline);
    window.removeEventListener('offline', this.onOffline);
    clearTimeout(this.retryTimer);
    this.drop(false);
  }

  opened() {
    this.attempt = 0;
    this.isOpen = true;
    this.lastRx = Date.now();
    clearInterval(this.pingTimer);
    this.pingTimer = setInterval(() => {
      if (Date.now() - this.lastRx > DEAD_MS) this.reconnectNow();
      else this.send({ t: 'ping' });
    }, PING_MS);
    this.emit('open');
  }

  received(frame) {
    this.lastRx = Date.now();
    this.emit('message', frame);
  }

  reconnectNow() {
    if (!this.running) return;
    this.attempt = 0;
    this.drop(false);
    this.open();
  }

  /** Forget the link (without waiting for a close handshake that may never come) and maybe retry. */
  drop(retry) {
    clearInterval(this.pingTimer);
    clearTimeout(this.retryTimer);
    const wasOpen = this.isOpen || this.hasLink();
    this.isOpen = false;
    this.closeLink();
    if (wasOpen) this.emit('close');
    if (retry && this.running) this.retryTimer = setTimeout(() => this.open(), backoff(this.attempt++));
  }
}

class WsTransport extends BaseTransport {
  hasLink() {
    return Boolean(this.ws);
  }

  open() {
    clearTimeout(this.retryTimer);
    if (!this.running || this.ws) return;
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
    this.ws = ws;
    ws.onopen = () => {
      ws.send(JSON.stringify({ t: 'hello', token: this.token, lastSeq: this.getLastSeq() }));
      this.opened();
    };
    ws.onmessage = (ev) => {
      let frame;
      try {
        frame = JSON.parse(ev.data);
      } catch {
        return; // malformed: ignore rather than break the app
      }
      this.received(frame);
    };
    ws.onclose = () => this.ws === ws && this.drop(true);
    ws.onerror = () => {}; // always followed by onclose
  }

  closeLink() {
    const ws = this.ws;
    this.ws = null;
    if (!ws) return;
    ws.onopen = ws.onmessage = ws.onclose = null;
    if (ws.readyState <= WebSocket.OPEN) ws.close();
  }

  send(frame) {
    if (!this.isOpen || this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(frame));
    return true;
  }
}

class SseTransport extends BaseTransport {
  hasLink() {
    return Boolean(this.es);
  }

  open() {
    clearTimeout(this.retryTimer);
    if (!this.running || this.es) return;
    const url = `/events?token=${encodeURIComponent(this.token)}&lastSeq=${this.getLastSeq()}`;
    const es = new EventSource(url);
    this.es = es;
    this.gen = (this.gen ?? 0) + 1;
    es.onopen = () => this.opened();
    es.onmessage = (ev) => {
      try {
        this.received(JSON.parse(ev.data));
      } catch {
        /* ignore */
      }
    };
    // EventSource would reconnect by itself, but with the old lastSeq in the URL; reconnect ourselves.
    es.onerror = () => {
      if (this.es !== es) return;
      if (!this.isOpen) this.probeToken(); // a 401 on the stream is invisible to EventSource
      this.drop(true);
    };
  }

  /** Ask /api/send whether the token is still known; a bad_token err goes to the app like any frame. */
  probeToken() {
    fetch('/api/send', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${this.token}` }, body: '{"t":"ping"}' })
      .then((res) => res.json())
      .then((reply) => reply?.t === 'err' && reply.code === 'bad_token' && this.emit('message', reply))
      .catch(() => {});
  }

  closeLink() {
    const es = this.es;
    this.es = null;
    if (!es) return;
    es.onopen = es.onmessage = es.onerror = null;
    es.close();
  }

  send(frame) {
    if (!this.isOpen) return false;
    const gen = this.gen;
    fetch('/api/send', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${this.token}` },
      body: JSON.stringify(frame),
      cache: 'no-store',
    })
      .then((res) => res.json())
      .then((reply) => {
        if (gen !== this.gen) return;
        if (frame.t === 'ping') this.lastRx = Date.now();
        if (reply && reply.t) this.received(reply);
      })
      .catch(() => gen === this.gen && this.drop(true));
    return true;
  }
}

export function createTransport(options) {
  let protocol = 'ws';
  try {
    protocol = localStorage.getItem('protocol') === 'sse' ? 'sse' : 'ws';
  } catch {
    /* default */
  }
  return protocol === 'sse' ? new SseTransport(options) : new WsTransport(options);
}
