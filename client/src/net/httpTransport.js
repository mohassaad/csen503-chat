// Protocol B: plain HTTP. Every send is a POST; receiving is a long-poll GET that the server holds
// open until it has something (up to 6 s), then the phone immediately asks again.
//
//   POST /api/session            -> {sid}            a numbered delivery queue for this device
//   POST /api/send?sid=S         one frame           -> {frames}: direct replies (ack, welcome...)
//   GET  /api/poll?sid=S&ack=N   -> {frames, last}   frames numbered above N
//
// `ack` tells the server which frames arrived, so a poll reply lost in airplane mode is simply sent
// again. A 404 means the server closed our session (no poll for 10 s, or a restart): open a new
// one and say hello again; the hello replay fills any gap.

import { Emitter, backoff } from './emitter.js';

const POLL_ABORT = 15000; // server holds ~6 s; anything much longer means the network is gone

class HttpError extends Error {
  constructor(status) {
    super(`HTTP ${status}`);
    this.status = status;
  }
}

export class HttpTransport extends Emitter {
  constructor(token) {
    super();
    this.headers = { Authorization: `Bearer ${token}` };
    this.sid = null;
    this.ack = 0;
    this.attempt = 0;
    this.running = false;
    this.generation = 0; // bumped on every new session so an old poll loop stops
    this.onOnline = () => !this.sid && this.#openSession();
  }

  start() {
    this.running = true;
    window.addEventListener('online', this.onOnline);
    this.#openSession();
  }

  stop() {
    this.running = false;
    window.removeEventListener('online', this.onOnline);
    clearTimeout(this.retryTimer);
    this.generation++;
    this.sid = null;
  }

  send(frame) {
    if (!this.sid) return false;
    const gen = this.generation;
    this.#request('POST', `/api/send?sid=${this.sid}`, frame)
      .then((body) => gen === this.generation && body.frames.forEach((f) => this.emit('frame', f)))
      .catch((err) => gen === this.generation && this.#lost(err));
    return true;
  }

  async #openSession() {
    clearTimeout(this.retryTimer);
    if (!this.running || this.opening) return;
    this.opening = true;
    try {
      const { sid } = await this.#request('POST', '/api/session');
      if (!this.running) return;
      this.sid = sid;
      this.ack = 0;
      this.attempt = 0;
      const gen = ++this.generation;
      this.emit('open');
      this.#pollLoop(gen);
    } catch (err) {
      if (err instanceof HttpError && err.status === 401) return this.#unauthorized();
      this.retryTimer = setTimeout(() => this.#openSession(), backoff(this.attempt++));
    } finally {
      this.opening = false;
    }
  }

  async #pollLoop(gen) {
    while (this.running && gen === this.generation) {
      try {
        const body = await this.#request('GET', `/api/poll?sid=${this.sid}&ack=${this.ack}`, undefined, POLL_ABORT);
        if (gen !== this.generation) return;
        this.ack = body.last;
        body.frames.forEach((f) => this.emit('frame', f));
      } catch (err) {
        if (gen === this.generation) this.#lost(err);
        return;
      }
    }
  }

  #lost(err) {
    if (err instanceof HttpError && err.status === 401) return this.#unauthorized();
    if (!this.sid) return;
    this.sid = null;
    this.generation++;
    this.emit('close');
    // 404 = the server forgot the session but is reachable: reconnect at once. Otherwise back off.
    const delay = err instanceof HttpError && err.status === 404 ? 0 : backoff(this.attempt++);
    this.retryTimer = setTimeout(() => this.#openSession(), delay);
  }

  #unauthorized() {
    this.stop();
    this.emit('unauthorized');
  }

  async #request(method, url, frame, timeoutMs = 10000) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await fetch(url, {
        method,
        headers: frame ? { ...this.headers, 'Content-Type': 'application/json' } : this.headers,
        body: frame ? JSON.stringify(frame) : undefined,
        signal: ctl.signal,
        cache: 'no-store',
      });
      if (!res.ok) throw new HttpError(res.status);
      return await res.json();
    } finally {
      clearTimeout(timer);
    }
  }
}
