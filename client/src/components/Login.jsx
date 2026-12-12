// Register or log in (B1, B11). Register creates the account, then logs in to get the token (B12).
import { useState } from 'react';
import { checkCredentials, login, register } from '../net/api.js';

export default function Login({ onLogin, notice, lastUser = '' }) {
  const [mode, setMode] = useState('login');
  const [user, setUser] = useState(lastUser);
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    const name = user.trim();
    const problem = checkCredentials(name, password);
    if (problem) return setError(problem);
    setError('');
    setBusy(true);
    try {
      if (mode === 'register') await register(name, password);
      const res = await login(name, password);
      onLogin({ user: res.user ?? name, token: res.token });
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <form onSubmit={submit} className="card" noValidate>
        <h1 className="logo">
          <img src="/zajel-icon.svg" alt="" />
          <span>CSEN 503 Chat</span>
        </h1>
        <p className="tagline">Real-time chat on your local network</p>
        <div className="tabs" role="tablist">
          {['login', 'register'].map((m) => (
            <button key={m} type="button" role="tab" aria-selected={mode === m} className={mode === m ? 'tab active' : 'tab'} onClick={() => setMode(m)}>
              {m === 'login' ? 'Log in' : 'Register'}
            </button>
          ))}
        </div>
        {notice && <p className="notice">{notice}</p>}
        <label>
          Username
          <input value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" autoCapitalize="none" autoCorrect="off" maxLength={20} />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />
        </label>
        {mode === 'register' && <p className="hint">Username: 3 to 20 letters, digits or _ (not case-sensitive). Password: at least 6 characters.</p>}
        {error && <p className="error">{error}</p>}
        <button className="btn" disabled={busy}>
          {busy ? 'Please wait…' : mode === 'login' ? 'Log in' : 'Create account'}
        </button>
      </form>
    </main>
  );
}
