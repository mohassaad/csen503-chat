// transport.js: the ONLY file that talks to the network (owner: Ahmed, decisions A3, A4, C6, B6, B12).
// The UI never knows which protocol is underneath. Frames are the JSON objects of docs/contract.md.
//
//   const t = new Transport({ getToken, getLastSeq });
//   t.on('open' | 'close' | 'message' | 'status', fn);   't.connect()', 't.send(frame) -> true if handed to the network', 't.close()'
//   protocol: localStorage.protocol = 'ws' (default) or 'sse'  (settings page, C6). Pass { protocol } to override.
//
// ws : one WebSocket at /ws. First frame: hello{token,lastSeq}. Frames both ways on the same socket.
// sse: GET /events?token=&lastSeq= (server pushes), POST /api/send with 'Authorization: Bearer' (we send).
//      The stream is read with fetch() so it also works where EventSource is missing.
// Both: reconnect with backoff 0.5 s to 5 s, at once on the browser 'online' event or when the tab is shown,
//       ping every 25 s, and treat 75 s of silence as a dead link (airplane mode) and reconnect.

const PING_MS = 25000, DEAD_MS = 75000, BACKOFF_MIN = 500, BACKOFF_MAX = 5000;

class Emitter {
  #h = {};
  on(ev, fn) { (this.#h[ev] ??= new Set()).add(fn); return () => this.#h[ev].delete(fn); }
  emit(ev, ...a) { for (const fn of this.#h[ev] ?? []) { try { fn(...a); } catch (e) { console.error(e); } } }
}

const getStoredProtocol = () => {
  try { return globalThis.localStorage?.getItem('protocol') || 'ws'; } catch { return 'ws'; }
};

export class Transport extends Emitter {
  constructor({ getToken, getLastSeq, protocol, base, pingMs = PING_MS, deadMs = DEAD_MS } = {}) {
    super();
    this.getToken = getToken; this.getLastSeq = getLastSeq || (() => 0);
    this.protocol = protocol || getStoredProtocol();
    this.base = base ?? ''; // '' = same origin (browser); tests pass 'http://127.0.0.1:PORT'
    this.pingMs = pingMs; this.deadMs = deadMs;
    this.stopped = true; this.attempt = 0; this.lastRx = 0; this.isOpen = false;
    this.ws = null; this.abort = null; this.timers = new Set(); this.gen = 0;
  }

  connect() {
    if (!this.stopped) return;
    this.stopped = false;
    if (typeof window !== 'undefined') {
      this._wake = () => { if (!this.isOpen && !this.stopped) { this.attempt = 0; this.#reset(); this.#open(); } };
      window.addEventListener('online', this._wake);
      document.addEventListener('visibilitychange', this._vis = () => document.visibilityState === 'visible' && this._wake());
    }
    this.#open();
  }

  close() {
    this.stopped = true; this.#reset();
    if (typeof window !== 'undefined') {
      window.removeEventListener('online', this._wake); document.removeEventListener('visibilitychange', this._vis);
    }
    this.#setOpen(false);
  }

  send(frame) {
    if (!this.isOpen) return false;
    const text = JSON.stringify(frame);
    if (this.protocol === 'ws') {
      if (this.ws?.readyState !== 1) return false;
      this.ws.send(text); return true;
    }
    // sse mode: POST; the answer (ack or err) is delivered as a normal 'message'
    fetch(this.base + '/api/send', {
      method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + this.getToken() }, body: text,
    }).then((r) => r.json()).then((f) => { this.lastRx = Date.now(); this.emit('message', f); })
      .catch(() => this.#dead());
    return true;
  }

  // -- internals ----------------------------------------------------------------------------------
  #setOpen(v) {
    if (this.isOpen === v) return;
    this.isOpen = v; this.emit(v ? 'open' : 'close');
  }
  #timer(fn, ms, repeat) {
    const id = repeat ? setInterval(fn, ms) : setTimeout(() => { this.timers.delete(id); fn(); }, ms);
    this.timers.add(id); return id;
  }
  #reset() {
    this.gen++;
    for (const id of this.timers) { clearTimeout(id); clearInterval(id); }
    this.timers.clear();
    if (this.ws) { const w = this.ws; this.ws = null; w.onopen = w.onmessage = w.onclose = w.onerror = null; try { w.close(); } catch {} }
    if (this.abort) { this.abort.abort(); this.abort = null; }
  }
  #dead() {
    if (this.stopped) return;
    this.#reset(); this.#setOpen(false);
    const delay = Math.min(BACKOFF_MAX, BACKOFF_MIN * 2 ** this.attempt++);
    this.#timer(() => this.#open(), delay);
  }
  #alive() {
    this.lastRx = Date.now();
    if (this.attempt) this.attempt = 0;
  }
  #heartbeat(gen) {
    this.#timer(() => {
      if (gen !== this.gen) return;
      if (Date.now() - this.lastRx > this.deadMs) return this.#dead();
      if (this.protocol === 'ws') this.send({ t: 'ping' });
      else this.#postPing();
    }, this.pingMs, true);
  }
  #postPing() {
    fetch(this.base + '/api/send', { method: 'POST', headers: { Authorization: 'Bearer ' + this.getToken() }, body: '{"t":"ping"}' })
      .then(() => { this.lastRx = Date.now(); }).catch(() => {});
  }
  #open() {
    if (this.stopped) return;
    const gen = this.gen;
    this.lastRx = Date.now();
    this.protocol === 'ws' ? this.#openWs(gen) : this.#openSse(gen);
  }

  #openWs(gen) {
    const url = (this.base ? this.base.replace(/^http/, 'ws') : `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}`) + '/ws';
    const ws = new WebSocket(url);
    this.ws = ws;
    ws.onopen = () => {
      if (gen !== this.gen) return;
      ws.send(JSON.stringify({ t: 'hello', token: this.getToken(), lastSeq: this.getLastSeq() }));
      this.#heartbeat(gen);
    };
    ws.onmessage = (ev) => {
      if (gen !== this.gen) return;
      this.#alive();
      let f; try { f = JSON.parse(ev.data); } catch { return; }
      if (f.t === 'welcome') this.#setOpen(true);   // open means the server accepted our token
      if (f.t === 'pong') return;
      this.emit('message', f);
      if (f.t === 'err' && f.code === 'bad_token') { this.stopped = true; this.#reset(); this.#setOpen(false); }
    };
    ws.onclose = ws.onerror = () => { if (gen === this.gen) this.#dead(); };
  }

  async #openSse(gen) {
    const ctl = new AbortController(); this.abort = ctl;
    try {
      const url = `${this.base}/events?token=${encodeURIComponent(this.getToken())}&lastSeq=${this.getLastSeq()}`;
      const res = await fetch(url, { signal: ctl.signal, headers: { Accept: 'text/event-stream' } });
      if (res.status === 401) {                     // bad or expired token: tell the app, stop retrying
        this.emit('message', { t: 'err', code: 'bad_token', msg: 'bad token' });
        this.stopped = true; return;
      }
      if (!res.ok || !res.body) throw new Error('sse ' + res.status);
      this.#heartbeat(gen);
      const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done || gen !== this.gen) break;
        this.#alive();
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const ev = buf.slice(0, i); buf = buf.slice(i + 2);
          if (!ev.startsWith('data: ')) continue;           // ': ping' keep-alive comments
          let f; try { f = JSON.parse(ev.slice(6)); } catch { continue; }
          if (f.t === 'welcome') this.#setOpen(true);
          this.emit('message', f);
        }
      }
    } catch (e) { if (ctl.signal.aborted) return; }
    if (gen === this.gen) this.#dead();
  }
}

// The app's way in (see client/src/net/connection.js): createTransport({ token, getLastSeq, protocol? })
export function createTransport({ token, getToken, getLastSeq, ...rest } = {}) {
  return new Transport({ getToken: getToken || (() => token), getLastSeq, ...rest });
}
export default Transport;
