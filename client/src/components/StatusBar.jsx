// Who I am and whether the phone is connected, syncing or offline, over which protocol.
import { PROTOCOLS, getProtocol } from '../net/connection.js';

const LABEL = { online: 'Connected', syncing: 'Syncing…', connecting: 'Offline, reconnecting…' };

export default function StatusBar({ store, onSettings }) {
  const waiting = store.outboxSize();
  return (
    <header className="statusbar">
      <span className="avatar">{store.me[0]?.toUpperCase()}</span>
      <div className="me">
        <strong>{store.me}</strong>
        <div className="status" role="status">
          <span className={`dot ${store.status}`} />
          {LABEL[store.status]} · {PROTOCOLS[getProtocol()]}
          {waiting > 0 && ` · ${waiting} waiting`}
        </div>
      </div>
      <button className="icon" title="Settings" aria-label="Settings" onClick={onSettings}>
        ⚙️
      </button>
    </header>
  );
}
