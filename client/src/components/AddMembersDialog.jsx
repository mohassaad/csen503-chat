// group.add{cid,chat,members}: any member may add (B8). New members get the whole history (B9).
import { useState } from 'react';
import Modal from './Modal.jsx';
import MembersInput from './MembersInput.jsx';

export default function AddMembersDialog({ store, chat, onClose }) {
  const [members, setMembers] = useState([]);
  const info = store.chats.get(chat);

  return (
    <Modal title={`Add to ${info.name}`} onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (members.length === 0) return;
          store.addMembers(chat, members);
          onClose();
        }}
      >
        <MembersInput value={members} onChange={setMembers} suggestions={store.knownUsers()} exclude={info.members} autoFocus />
        <p className="hint">Members now: {info.members.join(', ')}</p>
        <div className="buttons">
          <button type="button" className="btn ghost" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" disabled={members.length === 0}>
            Add
          </button>
        </div>
      </form>
    </Modal>
  );
}
