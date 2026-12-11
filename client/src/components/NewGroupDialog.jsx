// Create a group. The creator picks the members (decision B8: only the creator can add more later).

import { useState } from 'react';
import Modal from './Modal.jsx';
import MemberPicker from './MemberPicker.jsx';

export default function NewGroupDialog({ store, onClose }) {
  const [name, setName] = useState('');
  const [members, setMembers] = useState([]);
  const others = [...store.users.keys()].filter((n) => n !== store.me).sort();
  const valid = name.trim() !== '' && members.length > 0;

  return (
    <Modal title="New group" onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!valid) return;
          store.createGroup(name.trim(), members);
          onClose();
        }}
      >
        <input placeholder="Group name" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} autoFocus />
        <MemberPicker names={others} selected={members} onChange={setMembers} />
        <div className="buttons">
          <button type="button" className="btn ghost" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" disabled={!valid}>
            Create
          </button>
        </div>
      </form>
    </Modal>
  );
}
