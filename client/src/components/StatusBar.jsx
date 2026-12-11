// Who I am, whether I am connected, over which protocol. The protocol can be switched live
// (the store reconnects with the other transport and the hello replay fills any gap).

import { PROTOCOLS } from '../net/transport.js';

export default function StatusBar({ store, onLogout, onSwitchProtocol }) {
  const online = store.status === 'online';
  return (
    <header className="statusbar">
      <div className="me">
        <span className="avatar">{store.me[0].toUpperCase()}</span>
        <div>
          <strong>{store.me}</strong>
          <div className="status">
            <span className={`dot ${online ? 'on' : 'off'}`} />
            {online ? 'Connected' : 'Reconnecting…'}
          </div>
        </div>
      </div>
      <div className="controls">
        <select aria-label="Protocol" value={store.protocol} onChange={(e) => onSwitchProtocol(e.target.value)}>
          {Object.entries(PROTOCOLS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <button className="btn ghost small" onClick={onLogout}>
          Log out
        </button>
      </div>
    </header>
  );
}
