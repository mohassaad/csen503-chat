// One row per chat, newest activity first. Each chat has its own log.
export default function ChatList({ store, active, onOpen }) {
  const chats = store.chatList();
  return (
    <nav className="chatlist">
      {store.pendingGroups.map((g) => (
        <div key={g.cid} className="row pending">
          <span className="avatar group">{g.name[0]?.toUpperCase()}</span>
          <span className="meta">
            <span className="name">{g.name}</span>
            <span className="preview">🕓 creating group…</span>
          </span>
        </div>
      ))}
      {chats.length === 0 && store.pendingGroups.length === 0 && <p className="empty">No chats yet. Start a new chat or create a group.</p>}
      {chats.map((c) => {
        const last = store.lastMessage(c.chat);
        const unread = store.unread.get(c.chat) ?? 0;
        return (
          <button key={c.chat} className={`row${c.chat === active ? ' active' : ''}`} onClick={() => onOpen(c.chat)}>
            <span className={`avatar${c.kind === 'group' ? ' group' : ''}`}>{c.name[0]?.toUpperCase()}</span>
            <span className="meta">
              <span className="name">
                {store.hasKey(c.chat) && '🔒 '}
                {c.name}
              </span>
              <span className={`preview${last?.locked ? ' locked' : ''}`} dir="auto">
                {last ? `${last.mine ? 'You: ' : c.kind === 'group' ? `${last.from}: ` : ''}${last.text}` : 'No messages yet'}
              </span>
            </span>
            {unread > 0 && <span className="badge">{unread}</span>}
          </button>
        );
      })}
    </nav>
  );
}
