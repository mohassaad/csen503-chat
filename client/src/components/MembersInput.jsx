// Usernames typed as chips (Enter, comma or space adds one), with people I already chat with as
// suggestions. The contract has no user directory, so names are typed; the server refuses unknown ones.
import { useState } from 'react';
import { USERNAME_RE } from '../net/api.js';

export default function MembersInput({ value, onChange, suggestions = [], exclude = [], autoFocus }) {
  const [draft, setDraft] = useState('');
  const taken = new Set([...value, ...exclude].map((n) => n.toLowerCase()));
  const valid = USERNAME_RE.test(draft.trim());

  function add(name) {
    const n = name.trim().toLowerCase();
    if (USERNAME_RE.test(n) && !taken.has(n)) onChange([...value, n]);
    setDraft('');
  }

  const offers = suggestions.filter((n) => !taken.has(n.toLowerCase()) && n.includes(draft.trim().toLowerCase()));

  return (
    <div className="members">
      <div className="chips">
        {value.map((n) => (
          <button type="button" key={n} className="chip" onClick={() => onChange(value.filter((x) => x !== n))} aria-label={`Remove ${n}`}>
            {n} ✕
          </button>
        ))}
        <input
          value={draft}
          placeholder={value.length ? 'Add another username' : 'Username'}
          autoCapitalize="none"
          autoCorrect="off"
          autoFocus={autoFocus}
          onChange={(e) => {
            const v = e.target.value;
            if (/[,\s]$/.test(v)) add(v.slice(0, -1));
            else setDraft(v);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && draft.trim()) {
              e.preventDefault();
              add(draft);
            } else if (e.key === 'Backspace' && !draft && value.length) onChange(value.slice(0, -1));
          }}
          onBlur={() => valid && add(draft)}
        />
      </div>
      {draft.trim() && !valid && <p className="hint">3 to 20 letters, digits or _.</p>}
      {offers.length > 0 && (
        <div className="suggest">
          {offers.slice(0, 8).map((n) => (
            <button type="button" key={n} className="chip ghost" onClick={() => add(n)}>
              + {n}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
