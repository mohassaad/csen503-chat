// The main screen: conversation list on the left, open chat on the right.
// On a phone only one of the two is visible at a time (see .show-chat in styles.css).

import { useEffect, useRef, useState } from 'react';
import { ChatStore } from '../state/chatStore.js';
import { useChat } from '../state/useChat.js';
import StatusBar from './StatusBar.jsx';
import ChatList from './ChatList.jsx';
import ChatView from './ChatView.jsx';
import NewChatDialog from './NewChatDialog.jsx';
import NewGroupDialog from './NewGroupDialog.jsx';

export default function ChatScreen({ session, onLogout, onSwitchProtocol }) {
  const [store] = useState(() => new ChatStore(session));
  const [dialog, setDialog] = useState(null); // 'chat' | 'group' | null
  useChat(store);

  const logoutRef = useRef(onLogout);
  logoutRef.current = onLogout;

  // Connect when the screen appears, disconnect when it goes away (logout or protocol switch).
  useEffect(() => {
    const off = store.on('unauthorized', () => logoutRef.current());
    store.start();
    return () => {
      off();
      store.stop();
    };
  }, [store]);

  return (
    <div className={`app${store.activeId ? ' show-chat' : ''}`}>
      <aside className="sidebar">
        <div className="brand">
          <img src="/zajel-icon.png" alt="" />
          Zajel
        </div>
        <StatusBar store={store} onLogout={onLogout} onSwitchProtocol={onSwitchProtocol} />
        <div className="actions">
          <button className="btn" onClick={() => setDialog('chat')}>New chat</button>
          <button className="btn ghost" onClick={() => setDialog('group')}>New group</button>
        </div>
        <ChatList store={store} />
      </aside>

      {store.activeId ? <ChatView key={store.activeId} store={store} conv={store.convs.get(store.activeId)} /> : (
        <div className="placeholder">
          <div className="logo">
            <img src="/zajel-icon.png" alt="" />
            <span>Zajel</span>
          </div>
          Pick a chat or start a new one.
        </div>
      )}

      {store.notice && (
        <div className="toast" role="alert" onClick={() => store.dismissNotice()}>
          {store.notice} <span className="hint">(tap to close)</span>
        </div>
      )}

      {dialog === 'chat' && <NewChatDialog store={store} onClose={() => setDialog(null)} />}
      {dialog === 'group' && <NewGroupDialog store={store} onClose={() => setDialog(null)} />}
    </div>
  );
}
