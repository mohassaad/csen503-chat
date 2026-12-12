// One open chat: header, message log in seq order, composer.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import PassphraseDialog from './PassphraseDialog.jsx';
import AddMembersDialog from './AddMembersDialog.jsx';

// 🕓 until the server's ack (C5), ✓ once saved with a seq.
const STATUS_ICON = { pending: '🕓', sent: '✓', failed: '⚠️ not sent', received: '' };
const time = (ts) => (ts ? new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '');

export default function ChatView({ store, chat }) {
  const [dialog, setDialog] = useState(null); // 'key' | 'add' | null
  const [text, setText] = useState('');
  const logRef = useRef(null);
  const inputRef = useRef(null);
  const stick = useRef(true);

  const info = store.chats.get(chat);
  const messages = store.chatMessages(chat);
  const encrypted = store.hasKey(chat);
  const isGroup = info.kind === 'group';

  // Follow new messages unless the user scrolled up to read older ones.
  useLayoutEffect(() => {
    if (stick.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [messages.length]);
  useEffect(() => inputRef.current?.focus(), []);

  function send() {
    if (!text.trim()) return;
    store.send(chat, text);
    setText('');
    stick.current = true;
    inputRef.current?.focus();
  }

  return (
    <section className="chat">
      <header className="chathead">
        <button className="icon back" aria-label="Back to chats" onClick={() => store.openChat(null)}>
          ←
        </button>
        <div className="title">
          <strong>
            {encrypted && '🔒 '}
            {info.name}
          </strong>
          <span className="sub">{isGroup ? info.members.join(', ') : 'direct chat'}</span>
        </div>
        {isGroup && (
          <button className="btn ghost small" onClick={() => setDialog('add')}>
            Add
          </button>
        )}
        <button className="icon" title="Encryption passphrase" aria-label="Encryption passphrase" onClick={() => setDialog('key')}>
          🔑
        </button>
      </header>

      {!encrypted && store.hasLocked(chat) && (
        <button className="banner" onClick={() => setDialog('key')}>
          This chat has encrypted messages. Tap to type the passphrase.
        </button>
      )}

      <div
        className="log"
        ref={logRef}
        role="log"
        onScroll={() => {
          const l = logRef.current;
          stick.current = l.scrollHeight - l.scrollTop - l.clientHeight < 80;
        }}
      >
        {messages.length === 0 && <p className="empty">No messages yet.</p>}
        {messages.map((m) => (
          <div key={m.seq ?? `c:${m.cid}`} className={`bubble${m.mine ? ' mine' : ''}`}>
            {isGroup && !m.mine && <div className="who">{m.from}</div>}
            {/* Text, never HTML, so a message shows exactly as typed. dir=auto handles Arabic. */}
            <div className={`text${m.locked ? ' locked' : ''}`} dir="auto">
              {m.locked ? `🔒 ${m.text}` : m.text}
            </div>
            <div className="foot">
              {m.enc && !m.locked && '🔒 '}
              {time(m.ts)} {m.mine && <span title={m.status}>{STATUS_ICON[m.status]}</span>}
            </div>
          </div>
        ))}
      </div>

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <textarea
          ref={inputRef}
          rows={1}
          value={text}
          dir="auto"
          placeholder={encrypted ? 'Encrypted message' : 'Message'}
          enterKeyHint="send"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
        />
        <button className="btn">Send</button>
      </form>

      {dialog === 'key' && <PassphraseDialog store={store} chat={chat} onClose={() => setDialog(null)} />}
      {dialog === 'add' && <AddMembersDialog store={store} chat={chat} onClose={() => setDialog(null)} />}
    </section>
  );
}
