// The main screen: chat list on the left, the open chat (or settings) on the right.
// On a phone only one of the two is visible at a time (.show-chat in styles.css).
import { useEffect, useRef, useState } from 'react';
import { ChatStore } from '../state/chatStore.js';
import { useStore } from '../state/useStore.js';
import StatusBar from './StatusBar.jsx';
import ChatList from './ChatList.jsx';
import ChatView from './ChatView.jsx';
import Settings from './Settings.jsx';
import NewChatDialog from './NewChatDialog.jsx';
import NewGroupDialog from './NewGroupDialog.jsx';

export default function Main({ session, onLogout, onExpired, onProtocol, startInSettings }) {
  const [store] = useState(() => new ChatStore(session));
  const [dialog, setDialog] = useState(null); // 'chat' | 'group' | null
  const [settings, setSettings] = useState(startInSettings);
  useStore(store);

  const expiredRef = useRef(onExpired);
  expiredRef.current = onExpired;

  // Connect when the screen appears; disconnect when it goes away (logout or protocol switch).
  useEffect(() => {
    const off = store.onUnauthorized(() => expiredRef.current());
    store.start();
    return () => {
      off();
      store.stop();
    };
  }, [store]);

  // Expose the store for debugging and the end-to-end checks.
  useEffect(() => {
    window.__chat = store;
  }, [store]);

  const showRight = settings || store.activeChat;

  return (
    <div className={`app${showRight ? ' show-chat' : ''}`}>
      <aside className="sidebar">
        <StatusBar store={store} onSettings={() => setSettings(true)} />
        <div className="actions">
          <button className="btn" onClick={() => setDialog('chat')}>
            New chat
          </button>
          <button className="btn ghost" onClick={() => setDialog('group')}>
            New group
          </button>
        </div>
        <ChatList
          store={store}
          active={settings ? null : store.activeChat}
          onOpen={(c) => {
            setSettings(false); // opening a chat closes settings
            store.openChat(c);
          }}
        />
      </aside>

      {settings ? (
        <Settings store={store} onBack={() => setSettings(false)} onProtocol={onProtocol} onLogout={onLogout} />
      ) : store.activeChat && store.chats.has(store.activeChat) ? (
        <ChatView key={store.activeChat} store={store} chat={store.activeChat} />
      ) : (
        <div className="placeholder">
          <div className="logo">
            <img src="/zajel-icon.svg" alt="" />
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
