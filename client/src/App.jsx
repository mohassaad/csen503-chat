// Top level: the login screen, or the chat once we hold a token.
import { useState } from 'react';
import Login from './components/Login.jsx';
import Main from './components/Main.jsx';
import { loadSession, saveSession } from './state/session.js';
import { getProtocol, setProtocol } from './net/connection.js';

export default function App() {
  const [session, setSession] = useState(loadSession);
  const [protocol, setProto] = useState(getProtocol);
  const [notice, setNotice] = useState('');
  const [lastUser, setLastUser] = useState('');
  const [switched, setSwitched] = useState(false);

  const update = (next) => {
    saveSession(next);
    setSession(next);
  };

  if (!session) {
    return (
      <Login
        notice={notice}
        lastUser={lastUser}
        onLogin={(s) => {
          setNotice('');
          update(s);
        }}
      />
    );
  }

  return (
    <Main
      // A new key builds a new store and transport, so a protocol switch reconnects cleanly.
      key={`${session.user}|${protocol}`}
      session={session}
      startInSettings={switched}
      onProtocol={(p) => {
        setProtocol(p);
        setSwitched(true);
        setProto(p);
      }}
      onLogout={() => {
        setLastUser(session.user);
        setSwitched(false);
        update(null);
      }}
      onExpired={() => {
        // The server does not know the token (for example it restarted, B12). The outbox and cache stay.
        setLastUser(session.user);
        setNotice('Your session ended. Log in again; unsent messages are kept.');
        setSwitched(false);
        update(null);
      }}
    />
  );
}
