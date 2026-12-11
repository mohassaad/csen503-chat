// Start a one-to-one chat with any registered user, online or not
// (offline users get the messages when they reconnect).

import Modal from './Modal.jsx';

export default function NewChatDialog({ store, onClose }) {
  const others = [...store.users].filter(([name]) => name !== store.me).sort(([a, aOn], [b, bOn]) => bOn - aOn || a.localeCompare(b));

  return (
    <Modal title="New chat" onClose={onClose}>
      {others.length === 0 && <p className="hint">Nobody else has registered yet.</p>}
      <div className="picklist">
        {others.map(([name, online]) => (
          <button
            key={name}
            className="pick"
            onClick={() => {
              store.openDm(name);
              onClose();
            }}
          >
            <span className={`dot ${online ? 'on' : 'off'}`} />
            {name}
            <span className="hint">{online ? 'online' : 'offline'}</span>
          </button>
        ))}
      </div>
      <div className="buttons">
        <button className="btn ghost" onClick={onClose}>
          Close
        </button>
      </div>
    </Modal>
  );
}
