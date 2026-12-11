// ChatStore: everything the app knows, and the client half of the delivery rules (docs/protocol.md).
// Plain JavaScript, no React: components read it through useChat.js and re-render on every change.
//
//   Outbox      every msg / group frame stays in an outbox (saved in localStorage) until the server
//               acks it. It is resent on every reconnect and every 3 s -> no message loss.
//   Dedupe      messages are kept by id; a frame whose id we already have only updates it
//               -> no duplicates, even when the server replays or a resend crosses an ack.
//   Sync        lastSeq = highest server seq received since the last welcome. On every (re)connect
//               we send hello{lastSeq} and the server replays everything newer -> instant sync.
//   Encryption  if a chat has a key, outgoing bodies are encrypted and incoming ones decrypted here,
//               so the transport and the server only ever see ciphertext for that chat.

import { Emitter } from '../net/emitter.js';
import { createTransport } from '../net/transport.js';
import * as e2ee from '../crypto/e2ee.js';

const RETRY_MS = 3000;

export const dmConvId = (name) => `u:${name}`;
export const groupConvId = (id) => `g:${id}`;

/** UUID v4. crypto.randomUUID() is unavailable on plain-HTTP pages, getRandomValues() is not. */
export function newId() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

// localStorage can be full or blocked (private mode); the app must still work without it.
function load(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}
function save(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* ignore */
  }
}

export class ChatStore extends Emitter {
  constructor({ username, token, protocol }) {
    super();
    this.me = username;
    this.protocol = protocol;
    this.version = 0; // bumped on every change; React re-renders when it moves

    this.status = 'connecting'; // 'connecting' | 'online'
    this.users = new Map(); // name -> online?
    this.groups = new Map(); // id -> { id, name, creator, members }
    this.convs = new Map(); // conv id -> { id, kind: 'dm'|'group', peer?, groupId?, messages: [], unread }
    this.byId = new Map(); // message id -> message (dedupe and updates)
    this.activeId = null;
    this.notice = null; // last error to show the user

    this.lastSeq = 0;
    this.synced = false; // true once this connection's welcome arrived (see #onWelcome)
    this.helloSeq = 0;
    this.historyUpTo = 0;

    this.outboxKey = `csen503:outbox:${username}`;
    this.keysKey = `csen503:keys:${username}`;
    this.outbox = new Map(load(this.outboxKey, []).map((frame) => [frame.id, { frame, sentAt: 0 }]));
    this.keys = new Map(Object.entries(load(this.keysKey, {})).map(([chat, k]) => [chat, e2ee.fromBase64(k)]));

    this.transport = createTransport(protocol, token);
    this.transport.on('open', () => this.#onOpen());
    this.transport.on('close', () => this.#update({ status: 'connecting', synced: false }));
    this.transport.on('frame', (f) => this.#onFrame(f));
    this.transport.on('unauthorized', () => this.emit('unauthorized'));

    // Messages typed while offline before a reload are still in the outbox: show them as pending.
    for (const { frame } of this.outbox.values()) {
      if (frame.t !== 'msg') continue;
      const conv = this.#convFor(frame.to, this.me);
      const msg = this.#fromFrame({ ...frame, from: this.me }, 'pending');
      if (msg.enc) this.#decrypt(conv, msg);
      this.#addMessage(conv, msg);
    }
  }

  // ---- for React (useSyncExternalStore) ----

  subscribe = (fn) => this.on('change', fn);
  getVersion = () => this.version;

  // ---- lifecycle ----

  start() {
    this.retryTimer = setInterval(() => this.#retry(), RETRY_MS / 2);
    this.transport.start();
  }

  stop() {
    clearInterval(this.retryTimer);
    this.transport.stop();
  }

  // ---- actions from the UI ----

  openDm(name) {
    this.setActive(this.#conv(dmConvId(name), { kind: 'dm', peer: name }).id);
  }

  setActive(id) {
    this.activeId = id;
    const conv = this.convs.get(id);
    if (conv) conv.unread = 0;
    this.#changed();
  }

  send(convId, text) {
    const conv = this.convs.get(convId);
    if (!conv || text.trim() === '') return;
    const key = this.keys.get(this.chatKeyId(conv));
    const frame = {
      t: 'msg',
      id: newId(),
      to: conv.kind === 'group' ? { kind: 'group', id: conv.groupId } : { kind: 'user', id: conv.peer },
      body: key ? e2ee.encrypt(key, text) : text,
      enc: Boolean(key),
      ts: Date.now(),
    };
    // My own copy shows the plaintext at once; only the frame on the wire is encrypted.
    this.#addMessage(conv, { ...this.#fromFrame({ ...frame, from: this.me }, 'pending'), text });
    this.#queue(frame);
  }

  createGroup(name, members) {
    const group = { id: newId(), name, creator: this.me, members: [...new Set([this.me, ...members])] };
    this.#onGroup(group); // shown at once; the server's 'group' frame confirms it
    this.setActive(groupConvId(group.id));
    this.#queue({ t: 'group.create', id: group.id, name, members });
  }

  addMembers(groupId, members) {
    this.#queue({ t: 'group.add', id: newId(), group: groupId, members });
  }

  /** Set (or with an empty passphrase, remove) the shared key of a chat. */
  setKey(convId, passphrase) {
    const conv = this.convs.get(convId);
    const chat = this.chatKeyId(conv);
    if (passphrase) this.keys.set(chat, e2ee.deriveKey(passphrase, chat));
    else this.keys.delete(chat);
    save(this.keysKey, Object.fromEntries([...this.keys].map(([c, k]) => [c, e2ee.toBase64(k)])));
    for (const m of conv.messages) if (m.enc && m.locked) this.#decrypt(conv, m);
    this.#changed();
  }

  isEncrypted(conv) {
    return this.keys.has(this.chatKeyId(conv));
  }

  /** The same id on every member's phone, so everyone derives the same key from the same passphrase. */
  chatKeyId(conv) {
    return conv.kind === 'group' ? `group:${conv.groupId}` : `dm:${[this.me, conv.peer].sort().join('|')}`;
  }

  dismissNotice() {
    this.#update({ notice: null });
  }

  // ---- connection ----

  #onOpen() {
    this.helloSeq = this.lastSeq;
    this.#update({ status: 'online', synced: false });
    this.transport.send({ t: 'hello', lastSeq: this.lastSeq }); // the server replays everything newer
    for (const id of this.outbox.keys()) this.#trySend(id); // and resend whatever was never acked
  }

  #queue(frame) {
    this.outbox.set(frame.id, { frame, sentAt: 0 });
    this.#saveOutbox();
    this.#trySend(frame.id);
  }

  #trySend(id) {
    const entry = this.outbox.get(id);
    if (entry && this.transport.send(entry.frame)) entry.sentAt = Date.now();
  }

  #retry() {
    if (this.status !== 'online') return;
    const now = Date.now();
    for (const [id, entry] of this.outbox) if (now - entry.sentAt >= RETRY_MS) this.#trySend(id);
  }

  #acked(id) {
    if (this.outbox.delete(id)) this.#saveOutbox();
  }

  #saveOutbox() {
    save(this.outboxKey, [...this.outbox.values()].map((e) => e.frame));
  }

  // ---- incoming frames ----

  #onFrame(f) {
    switch (f.t) {
      case 'welcome':
        return this.#onWelcome(f);
      case 'msg':
        return this.#onMessage(f);
      case 'ack':
        return this.#onAck(f);
      case 'group':
        return this.#onGroup(f);
      case 'presence':
        this.users.set(f.user, f.online);
        return this.#changed();
      case 'error':
        return this.#onError(f);
      default: // pong
    }
  }

  #onWelcome(f) {
    this.users = new Map(f.users.map((u) => [u.name, u.online]));
    for (const g of f.groups) this.#onGroup(g);
    // Messages up to latestSeq that arrive after a first hello (lastSeq 0) are old history, not unread.
    this.historyUpTo = f.latestSeq;
    // Only from now on may lastSeq move: frames that arrived before this welcome could leave a gap
    // if the replay never arrives, and the next hello would then skip the missing messages.
    this.synced = true;
    this.#changed();
  }

  #onMessage(f) {
    if (this.synced) this.lastSeq = Math.max(this.lastSeq, f.seq);
    const known = this.byId.get(f.id);
    if (known) {
      // My own message coming back (replay, or a resend crossing its ack): just confirm it.
      if (known.status === 'pending') this.#onAck({ id: f.id, seq: f.seq });
      return;
    }
    const conv = this.#convFor(f.to, f.from);
    const msg = this.#fromFrame(f, f.from === this.me ? 'sent' : 'received');
    if (msg.enc) this.#decrypt(conv, msg);
    const isHistory = this.helloSeq === 0 && f.seq <= this.historyUpTo;
    if (!msg.mine && conv.id !== this.activeId && !isHistory) conv.unread += 1;
    this.#addMessage(conv, msg);
  }

  #onAck(f) {
    this.#acked(f.id);
    const m = this.byId.get(f.id);
    if (m && typeof f.seq === 'number') {
      Object.assign(m, { status: 'sent', seq: f.seq });
      const conv = this.convs.get(m.convId);
      conv.messages.sort(byOrder);
    }
    this.#changed();
  }

  #onGroup(g) {
    this.groups.set(g.id, { id: g.id, name: g.name, creator: g.creator, members: g.members });
    this.#conv(groupConvId(g.id), { kind: 'group', groupId: g.id });
    this.#changed();
  }

  #onError(f) {
    if (f.id && this.outbox.has(f.id)) {
      this.#acked(f.id); // the server refused it for good; retrying would not help
      const m = this.byId.get(f.id);
      if (m) m.status = 'failed';
    }
    this.#update({ notice: f.message });
  }

  // ---- helpers ----

  #conv(id, fields) {
    if (!this.convs.has(id)) this.convs.set(id, { id, messages: [], unread: 0, ...fields });
    return this.convs.get(id);
  }

  #convFor(to, from) {
    if (to.kind === 'group') return this.#conv(groupConvId(to.id), { kind: 'group', groupId: to.id });
    const peer = from === this.me ? to.id : from;
    return this.#conv(dmConvId(peer), { kind: 'dm', peer });
  }

  #fromFrame(f, status) {
    return { id: f.id, seq: f.seq, from: f.from, text: f.body, body: f.body, enc: f.enc, ts: f.ts, mine: f.from === this.me, status, locked: false };
  }

  #decrypt(conv, msg) {
    const key = this.keys.get(this.chatKeyId(conv));
    if (!key) return Object.assign(msg, { locked: true, text: 'Encrypted message. Set this chat\'s key to read it.' });
    try {
      Object.assign(msg, { locked: false, text: e2ee.decrypt(key, msg.body) });
    } catch {
      Object.assign(msg, { locked: true, text: 'Could not decrypt (different key?).' });
    }
  }

  #addMessage(conv, msg) {
    msg.convId = conv.id;
    this.byId.set(msg.id, msg);
    conv.messages.push(msg);
    conv.messages.sort(byOrder);
    this.#changed();
  }

  #update(patch) {
    Object.assign(this, patch);
    this.#changed();
  }

  #changed() {
    this.version++;
    this.emit('change');
  }
}

/** Server order (seq) first; messages not yet acked go last, in the order they were typed. */
function byOrder(a, b) {
  return (a.seq ?? Infinity) - (b.seq ?? Infinity) || a.ts - b.ts;
}
