// Top level: the login screen, or the chat once we hold a token.
// The session (username, token, protocol) is kept in localStorage so a reload or a phone that
// slept rejoins with no typing.

import { useState } from 'react';
import Login from './components/Login.jsx';
import ChatScreen from './components/ChatScreen.jsx';

const SESSION_KEY = 'csen503:session';

function loadSession() {
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY));
  } catch {
    return null;
  }
}

function saveSession(session) {
  try {
    if (session) localStorage.setItem(SESSION_KEY, JSON.stringify(session));
    else localStorage.removeItem(SESSION_KEY);
  } catch {
    /* storage blocked: the session just will not survive a reload */
  }
}

export default function App() {
  const [session, setSession] = useState(loadSession);

  const update = (next) => {
    saveSession(next);
    setSession(next);
  };

  if (!session) return <Login onLogin={update} />;
  return (
    <ChatScreen
      // A new key builds a new store and transport, so switching protocol reconnects cleanly.
      key={`${session.username}|${session.protocol}`}
      session={session}
      onLogout={() => update(null)}
      onSwitchProtocol={(protocol) => update({ ...session, protocol })}
    />
  );
}
