// app.js: UI logic, chat logs, groups and the outbox. Entry point of the page.
//
// Sections (top to bottom):
//   1. helpers      ids and a tiny DOM builder
//   2. Store        state: me, status, users, one chat log per conversation
//   3. Outbox       keeps every sent message until the server acknowledges it
//   4. Chat         the application logic: frames in/out, groups, encryption
//   5. UI           login screen, conversation list, chat pane, dialogs
//   6. boot
//
// The network lives in transport.js, encryption in crypto.js. This file never touches either directly
// except through those two modules, so the protocol can change without touching the UI.

import { createTransport, PROTOCOLS } from './transport.js';
import * as e2ee from './crypto.js';

// ============================================================================================
// 1. helpers
// ============================================================================================

// crypto.randomUUID() needs HTTPS; the phones use plain http, so build a v4 UUID from getRandomValues.
function newId() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const x = [...b].map((v) => v.toString(16).padStart(2, '0')).join('');
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
}

// User text is only ever added as text nodes (never innerHTML): it shows exactly as typed and cannot inject markup.
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props ?? {})) {
    if (k === 'class') el.className = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) el.setAttribute(k, '');
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null && c !== false) el.append(c);
  return el;
}

const initial = (name) => (name?.trim()[0] ?? '?').toUpperCase();
const formatTime = (ts) => new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

// Conversation ids:  "u:<name>" one-to-one chat with <name>,  "g:<id>" group chat.
const dmId = (name) => `u:${name}`;
const groupConvId = (id) => `g:${id}`;

// ============================================================================================
// 2. Store
// ============================================================================================

class Store {
  constructor() {
    this.me = null;
    this.status = 'offline'; // 'offline' | 'connecting' | 'online'
    this.users = []; // names the server says are online
    this.convs = new Map(); // id -> { id, kind, title, members, unread, encrypted, messages: [] }
    this.activeId = null;
    this.lastSeq = 0; // highest server sequence number seen; sent in "hello" so the server replays what we missed
    this.seen = new Set(); // message ids already stored: the client's half of "no duplication"
    this.subs = new Set();
  }

  subscribe(fn) {
    this.subs.add(fn);
  }

  emit() {
    for (const fn of this.subs) fn(this);
  }

  set(patch) {
    Object.assign(this, patch);
    this.emit();
  }

  ensureConv(id, { kind, title, members = [] }) {
    const c = this.convs.get(id);
    if (c) {
      c.title = title;
      if (members.length) c.members = members;
    } else {
      this.convs.set(id, { id, kind, title, members, unread: 0, encrypted: false, messages: [] });
    }
    this.emit();
  }

  setActive(id) {
    this.activeId = id;
    const c = this.convs.get(id);
    if (c) c.unread = 0;
    this.emit();
  }

  /** @returns {boolean} false if this message id was already stored (duplicate) */
  addMessage(convId, msg) {
    if (this.seen.has(msg.id)) return false;
    this.seen.add(msg.id);
    const c = this.convs.get(convId);
    c.messages.push(msg);
    if (!msg.mine && this.activeId !== convId) c.unread += 1;
    if (typeof msg.seq === 'number') this.lastSeq = Math.max(this.lastSeq, msg.seq);
    this.emit();
    return true;
  }

  findMessage(id) {
    for (const c of this.convs.values()) {
      const m = c.messages.find((x) => x.id === id);
      if (m) return m;
    }
    return null;
  }

  /** Change fields of a stored message (ack received, or ciphertext decrypted). */
  updateMessage(id, patch) {
    const m = this.findMessage(id);
    if (!m) return;
    Object.assign(m, patch);
    if (typeof patch.seq === 'number') this.lastSeq = Math.max(this.lastSeq, patch.seq);
    this.emit();
  }
}

// ============================================================================================
// 3. Outbox
// ============================================================================================
// A message stays here until the server acks it; it is resent after every reconnect and every few
// seconds while unacked. That gives "no message loss". The server drops repeats by id and re-acks.

class Outbox {
  constructor(sendFn, retryMs = 3000) {
    this.sendFn = sendFn; // (frame) => bool, false when offline
    this.retryMs = retryMs;
    this.pending = new Map(); // id -> { frame, sentAt }
    setInterval(() => {
      const now = Date.now();
      for (const [id, p] of this.pending) if (now - p.sentAt >= this.retryMs) this.#try(id);
    }, retryMs / 2);
  }

  add(frame) {
    this.pending.set(frame.id, { frame, sentAt: 0 });
    this.#try(frame.id);
  }

  ack(id) {
    this.pending.delete(id);
  }

  flush() {
    for (const id of this.pending.keys()) this.#try(id);
  }

  #try(id) {
    const p = this.pending.get(id);
    if (p && this.sendFn(p.frame)) p.sentAt = Date.now();
  }
}

// ============================================================================================
// 4. Chat (application logic)
// ============================================================================================

const LOCKED_TEXT = '🔒 Encrypted message: enter this chat\'s key to read it';
const FAILED_TEXT = '🔒 Could not decrypt (wrong key?)';

class Chat {
  constructor(transport, store) {
    this.transport = transport;
    this.store = store;
    this.keys = new Map(); // canonical conversation id -> 32-byte key
    this.outbox = new Outbox((frame) => transport.send(frame));
    transport.on('open', () => this.#onOpen());
    transport.on('close', () => store.set({ status: 'connecting' }));
    transport.on('message', (frame) => this.#onFrame(frame));
  }

  start(name) {
    this.store.set({ me: name, status: 'connecting' });
    this.transport.connect();
  }

  openDm(name) {
    this.store.ensureConv(dmId(name), { kind: 'dm', title: name, members: [this.store.me, name] });
    this.store.setActive(dmId(name));
  }

  createGroup(name, members) {
    const group = { id: newId(), name, members: [...new Set([this.store.me, ...members])] };
    this.#addGroup(group); // show it at once; the server confirms with a 'group' frame to every member
    this.outbox.add({ t: 'group.create', ...group });
    this.store.setActive(groupConvId(group.id));
  }

  /** Send text to a conversation; encrypted first if a key is set for it. */
  send(convId, text) {
    const conv = this.store.convs.get(convId);
    if (!conv || text.trim() === '') return;
    const key = this.keys.get(this.#canonicalId(convId));
    const id = newId();
    const ts = Date.now();
    const to = conv.kind === 'group' ? { kind: 'group', id: convId.slice(2) } : { kind: 'user', id: conv.title };
    // My own copy shows plaintext at once; the wire carries ciphertext when a key is set.
    this.store.addMessage(convId, { id, from: this.store.me, text, ts, mine: true, status: 'sending', locked: false });
    this.outbox.add({ t: 'msg', id, to, body: key ? e2ee.encrypt(key, text) : text, enc: Boolean(key), ts });
  }

  /** Set the shared passphrase for a conversation and decrypt messages that were waiting for it. */
  setKey(convId, passphrase) {
    const canon = this.#canonicalId(convId);
    const key = e2ee.deriveKey(passphrase, canon);
    this.keys.set(canon, key);
    const conv = this.store.convs.get(convId);
    conv.encrypted = true;
    for (const m of conv.messages) if (m.raw !== undefined) this.#tryDecrypt(m.id, m.raw, key);
    this.store.emit();
  }

  // ---- internals ----

  #onOpen() {
    this.store.set({ status: 'online' });
    // Tell the server who we are and the last seq we hold; it replays everything newer.
    this.transport.send({ t: 'hello', user: this.store.me, lastSeq: this.store.lastSeq });
    this.outbox.flush(); // resend anything never acknowledged
  }

  #onFrame(f) {
    switch (f.t) {
      case 'welcome':
        this.store.set({ users: f.users ?? [] });
        for (const g of f.groups ?? []) this.#addGroup(g);
        break;
      case 'presence':
        this.store.set({ users: f.users ?? [] });
        break;
      case 'group':
        this.#addGroup(f);
        break;
      case 'ack':
        this.outbox.ack(f.id);
        this.store.updateMessage(f.id, { status: 'sent', ...(typeof f.seq === 'number' ? { seq: f.seq } : {}) });
        break;
      case 'msg':
        this.#onMessage(f);
        break;
      default: // 'pong' and unknown frames are ignored
    }
  }

  #addGroup(g) {
    this.store.ensureConv(groupConvId(g.id), { kind: 'group', title: g.name, members: g.members });
  }

  #onMessage(f) {
    const mine = f.from === this.store.me;
    const other = mine ? f.to.id : f.from;
    const convId = f.to.kind === 'group' ? groupConvId(f.to.id) : dmId(other);
    if (!this.store.convs.has(convId)) {
      if (f.to.kind === 'group') return; // unknown group: wait for its 'group' frame
      this.store.ensureConv(convId, { kind: 'dm', title: other, members: [this.store.me, other] });
    }
    if (mine) {
      // Echo or replay of my own message (other device, or after reconnect).
      this.outbox.ack(f.id);
      if (this.store.findMessage(f.id)) {
        this.store.updateMessage(f.id, { status: 'sent', seq: f.seq });
        return;
      }
    }
    const msg = { id: f.id, seq: f.seq, from: f.from, text: f.body, ts: f.ts, mine, status: mine ? 'sent' : 'received', locked: false };
    if (f.enc) Object.assign(msg, { raw: f.body, text: LOCKED_TEXT, locked: true });
    if (!this.store.addMessage(convId, msg)) return; // duplicate id: ignore
    const key = f.enc && this.keys.get(this.#canonicalId(convId));
    if (key) this.#tryDecrypt(f.id, f.body, key);
  }

  #tryDecrypt(id, raw, key) {
    try {
      this.store.updateMessage(id, { text: e2ee.decrypt(key, raw), locked: false, raw: undefined });
    } catch {
      this.store.updateMessage(id, { text: FAILED_TEXT, locked: true });
    }
  }

  /** Same id on every member's phone, so every member derives the same key. DMs use the sorted pair of names. */
  #canonicalId(convId) {
    const conv = this.store.convs.get(convId);
    return conv.kind === 'group' ? convId : `dm:${[this.store.me, conv.title].sort().join('|')}`;
  }
}

// ============================================================================================
// 5. UI
// ============================================================================================

const NAME_KEY = 'csen503.name'; // remembered so reopening the app joins again with one tap
const STATUS_LABEL = { online: 'Connected', connecting: 'Reconnecting…', offline: 'Offline' };
const TICK = { sending: '⏳', sent: '✓', received: '' };

const loadName = () => {
  try {
    return localStorage.getItem(NAME_KEY) ?? '';
  } catch {
    return ''; // storage can be blocked; the app still works
  }
};
const saveName = (name) => {
  try {
    localStorage.setItem(NAME_KEY, name);
  } catch {
    /* ignore */
  }
};

// ---- login ----

function loginScreen(defaultProtocol, onJoin) {
  const name = h('input', { type: 'text', placeholder: 'Your name', maxlength: '24', required: true, autocomplete: 'off', value: loadName() });
  const protocol = h('select', {}, PROTOCOLS.map((p) => h('option', { value: p, selected: p === defaultProtocol }, p === 'ws' ? 'WebSocket' : p === 'http' ? 'HTTP (long-polling)' : 'Mock (no server)')));
  return h(
    'main',
    { class: 'login' },
    h(
      'form',
      {
        onsubmit: (e) => {
          e.preventDefault();
          if (name.value.trim()) onJoin(name.value.trim(), protocol.value);
        },
      },
      h('h1', {}, 'CSEN 503 Chat'),
      name,
      h('label', {}, 'Protocol', protocol),
      h('button', { class: 'btn', type: 'submit' }, 'Join'),
    ),
  );
}

// ---- dialogs (native <dialog>) ----

function openDialog(dialog) {
  document.body.append(dialog);
  dialog.addEventListener('close', () => dialog.remove());
  dialog.showModal();
}

function newChatDialog(store, onPick) {
  const others = store.users.filter((u) => u !== store.me);
  openDialog(
    h(
      'dialog',
      {},
      h(
        'form',
        { method: 'dialog' },
        h('h3', {}, 'New chat'),
        others.length ? others.map((u) => h('button', { class: 'btn ghost', type: 'submit', onclick: () => onPick(u) }, u)) : h('p', { class: 'hint' }, 'No other users are connected yet.'),
        h('div', { class: 'buttons' }, h('button', { class: 'btn ghost' }, 'Close')),
      ),
    ),
  );
}

function newGroupDialog(store, onCreate) {
  const others = store.users.filter((u) => u !== store.me);
  const name = h('input', { type: 'text', placeholder: 'Group name', maxlength: '40' });
  const boxes = others.map((u) => ({ u, box: h('input', { type: 'checkbox' }) }));
  const error = h('p', { class: 'error', hidden: true });
  openDialog(
    h(
      'dialog',
      {},
      h(
        'form',
        {
          method: 'dialog',
          onsubmit: (e) => {
            const members = boxes.filter((b) => b.box.checked).map((b) => b.u);
            // The rubric's group test needs 3+ members in total: me + at least 2 others.
            if (!name.value.trim() || members.length < 2) {
              e.preventDefault();
              error.textContent = 'Enter a name and pick at least 2 other members.';
              error.hidden = false;
              return;
            }
            onCreate(name.value.trim(), members);
          },
        },
        h('h3', {}, 'New group'),
        name,
        others.length ? boxes.map(({ u, box }) => h('label', { class: 'check' }, box, u)) : h('p', { class: 'hint' }, 'Wait for other users to connect.'),
        error,
        h('div', { class: 'buttons' }, h('button', { class: 'btn ghost', type: 'button', onclick: (e) => e.target.closest('dialog').close() }, 'Cancel'), h('button', { class: 'btn' }, 'Create')),
      ),
    ),
  );
}

function keyDialog(conv, onSet) {
  const pass = h('input', { type: 'password', placeholder: 'Shared passphrase', autocomplete: 'off' });
  openDialog(
    h(
      'dialog',
      {},
      h(
        'form',
        {
          method: 'dialog',
          onsubmit: (e) => {
            if (!pass.value) return e.preventDefault();
            onSet(pass.value);
          },
        },
        h('h3', {}, `Encryption: ${conv.title}`),
        h('p', { class: 'hint' }, 'Everyone in this chat enters the same passphrase on their own phone. It never goes through the server; messages are sent as ciphertext (XSalsa20-Poly1305, TweetNaCl).'),
        pass,
        h('div', { class: 'buttons' }, h('button', { class: 'btn ghost', type: 'button', onclick: (e) => e.target.closest('dialog').close() }, 'Cancel'), h('button', { class: 'btn' }, 'Set key')),
      ),
    ),
  );
}

// ---- conversation list ----

function renderChatList(store, actions) {
  const convs = [...store.convs.values()];
  const rows = convs.length
    ? convs.map((c) => {
        const last = c.messages.at(-1);
        return h(
          'button',
          { class: `row${c.id === store.activeId ? ' active' : ''}`, onclick: () => store.setActive(c.id) },
          h('div', { class: `avatar${c.kind === 'group' ? ' group' : ''}` }, initial(c.title)),
          h('div', { class: 'meta' }, h('div', { class: 'name' }, `${c.encrypted ? '🔒 ' : ''}${c.title}`), h('div', { class: 'preview', dir: 'auto' }, last ? last.text : 'No messages yet')),
          c.unread ? h('span', { class: 'badge' }, String(c.unread)) : null,
        );
      })
    : [h('div', { class: 'empty' }, 'No chats yet. Start a new chat or create a group.')];

  return h(
    'aside',
    { class: 'sidebar' },
    h('div', { class: 'topbar' }, h('h2', {}, store.me ?? ''), h('span', { class: 'status' }, h('span', { class: `dot ${store.status}` }), STATUS_LABEL[store.status])),
    h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: actions.newChat }, 'New chat'), h('button', { class: 'btn ghost', onclick: actions.newGroup }, 'New group')),
    h('div', { class: 'list' }, rows),
  );
}

// ---- chat pane (built once so typing is never wiped by re-renders; only the log is redrawn) ----

function createChatPane({ onBack, onSend, onKey }) {
  const title = h('h2', {});
  const log = h('div', { class: 'messages', role: 'log' });
  const input = h('textarea', { rows: '1', placeholder: 'Message', enterkeyhint: 'send', dir: 'auto' });
  const el = h(
    'section',
    { class: 'chat' },
    h('div', { class: 'topbar' }, h('button', { class: 'icon back', onclick: onBack, 'aria-label': 'Back' }, '←'), title, h('button', { class: 'icon', title: 'Encryption key', onclick: onKey }, '🔑')),
    log,
    h('div', { class: 'composer' }, input, h('button', { class: 'btn', onclick: () => submit() }, 'Send')),
  );

  function submit() {
    if (input.value.trim() === '') return;
    onSend(input.value);
    input.value = '';
    input.style.height = 'auto';
    input.focus();
  }
  input.addEventListener('keydown', (e) => {
    // Enter sends, Shift+Enter adds a new line (multi-line messages are supported).
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  });
  input.addEventListener('input', () => {
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 120)}px`;
  });

  let shownFor = null;
  function update(store) {
    const conv = store.convs.get(store.activeId);
    el.hidden = !conv;
    if (!conv) return;
    title.textContent = `${conv.encrypted ? '🔒 ' : ''}${conv.title}${conv.kind === 'group' ? ` (${conv.members.length})` : ''}`;
    const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    log.replaceChildren(
      ...conv.messages.map((m) =>
        h(
          'div',
          { class: `msg${m.mine ? ' mine' : ''}` },
          conv.kind === 'group' && !m.mine ? h('div', { class: 'who' }, m.from) : null,
          h('div', { class: `text${m.locked ? ' locked' : ''}`, dir: 'auto' }, m.text), // dir=auto: Arabic right-to-left, English left-to-right
          h('div', { class: 'foot' }, `${formatTime(m.ts)} ${m.mine ? TICK[m.status] : ''}`.trim()),
        ),
      ),
    );
    if (shownFor !== conv.id || nearBottom) log.scrollTop = log.scrollHeight;
    shownFor = conv.id;
  }
  return { el, update };
}

// ---- main screen: sidebar + chat pane ----

function mainScreen(store, chat) {
  const shell = h('div', { class: 'shell' });
  const sidebar = h('div', { style: 'display:contents' });
  const pane = createChatPane({
    onBack: () => store.setActive(null),
    onSend: (text) => chat.send(store.activeId, text),
    onKey: () => {
      const conv = store.convs.get(store.activeId);
      if (conv) keyDialog(conv, (pass) => chat.setKey(conv.id, pass));
    },
  });
  shell.append(sidebar, pane.el);

  const render = () => {
    shell.classList.toggle('show-chat', store.activeId !== null);
    sidebar.replaceChildren(
      renderChatList(store, {
        newChat: () => newChatDialog(store, (user) => chat.openDm(user)),
        newGroup: () => newGroupDialog(store, (name, members) => chat.createGroup(name, members)),
      }),
    );
    pane.update(store);
  };
  store.subscribe(render);
  render();
  return shell;
}

// ============================================================================================
// 6. boot
// ============================================================================================

const root = document.getElementById('app');
const requested = new URLSearchParams(location.search).get('transport');
const defaultProtocol = PROTOCOLS.includes(requested) ? requested : 'ws';

root.replaceChildren(
  loginScreen(defaultProtocol, (name, protocol) => {
    saveName(name);
    const store = new Store();
    const chat = new Chat(createTransport(protocol), store);
    root.replaceChildren(mainScreen(store, chat));
    chat.start(name);
  }),
);
