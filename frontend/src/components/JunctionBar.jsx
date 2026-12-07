import { useState } from "react";

export default function JunctionBar({ junctions, selectedId, onSelect, onCreate, busy }) {
  const [open, setOpen] = useState(false);
  const [id, setId] = useState("");
  const [name, setName] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    const ok = await onCreate({ junction_id: id.trim(), name: name.trim() || `Junction ${id.trim()}` });
    if (ok) {
      setOpen(false);
      setId("");
      setName("");
    }
  };

  return (
    <nav className="junction-bar" aria-label="Junctions">
      <div className="tabs">
        {junctions.map((j) => (
          <button
            key={j.junction_id}
            className={`tab ${j.junction_id === selectedId ? "active" : ""}`}
            onClick={() => onSelect(j.junction_id)}
          >
            {j.name}
            <span className={`dot dot-${j.mode.toLowerCase()}`} title={j.mode} />
          </button>
        ))}
        <button className="tab ghost" onClick={() => setOpen((o) => !o)}>
          {open ? "Cancel" : "New junction"}
        </button>
      </div>
      {open && (
        <form className="inline-form" onSubmit={submit}>
          <input placeholder="ID, e.g. B" value={id} onChange={(e) => setId(e.target.value)} pattern="[A-Za-z0-9_\-]{1,32}" required />
          <input placeholder="Name, e.g. Junction B" value={name} onChange={(e) => setName(e.target.value)} />
          <button className="primary" disabled={busy || !id.trim()}>
            Create junction
          </button>
        </form>
      )}
    </nav>
  );
}
