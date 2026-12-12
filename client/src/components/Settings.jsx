// Settings page: protocol switch (C6, saved in localStorage.protocol), connection details, log out.
import { useState } from 'react';
import { PROTOCOLS, getProtocol, usingDevTransport } from '../net/connection.js';

export default function Settings({ store, onBack, onProtocol, onLogout }) {
  const [protocol, setProtocol] = useState(getProtocol());
  return (
    <section className="chat settings">
      <header className="chathead">
        <button className="icon back always" aria-label="Back" onClick={onBack}>
          ←
        </button>
        <div className="title">
          <strong>Settings</strong>
        </div>
      </header>
      <div className="page">
        <fieldset className="card">
          <legend>Messaging protocol</legend>
          {Object.entries(PROTOCOLS).map(([value, label]) => (
            <label key={value} className="radio">
              <input
                type="radio"
                name="protocol"
                value={value}
                checked={protocol === value}
                onChange={() => {
                  setProtocol(value);
                  onProtocol(value);
                }}
              />
              {label}
              {value === 'ws' && <span className="hint"> (default)</span>}
            </label>
          ))}
          <p className="hint">Switching reconnects at once; nothing is lost, the phone asks for everything after its last seq.</p>
        </fieldset>

        <div className="card">
          <h4>Connection</h4>
          <dl>
            <dt>User</dt>
            <dd>{store.me}</dd>
            <dt>Status</dt>
            <dd>{store.status}</dd>
            <dt>Last seq (cursor)</dt>
            <dd>{store.lastSeq}</dd>
            <dt>Waiting in outbox</dt>
            <dd>{store.outboxSize()}</dd>
            <dt>Transport</dt>
            <dd>{usingDevTransport ? 'stand-in (transport.js not merged yet)' : 'transport.js'}</dd>
          </dl>
        </div>

        <div className="card">
          <h4>This phone</h4>
          <p className="hint">Messages are cached here so a reload only asks for new ones. Clearing makes the phone ask for the whole history again, like a new device.</p>
          <div className="buttons start">
            <button
              className="btn ghost"
              onClick={() => {
                store.resetCache();
                location.reload();
              }}
            >
              Clear cache and reload
            </button>
            <button className="btn danger" onClick={onLogout}>
              Log out
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
