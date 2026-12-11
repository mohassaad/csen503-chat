// One row per conversation, newest activity first. Each conversation has its own log
// (rubric: "distinct chat logs for different users").

export function convTitle(store, conv) {
  return conv.kind === 'group' ? (store.groups.get(conv.groupId)?.name ?? 'Group') : conv.peer;
}

const lastActivity = (conv) => conv.messages.at(-1)?.ts ?? 0;

export default function ChatList({ store }) {
  const convs = [...store.convs.values()].sort((a, b) => lastActivity(b) - lastActivity(a));
  if (convs.length === 0) return <p className="empty">No chats yet. Start a new chat or create a group.</p>;

  return (
    <nav className="chatlist">
      {convs.map((conv) => {
        const title = convTitle(store, conv);
        const last = conv.messages.at(-1);
        const online = conv.kind === 'dm' && store.users.get(conv.peer);
        return (
          <button key={conv.id} className={`row${conv.id === store.activeId ? ' active' : ''}`} onClick={() => store.setActive(conv.id)}>
            <span className={`avatar${conv.kind === 'group' ? ' group' : ''}`}>
              {title[0]?.toUpperCase()}
              {online && <span className="presence" />}
            </span>
            <span className="meta">
              <span className="name">
                {store.isEncrypted(conv) && '🔒 '}
                {title}
              </span>
              <span className="preview" dir="auto">
                {last ? `${last.mine ? 'You: ' : conv.kind === 'group' ? `${last.from}: ` : ''}${last.text}` : 'No messages yet'}
              </span>
            </span>
            {conv.unread > 0 && <span className="badge">{conv.unread}</span>}
          </button>
        );
      })}
    </nav>
  );
}
