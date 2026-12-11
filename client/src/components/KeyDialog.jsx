// Turn end-to-end encryption on or off for one chat by setting its shared passphrase.

import { useState } from 'react';
import Modal from './Modal.jsx';

export default function KeyDialog({ store, conv, onClose }) {
  const [passphrase, setPassphrase] = useState('');
  const on = store.isEncrypted(conv);

  return (
    <Modal title="End-to-end encryption" onClose={onClose}>
      <p className="hint">
        Everyone in this chat types the same passphrase on their own phone; agree on it in person. It never leaves this phone: the
        server only sees ciphertext (XSalsa20-Poly1305, TweetNaCl).
      </p>
      <p>
        Status: <strong>{on ? 'encrypted' : 'not encrypted'}</strong>
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!passphrase) return;
          store.setKey(conv.id, passphrase);
          onClose();
        }}
      >
        <input type="password" placeholder="Shared passphrase" value={passphrase} autoComplete="off" onChange={(e) => setPassphrase(e.target.value)} autoFocus />
        <div className="buttons">
          {on && (
            <button
              type="button"
              className="btn ghost"
              onClick={() => {
                store.setKey(conv.id, null);
                onClose();
              }}
            >
              Turn off
            </button>
          )}
          <button className="btn" disabled={!passphrase}>
            {on ? 'Change key' : 'Encrypt chat'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
