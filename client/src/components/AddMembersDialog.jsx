// Add people to a group. Only shown to the group's creator; the server enforces it too.
// New members receive the group's full history (decision B9).

import { useState } from 'react';
import Modal from './Modal.jsx';
import MemberPicker from './MemberPicker.jsx';

export default function AddMembersDialog({ store, group, onClose }) {
  const [members, setMembers] = useState([]);
  const candidates = [...store.users.keys()].filter((n) => !group.members.includes(n)).sort();

  return (
    <Modal title={`Add to ${group.name}`} onClose={onClose}>
      <MemberPicker names={candidates} selected={members} onChange={setMembers} />
      <div className="buttons">
        <button className="btn ghost" onClick={onClose}>
          Cancel
        </button>
        <button
          className="btn"
          disabled={members.length === 0}
          onClick={() => {
            store.addMembers(group.id, members);
            onClose();
          }}
        >
          Add
        </button>
      </div>
    </Modal>
  );
}
