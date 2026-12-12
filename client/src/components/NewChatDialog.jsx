// Start a direct chat (B7: id dm:<a>|<b>). It exists on the server from the first message.
import { useState } from 'react';
import Modal from './Modal.jsx';
import { USERNAME_RE } from '../net/api.js';

export default function NewChatDialog({ store, onClose }) {
  const [name, setName] = useState('');
  const n = name.trim().toLowerCase();
  const valid = USERNAME_RE.test(n) && n !== store.me.toLowerCase();
  const open = (peer) => {
    store.openDm(peer);
    onClose();
  };
  const known = store.knownUsers();

  return (
    <Modal title="New chat" onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (valid) open(n);
        }}
      >
        <input placeholder="Username" value={name} autoCapitalize="none" autoCorrect="off" autoFocus onChange={(e) => setName(e.target.value)} />
        {name && !valid && <p className="hint">3 to 20 letters, digits or _, and not yourself.</p>}
        {known.length > 0 && (
          <div className="suggest">
            {known.map((u) => (
              <button type="button" key={u} className="chip ghost" onClick={() => open(u)}>
                {u}
              </button>
            ))}
          </div>
        )}
        <div className="buttons">
          <button type="button" className="btn ghost" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" disabled={!valid}>
            Open chat
          </button>
        </div>
      </form>
    </Modal>
  );
}
