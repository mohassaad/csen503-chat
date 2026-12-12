// Turn end-to-end encryption on or off for one chat by typing its shared passphrase (C2).
import { useState } from 'react';
import Modal from './Modal.jsx';

export default function PassphraseDialog({ store, chat, onClose }) {
  const [passphrase, setPassphrase] = useState('');
  const [busy, setBusy] = useState(false);
  const on = store.hasKey(chat);

  async function apply(value) {
    setBusy(true);
    await store.setPassphrase(chat, value);
    onClose();
  }

  return (
    <Modal title="End-to-end encryption" onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (passphrase) apply(passphrase);
        }}
      >
        <p className="hint">
          Everyone in this chat types the same passphrase on their own phone; agree on it in person. It stays in this phone's memory only (typed
          again after a reload) and the server only sees ciphertext (TweetNaCl secretbox, XSalsa20-Poly1305).
        </p>
        <p>
          This chat: <strong>{on ? 'encrypted' : 'not encrypted'}</strong>
        </p>
        <input type="password" placeholder="Shared passphrase" value={passphrase} autoComplete="off" autoFocus onChange={(e) => setPassphrase(e.target.value)} />
        <div className="buttons">
          {on && (
            <button type="button" className="btn ghost" disabled={busy} onClick={() => apply(null)}>
              Turn off
            </button>
          )}
          <button className="btn" disabled={!passphrase || busy}>
            {busy ? 'Working…' : on ? 'Change passphrase' : 'Encrypt chat'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
