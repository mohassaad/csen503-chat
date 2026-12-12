// Create a group: group.create{cid,name,members}. The creator is added by the server (B8).
// The group opens when the server's `group` frame arrives with its id (g:<n>).
import { useState } from 'react';
import Modal from './Modal.jsx';
import MembersInput from './MembersInput.jsx';

export default function NewGroupDialog({ store, onClose }) {
  const [name, setName] = useState('');
  const [members, setMembers] = useState([]);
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
        <MembersInput value={members} onChange={setMembers} suggestions={store.knownUsers()} exclude={[store.me]} />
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
