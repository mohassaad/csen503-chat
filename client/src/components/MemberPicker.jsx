// Checkbox list of users, shared by the new-group and add-members dialogs.

export default function MemberPicker({ names, selected, onChange }) {
  if (names.length === 0) return <p className="hint">No other users to pick.</p>;
  const toggle = (name) => onChange(selected.includes(name) ? selected.filter((n) => n !== name) : [...selected, name]);
  return (
    <div className="picklist">
      {names.map((name) => (
        <label key={name} className="pick check">
          <input type="checkbox" checked={selected.includes(name)} onChange={() => toggle(name)} />
          {name}
        </label>
      ))}
    </div>
  );
}
