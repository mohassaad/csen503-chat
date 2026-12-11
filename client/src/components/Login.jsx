// Log in or register, and pick the messaging protocol for this phone.

import { useState } from 'react';
import { login, register } from '../net/api.js';
import { PROTOCOLS } from '../net/transport.js';

export default function Login({ onLogin }) {
  const [mode, setMode] = useState('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [protocol, setProtocol] = useState(() => new URLSearchParams(location.search).get('protocol') ?? 'ws');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const { token } = await (mode === 'login' ? login : register)(username.trim(), password);
      onLogin({ username: username.trim(), token, protocol });
    } catch (err) {
      setError(err.message === 'Failed to fetch' ? 'Cannot reach the server.' : err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <form onSubmit={submit} className="card">
        <h1 className="logo">
          <img src="/zajel-icon.png" alt="" />
          <span>Zajel</span>
        </h1>
        <p className="tagline">Real-time chat on your local network</p>
        <div className="tabs" role="tablist">
          {['login', 'register'].map((m) => (
            <button key={m} type="button" role="tab" aria-selected={mode === m} className={mode === m ? 'tab active' : 'tab'} onClick={() => setMode(m)}>
              {m === 'login' ? 'Log in' : 'Register'}
            </button>
          ))}
        </div>

        <label>
          Username
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoCapitalize="none" required minLength={2} maxLength={24} />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} required minLength={4} />
        </label>

        <fieldset className="protocols">
          <legend>Messaging protocol</legend>
          {Object.entries(PROTOCOLS).map(([value, label]) => (
            <label key={value} className="radio">
              <input type="radio" name="protocol" value={value} checked={protocol === value} onChange={() => setProtocol(value)} />
              {label}
            </label>
          ))}
        </fieldset>

        {error && <p className="error">{error}</p>}
        <button className="btn" disabled={busy}>
          {busy ? 'Please wait…' : mode === 'login' ? 'Log in' : 'Create account'}
        </button>
      </form>
    </main>
  );
}
