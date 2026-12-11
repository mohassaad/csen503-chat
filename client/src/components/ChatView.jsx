// One open conversation: header, message log and composer.

import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { convTitle } from './ChatList.jsx';
import KeyDialog from './KeyDialog.jsx';
import AddMembersDialog from './AddMembersDialog.jsx';

const STATUS_ICON = { pending: '⏳', sent: '✓', failed: '⚠️', received: '' };
const time = (ts) => new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

export default function ChatView({ store, conv }) {
  const [dialog, setDialog] = useState(null); // 'key' | 'add' | null
  const [text, setText] = useState('');
  const logRef = useRef(null);
  const inputRef = useRef(null);
  const stickToBottom = useRef(true);

  const group = conv.kind === 'group' ? store.groups.get(conv.groupId) : null;
  const subtitle = group ? group.members.join(', ') : store.users.get(conv.peer) ? 'online' : 'offline';

  // Follow new messages unless the user scrolled up to read older ones.
  useLayoutEffect(() => {
    const log = logRef.current;
    if (stickToBottom.current) log.scrollTop = log.scrollHeight;
  }, [conv.messages.length]);

  useEffect(() => inputRef.current?.focus(), []);

  function onScroll() {
    const log = logRef.current;
    stickToBottom.current = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  }

  function send() {
    if (text.trim() === '') return;
    store.send(conv.id, text);
    setText('');
    stickToBottom.current = true;
    inputRef.current?.focus();
  }

  return (
    <section className="chat">
      <header className="chathead">
        <button className="icon back" aria-label="Back to chats" onClick={() => store.setActive(null)}>
          ←
        </button>
        <div className="title">
          <strong>
            {store.isEncrypted(conv) && '🔒 '}
            {convTitle(store, conv)}
          </strong>
          <span className="sub">{subtitle}</span>
        </div>
        {group?.creator === store.me && (
          <button className="btn ghost small" onClick={() => setDialog('add')}>
            Add
          </button>
        )}
        <button className="icon" title="Encryption key" aria-label="Encryption key" onClick={() => setDialog('key')}>
          🔑
        </button>
      </header>

      <div className="log" ref={logRef} onScroll={onScroll} role="log">
        {conv.messages.map((m) => (
          <div key={m.id} className={`bubble${m.mine ? ' mine' : ''}`}>
            {group && !m.mine && <div className="who">{m.from}</div>}
            {/* Rendered as text, never HTML, so a message shows exactly as typed. dir=auto handles Arabic. */}
            <div className={`text${m.locked ? ' locked' : ''}`} dir="auto">
              {m.text}
            </div>
            <div className="foot">
              {time(m.ts)} {m.mine && STATUS_ICON[m.status]}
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
          placeholder={store.isEncrypted(conv) ? 'Encrypted message' : 'Message'}
          enterKeyHint="send"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // Enter sends; Shift+Enter starts a new line.
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
        />
        <button className="btn">Send</button>
      </form>

      {dialog === 'key' && <KeyDialog store={store} conv={conv} onClose={() => setDialog(null)} />}
      {dialog === 'add' && <AddMembersDialog store={store} group={group} onClose={() => setDialog(null)} />}
    </section>
  );
}
