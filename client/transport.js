// transport.js: the ONLY file that talks to the network. The UI (app.js) calls this API and never
// knows which application-layer protocol is underneath. Owned by Team 1 (they define the protocols);
// this first version lets the UI be built and tested before the server exists.
//
// Transport interface (every protocol implements it):
//   connect()            start connecting; keep reconnecting forever if the link drops
//   send(frame) -> bool  true if handed to the network, false if currently offline
//   close()
//   on('open' | 'close' | 'message', fn)   'message' receives one frame object
//
// Frames are plain JSON objects, same for every protocol (see client/README.md or docs/contract.md):
//   client -> server  hello{user,lastSeq}  msg{id,to,body,enc,ts}  group.create{id,name,members}  ping
//   server -> client  welcome{users,groups}  msg{id,seq,from,to,body,enc,ts}  ack{id,seq}  group{..}  presence{users}  pong
//
// Protocols available:
//   ws    JSON text frames over one WebSocket at /ws                     (push, one persistent connection)
//   http  request/response + long-polling:  GET /api/ping, POST /api/send, GET /api/poll   (pull)
//   mock  fake server inside the browser, for building the UI without a backend
// Pick with  ?transport=ws|http|mock  or the selector on the login screen.

class Emitter {
  #handlers = {};
  on(event, fn) {
    (this.#handlers[event] ??= new Set()).add(fn);
  }
  emit(event, ...args) {
    for (const fn of this.#handlers[event] ?? []) fn(...args);
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------------------------------------------------
// Protocol A: WebSocket
// ---------------------------------------------------------------------------------------------
// Reconnect rules (needed for "airplane mode, then back online without touching the app"):
//   - exponential backoff 0.5 s -> 5 s
//   - reconnect at once on the browser's 'online' event and when the tab becomes visible again
//   - heartbeat ping; if nothing is received for 2 intervals the socket is dead (e.g. airplane mode) and is recycled

class WsTransport extends Emitter {
  constructor({ url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`, heartbeatMs = 4000 } = {}) {
    super();
    this.url = url;
    this.heartbeatMs = heartbeatMs;
    this.ws = null;
    this.attempt = 0;
    this.stopped = false;
    this.lastRx = 0;
  }

  connect() {
    this.stopped = false;
    window.addEventListener('online', () => this.#wake());
    document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && this.#wake());
    this.#open();
  }

  send(frame) {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(frame));
    return true;
  }

  close() {
    this.stopped = true;
    clearTimeout(this.retryTimer);
    clearInterval(this.hbTimer);
    this.ws?.close();
  }

  #wake() {
    if (!this.stopped && !this.ws) this.#open();
  }

  #open() {
    clearTimeout(this.retryTimer);
    if (this.ws) return;
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      this.lastRx = Date.now();
      clearInterval(this.hbTimer);
      this.hbTimer = setInterval(() => {
        if (Date.now() - this.lastRx > this.heartbeatMs * 2) ws.close();
        else this.send({ t: 'ping' });
      }, this.heartbeatMs);
      this.emit('open');
    };
    ws.onmessage = (ev) => {
      this.lastRx = Date.now();
      try {
        this.emit('message', JSON.parse(ev.data));
      } catch {
        /* malformed frame: ignore instead of breaking the UI */
      }
    };
    ws.onclose = () => {
      clearInterval(this.hbTimer);
      if (this.ws === ws) this.ws = null;
      this.emit('close');
      if (!this.stopped) {
        this.retryTimer = setTimeout(() => this.#open(), Math.min(500 * 2 ** this.attempt++, 5000));
      }
    };
    ws.onerror = () => ws.close();
  }
}

// ---------------------------------------------------------------------------------------------
// Protocol B: plain HTTP, long-polling
// ---------------------------------------------------------------------------------------------
// Assumed endpoints (agree with Team 1 and write them in docs/contract.md):
//   GET  /api/ping                      200 when the server is reachable
//   POST /api/send   body = one frame, header X-User = sender name (HTTP has no connection to identify the sender)
//                                       -> {"frames":[...]}  immediate replies (welcome, replayed msgs, ack)
//   GET  /api/poll?user=U&after=SEQ     held open up to ~20 s until something new -> {"frames":[...]}

class HttpTransport extends Emitter {
  constructor({ base = '', pollTimeoutMs = 30000 } = {}) {
    super();
    this.base = base;
    this.pollTimeoutMs = pollTimeoutMs;
    this.online = false;
    this.user = null;
    this.after = 0; // highest msg seq received; the next poll asks only for newer ones
    this.stopped = false;
    this.session = 0; // bumped on every (re)connect so an old poll loop knows to stop
  }

  connect() {
    this.stopped = false;
    window.addEventListener('online', () => this.online || this.#probe());
    this.#probe();
  }

  send(frame) {
    if (!this.online) return false;
    if (frame.t === 'ping') {
      this.emit('message', { t: 'pong' });
      return true;
    }
    if (frame.t === 'hello') {
      this.user = frame.user;
      this.after = frame.lastSeq ?? 0;
    }
    this.#post(frame);
    return true;
  }

  close() {
    this.stopped = true;
    this.session++;
  }

  async #post(frame) {
    try {
      const res = await fetch(`${this.base}/api/send`, { method: 'POST', headers: { 'content-type': 'application/json', 'x-user': this.user ?? '' }, body: JSON.stringify(frame) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      this.#deliver((await res.json()).frames);
      if (frame.t === 'hello') this.#pollLoop(this.session);
    } catch {
      this.#lost();
    }
  }

  async #pollLoop(session) {
    while (!this.stopped && this.online && session === this.session) {
      try {
        const ctl = new AbortController();
        const timer = setTimeout(() => ctl.abort(), this.pollTimeoutMs);
        const res = await fetch(`${this.base}/api/poll?user=${encodeURIComponent(this.user)}&after=${this.after}`, { signal: ctl.signal });
        clearTimeout(timer);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        if (session === this.session) this.#deliver((await res.json()).frames);
      } catch {
        if (session === this.session) this.#lost();
        return;
      }
    }
  }

  #deliver(frames = []) {
    for (const f of frames) {
      if (f.t === 'msg' && typeof f.seq === 'number') this.after = Math.max(this.after, f.seq);
      this.emit('message', f);
    }
  }

  #lost() {
    if (!this.online) return;
    this.online = false;
    this.session++;
    this.emit('close');
    this.#probe();
  }

  /** Keep pinging the server with backoff until it answers, then report 'open'. */
  async #probe() {
    for (let attempt = 0; !this.stopped; attempt++) {
      try {
        const res = await fetch(`${this.base}/api/ping`, { cache: 'no-store' });
        if (res.ok) {
          this.online = true;
          this.session++;
          this.emit('open');
          return;
        }
      } catch {
        /* unreachable: retry */
      }
      await sleep(Math.min(500 * 2 ** attempt, 5000));
    }
  }
}

// ---------------------------------------------------------------------------------------------
// Mock: fake server in the browser (?transport=mock)
// ---------------------------------------------------------------------------------------------
// Two bots (Sara, Omar) answer direct messages; the first other member answers in a group.
// window.__mock.setOffline(true|false) simulates dropping and restoring the connection.
// Like the real server must: dedupe by message id, number messages with seq, replay seq > lastSeq on hello.

class MockTransport extends Emitter {
  constructor() {
    super();
    this.online = false;
    this.seq = 0;
    this.me = null;
    this.groups = [];
    this.seen = new Set();
    this.log = []; // everything the "server" stored
    if (typeof window !== 'undefined') window.__mock = this;
  }

  connect() {
    this.setOffline(false);
  }

  close() {
    this.setOffline(true);
  }

  setOffline(off) {
    if (off && this.online) {
      this.online = false;
      this.emit('close');
    } else if (!off && !this.online) {
      setTimeout(() => {
        this.online = true;
        this.emit('open');
      }, 200);
    }
  }

  send(frame) {
    if (!this.online) return false;
    setTimeout(() => this.#handle(frame), 30);
    return true;
  }

  #push(frame) {
    if (this.online) this.emit('message', frame);
  }

  #handle(f) {
    if (f.t === 'hello') {
      this.me = f.user;
      this.#push({ t: 'welcome', users: ['Sara', 'Omar', this.me], groups: this.groups });
      for (const m of this.log) if (m.seq > (f.lastSeq ?? 0)) this.#push(m);
    } else if (f.t === 'group.create') {
      const g = { id: f.id, name: f.name, members: f.members };
      if (!this.groups.some((x) => x.id === g.id)) this.groups.push(g);
      this.#push({ t: 'group', ...g });
    } else if (f.t === 'msg') {
      if (this.seen.has(f.id)) {
        this.#push({ t: 'ack', id: f.id, seq: this.log.find((m) => m.id === f.id)?.seq });
        return;
      }
      this.seen.add(f.id);
      const stored = { ...f, t: 'msg', seq: ++this.seq, from: this.me };
      this.log.push(stored);
      this.#push({ t: 'ack', id: f.id, seq: stored.seq });
      this.#botReply(f);
    } else if (f.t === 'ping') {
      this.#push({ t: 'pong' });
    }
  }

  #botReply(f) {
    const group = f.to.kind === 'group' ? this.groups.find((g) => g.id === f.to.id) : null;
    const bot = group ? group.members.find((m) => m !== this.me) : ['Sara', 'Omar'].includes(f.to.id) ? f.to.id : null;
    if (!bot) return;
    setTimeout(() => {
      const seq = ++this.seq;
      const reply = { t: 'msg', id: `bot-${seq}`, seq, from: bot, to: group ? f.to : { kind: 'user', id: this.me }, body: `Echo from ${bot}: message #${seq}`, enc: false, ts: Date.now() };
      this.log.push(reply);
      this.#push(reply);
    }, 600);
  }
}

// ---------------------------------------------------------------------------------------------

export const PROTOCOLS = ['ws', 'http', 'mock'];

export function createTransport(kind = 'ws') {
  switch (kind) {
    case 'ws':
      return new WsTransport();
    case 'http':
      return new HttpTransport();
    case 'mock':
      return new MockTransport();
    default:
      throw new Error(`Unknown transport: ${kind}`);
  }
}
