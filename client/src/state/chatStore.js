// ChatStore: everything the phone knows, and the client half of the delivery rules (docs/contract.md
// section 4). Plain JavaScript, no React: components read it through useStore.js.
//
//   Numbering  the server gives every message a global `seq` (rule 1). Messages are kept by seq and
//              shown in seq order; a `msg` whose seq we already hold is skipped (rule 7).
//   Cursor     lastSeq = highest seq received in a `msg` frame (rule 4). It goes to the server on every
//              connect (hello or the SSE URL), which replays everything newer, then `synced` (rule 5).
//              `history` frames and acks never move it. Gaps are normal (rule 8).
//   Outbox     every msg / group.create / group.add waits in an outbox saved in localStorage (C5). It is
//              resent every 3 s and on reconnect with the same cid until the ack (B4).
//   Encryption a chat with a passphrase encrypts on send and decrypts on receive (C2-C4). Keys live in
//              memory only; without one, an encrypted message shows "encrypted" (C7).
//   Cache      messages (as received, so encrypted ones stay ciphertext) and lastSeq are saved together
//              in localStorage, so a reload asks only for what is new. A new device starts at 0 (B14).

import { createTransport } from '../net/connection.js';
import * as e2ee from '../crypto/e2ee.js';

const RETRY_MS = 3000; // contract section 9
const SAVE_DELAY_MS = 400;

const norm = (name) => String(name).toLowerCase();

/** Direct chat id (B7): "dm:" + the two usernames sorted, joined with "|". */
export const dmChatId = (a, b) => `dm:${[norm(a), norm(b)].sort().join('|')}`;
export const isGroup = (chat) => chat.startsWith('g:');

// localStorage can be full or blocked (private mode); the app must keep working without it.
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
    return true;
  } catch {
    return false;
  }
}

function randomPart() {
  const b = crypto.getRandomValues(new Uint8Array(4)); // randomUUID() needs HTTPS; this does not
  return Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
}

/** Server order (seq); used to insert a message that arrived out of order. */
const bySeq = (a, b) => a.seq - b.seq;

export class ChatStore {
  constructor({ user, token }) {
    this.me = user;
    this.token = token;
    this.version = 0;
    this.listeners = new Set();

    this.status = 'connecting'; // 'connecting' | 'syncing' | 'online'
    this.chats = new Map(); // chat id -> { chat, name, members, kind: 'dm' | 'group' }
    this.messages = new Map(); // chat id -> messages with a seq, in seq order
    this.pending = new Map(); // chat id -> my messages still waiting for their ack, in typing order
    this.seqs = new Map(); // seq -> message (dedupe, rule 7)
    this.mineByCid = new Map(); // cid -> my message, until it has a seq
    this.unread = new Map(); // chat id -> count
    this.keys = new Map(); // chat id -> 32-byte key. Memory only, never saved (C2)
    this.pendingGroups = []; // group.create frames not answered yet
    this.activeChat = null;
    this.notice = null;
    this.lastSeq = 0;

    this.k = {
      cache: `csen503:cache:${norm(user)}`,
      outbox: `csen503:outbox:${norm(user)}`,
      counter: `csen503:cid:${norm(user)}`,
    };

    // Saved state from the last visit.
    const cache = load(this.k.cache, null);
    if (cache) {
      for (const c of cache.chats ?? []) this.#upsertChat(c);
      for (const m of cache.msgs ?? []) this.#addMessage(m, { history: true });
      this.lastSeq = cache.lastSeq ?? 0;
    }
    this.outbox = new Map(load(this.k.outbox, []).map((frame) => [frame.cid, { frame, sentAt: 0 }]));
    for (const { frame } of this.outbox.values()) {
      if (frame.t === 'msg') this.#addPending(frame, null);
      if (frame.t === 'group.create') this.pendingGroups.push(frame);
    }

    this.transport = createTransport({ token, getLastSeq: () => this.lastSeq });
    this.transport.on('open', () => this.#onOpen());
    this.transport.on('close', () => this.#set({ status: 'connecting' }));
    this.transport.on('message', (f) => this.#onFrame(f));

    this.onPageHide = () => this.#saveCache();
  }

  // ---- for React (useSyncExternalStore) ----

  subscribe = (fn) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };
  getVersion = () => this.version;

  // ---- lifecycle ----

  start() {
    this.retryTimer = setInterval(() => this.#retry(), 1000);
    window.addEventListener('pagehide', this.onPageHide);
    this.transport.connect();
  }

  stop() {
    clearInterval(this.retryTimer);
    window.removeEventListener('pagehide', this.onPageHide);
    this.transport.close();
    this.#saveCache();
  }

  // ---- what the screens read ----

  chatList() {
    const last = (c) => this.lastMessage(c.chat)?.ts ?? 0;
    return [...this.chats.values()].sort((a, b) => last(b) - last(a) || a.name.localeCompare(b.name));
  }

  chatMessages(chat) {
    return [...(this.messages.get(chat) ?? []), ...(this.pending.get(chat) ?? [])];
  }

  lastMessage(chat) {
    return this.pending.get(chat)?.at(-1) ?? this.messages.get(chat)?.at(-1);
  }

  /** Everyone I share a chat with: suggestions for new chats and groups. */
  knownUsers() {
    const names = new Set();
    for (const c of this.chats.values()) for (const m of c.members) names.add(m);
    names.delete(norm(this.me));
    names.delete(this.me);
    return [...names].sort();
  }

  hasKey(chat) {
    return this.keys.has(chat);
  }

  /** True if the chat holds encrypted messages this phone cannot read yet. */
  hasLocked(chat) {
    return this.chatMessages(chat).some((m) => m.locked);
  }

  outboxSize() {
    return this.outbox.size;
  }

  // ---- actions from the screens ----

  openChat(chat) {
    this.activeChat = chat;
    if (chat) this.unread.delete(chat);
    this.#changed();
  }

  openDm(peer) {
    const chat = dmChatId(this.me, peer);
    this.#upsertChat({ chat, members: [norm(this.me), norm(peer)] }); // the server creates it on the first message
    this.openChat(chat);
  }

  send(chat, text) {
    if (!text.trim()) return;
    const key = this.keys.get(chat);
    const frame = { t: 'msg', cid: this.#newCid(), chat, body: key ? e2ee.encrypt(key, text) : text, enc: Boolean(key), ts: Date.now() };
    this.#addPending(frame, text); // my copy shows the plaintext at once; only the wire carries ciphertext
    this.#queue(frame);
  }

  createGroup(name, members) {
    const frame = { t: 'group.create', cid: this.#newCid(), name, members: members.map(norm) };
    this.pendingGroups.push(frame);
    this.#queue(frame);
  }

  addMembers(chat, members) {
    this.#queue({ t: 'group.add', cid: this.#newCid(), chat, members: members.map(norm) });
  }

  /** Set the chat's passphrase (C2), or remove it with an empty one. Deriving takes a moment on a phone. */
  async setPassphrase(chat, passphrase) {
    if (passphrase) {
      await new Promise((r) => setTimeout(r, 0)); // let the screen show "working" first
      this.keys.set(chat, e2ee.deriveKey(passphrase, chat));
    } else {
      this.keys.delete(chat);
    }
    for (const m of this.chatMessages(chat)) if (m.enc) this.#decrypt(m);
    this.#changed();
  }

  dismissNotice() {
    this.#set({ notice: null });
  }

  /** Forget the local cache and stop saving it: after a reload the phone asks for everything from 0 (B14). */
  resetCache() {
    this.cacheOff = true;
    this.#dropCache();
  }

  #dropCache() {
    try {
      localStorage.removeItem(this.k.cache);
    } catch {
      /* ignore */
    }
  }

  // ---- connection ----

  #onOpen() {
    // The transport has sent hello{token,lastSeq} (WS) or put lastSeq in the URL (SSE).
    this.helloSeq = this.lastSeq;
    this.#set({ status: 'syncing' });
    for (const cid of this.outbox.keys()) this.#trySend(cid); // resend everything not acked, same cid
  }

  #queue(frame) {
    this.outbox.set(frame.cid, { frame, sentAt: 0 });
    this.#saveOutbox();
    this.#trySend(frame.cid);
    this.#changed();
  }

  #trySend(cid) {
    const entry = this.outbox.get(cid);
    if (entry && this.transport.send(entry.frame)) entry.sentAt = Date.now();
  }

  #retry() {
    if (this.status === 'connecting') return;
    const now = Date.now();
    for (const [cid, entry] of this.outbox) if (now - entry.sentAt >= RETRY_MS) this.#trySend(cid);
  }

  #done(cid) {
    if (this.outbox.delete(cid)) this.#saveOutbox();
  }

  #saveOutbox() {
    save(this.k.outbox, [...this.outbox.values()].map((e) => e.frame));
  }

  #newCid() {
    const n = (load(this.k.counter, 0) || 0) + 1;
    save(this.k.counter, n);
    return `${norm(this.me)}-${n}-${randomPart()}`; // userId-counter-random (contract section 3)
  }

  // ---- incoming frames ----

  #onFrame(f) {
    switch (f?.t) {
      case 'welcome':
        return this.#onWelcome(f);
      case 'msg':
        return this.#onMsg(f);
      case 'synced':
        return this.#set({ status: 'online' });
      case 'ack':
        return this.#onAck(f);
      case 'group':
        return this.#onGroup(f);
      case 'history':
        return this.#onHistory(f);
      case 'err':
        return this.#onErr(f);
      default: // pong, and unknown types are ignored (contract section 3)
    }
  }

  #onWelcome(f) {
    if (f.user) this.me = f.user;
    for (const c of f.chats ?? []) this.#upsertChat(c);
    this.#changed();
  }

  #onMsg(f) {
    if (typeof f.seq !== 'number' || !f.chat) return;
    if (f.seq > this.lastSeq) this.lastSeq = f.seq; // rule 4: highest seq received
    const isReplay = this.status !== 'online';
    const added = this.#addMessage(f, { history: isReplay && this.helloSeq === 0 });
    if (added) this.#scheduleSave();
  }

  #onAck(f) {
    if (!f.cid) return;
    this.#done(f.cid);
    const m = this.mineByCid.get(f.cid);
    if (m && typeof f.seq === 'number') this.#confirm(m, f.seq);
    this.#changed();
  }

  #onHistory(f) {
    // Whole history of a group I was just added to (B9). It must not move the cursor.
    this.#upsertChat({ chat: f.chat });
    let added = false;
    for (const m of f.msgs ?? []) added = this.#addMessage({ ...m, chat: m.chat ?? f.chat }, { history: true }) || added;
    if (added) this.#scheduleSave();
    this.#changed();
  }

  #onGroup(f) {
    const known = this.chats.has(f.chat);
    this.#upsertChat(f);
    // A group.create of mine is answered by this frame (by cid if the server echoes it, else by name and members).
    const i = this.pendingGroups.findIndex(
      (p) => (f.cid && p.cid === f.cid) || (p.name === f.name && p.members.every((m) => f.members.map(norm).includes(m))),
    );
    if (i >= 0) {
      const [p] = this.pendingGroups.splice(i, 1);
      this.#done(p.cid);
      if (!known) this.activeChat = f.chat;
    }
    // A group.add of mine is done once every added member is in.
    for (const [cid, { frame }] of this.outbox) {
      if (frame.t === 'group.add' && frame.chat === f.chat && frame.members.every((m) => f.members.map(norm).includes(m))) this.#done(cid);
    }
    this.#scheduleSave();
    this.#changed();
  }

  #onErr(f) {
    if (f.code === 'bad_token') {
      for (const fn of this.unauthorizedHandlers ?? []) fn();
      return;
    }
    if (f.cid && this.outbox.has(f.cid)) {
      // Refused for good (for example not_member): retrying would not help.
      const { frame } = this.outbox.get(f.cid);
      this.#done(f.cid);
      const m = this.mineByCid.get(f.cid);
      if (m) m.status = 'failed';
      if (frame.t === 'group.create') this.pendingGroups = this.pendingGroups.filter((p) => p.cid !== f.cid);
    }
    const text = { not_member: 'You are not a member of that chat (or that user does not exist).', rate: 'Slow down: too many messages.', bad_frame: 'The server rejected a request.', server: 'Server error.' };
    this.#set({ notice: f.msg || text[f.code] || 'Error' });
  }

  onUnauthorized(fn) {
    (this.unauthorizedHandlers ??= new Set()).add(fn);
    return () => this.unauthorizedHandlers.delete(fn);
  }

  // ---- helpers ----

  #upsertChat({ chat, name, members }) {
    if (!chat) return;
    const old = this.chats.get(chat);
    const kind = isGroup(chat) ? 'group' : 'dm';
    const mem = members?.map(norm) ?? old?.members ?? (kind === 'dm' ? chat.slice(3).split('|') : []);
    const title = kind === 'dm' ? (mem.find((m) => m !== norm(this.me)) ?? norm(this.me)) : (name ?? old?.name ?? 'Group');
    this.chats.set(chat, { chat, kind, name: title, members: mem });
  }

  /** Add a server message. Returns false if its seq is already held (rule 7). */
  #addMessage(f, { history }) {
    if (typeof f.seq !== 'number' || this.seqs.has(f.seq)) return false;
    this.#upsertChat({ chat: f.chat });
    // My own message coming back (replay, or a resend crossing its ack): confirm the pending copy.
    const mine = norm(f.from) === norm(this.me);
    const own = mine && this.mineByCid.get(f.cid);
    if (own) {
      this.#done(f.cid);
      this.#confirm(own, f.seq);
      return true;
    }
    const m = { seq: f.seq, cid: f.cid, chat: f.chat, from: f.from, body: f.body, enc: Boolean(f.enc), ts: f.ts, mine, status: mine ? 'sent' : 'received' };
    this.#decrypt(m);
    this.seqs.set(m.seq, m);
    this.#insert(m);
    if (!mine && !history && f.chat !== this.activeChat) this.unread.set(f.chat, (this.unread.get(f.chat) ?? 0) + 1);
    this.#changed();
    return true;
  }

  #addPending(frame, plaintext) {
    this.#upsertChat({ chat: frame.chat });
    const m = { seq: null, cid: frame.cid, chat: frame.chat, from: this.me, body: frame.body, enc: frame.enc, ts: frame.ts, mine: true, status: 'pending' };
    if (plaintext != null) Object.assign(m, { text: plaintext, locked: false });
    else this.#decrypt(m);
    this.mineByCid.set(m.cid, m);
    const list = this.pending.get(m.chat) ?? [];
    list.push(m);
    this.pending.set(m.chat, list);
    this.#changed();
  }

  /** My pending message got its seq: move it into the numbered list. */
  #confirm(m, seq) {
    this.mineByCid.delete(m.cid);
    const list = this.pending.get(m.chat);
    if (list) this.pending.set(m.chat, list.filter((x) => x !== m));
    if (this.seqs.has(seq)) return; // already shown under this seq
    Object.assign(m, { seq, status: 'sent' });
    this.seqs.set(seq, m);
    this.#insert(m);
    this.#scheduleSave();
  }

  #insert(m) {
    const list = this.messages.get(m.chat) ?? [];
    if (list.length === 0 || list.at(-1).seq < m.seq) list.push(m); // the usual case: replay and live arrive in order
    else {
      list.push(m);
      list.sort(bySeq);
    }
    this.messages.set(m.chat, list);
  }

  #decrypt(m) {
    if (!m.enc) return Object.assign(m, { text: m.body, locked: false });
    const key = this.keys.get(m.chat);
    if (!key) return Object.assign(m, { text: 'encrypted', locked: true, badKey: false }); // C7
    try {
      Object.assign(m, { text: e2ee.decrypt(key, m.body), locked: false, badKey: false });
    } catch {
      Object.assign(m, { text: 'encrypted (wrong passphrase?)', locked: true, badKey: true });
    }
  }

  #scheduleSave() {
    clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => this.#saveCache(), SAVE_DELAY_MS);
  }

  /** Messages and lastSeq go in one key, so they can never disagree. */
  #saveCache() {
    clearTimeout(this.saveTimer);
    if (this.cacheOff) return;
    const msgs = [];
    for (const list of this.messages.values()) {
      for (const m of list) msgs.push({ seq: m.seq, cid: m.cid, chat: m.chat, from: m.from, body: m.body, enc: m.enc, ts: m.ts });
    }
    const chats = [...this.chats.values()].map(({ chat, name, members }) => ({ chat, name, members }));
    // Full storage: drop the cache and start from 0 next time rather than keep a cursor without its messages.
    if (!save(this.k.cache, { lastSeq: this.lastSeq, chats, msgs })) this.#dropCache();
  }

  #set(patch) {
    Object.assign(this, patch);
    this.#changed();
  }

  /** Many frames can arrive in one burst (replay): re-render once per burst. */
  #changed() {
    this.version++;
    if (this.notifyQueued) return;
    this.notifyQueued = true;
    queueMicrotask(() => {
      this.notifyQueued = false;
      for (const fn of this.listeners) fn();
    });
  }
}
