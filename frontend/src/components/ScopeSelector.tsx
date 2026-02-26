import { useState } from "react";
import { useProject } from "../contexts/ProjectContext";

const chipBase: React.CSSProperties = {
  padding: "0.35rem 0.75rem",
  borderRadius: "999px",
  border: "1px solid #ccc",
  cursor: "pointer",
  fontSize: "0.85rem",
  background: "#fff",
  color: "#333",
  whiteSpace: "nowrap",
};

const chipActive: React.CSSProperties = {
  ...chipBase,
  background: "#007bff",
  color: "#fff",
  borderColor: "#007bff",
};

interface Props {
  /** Show "All Papers" chip (Library & Query use it, Upload does not) */
  showAll?: boolean;
}

export default function ScopeSelector({ showAll = true }: Props) {
  const { projects, scope, setScope, handleCreateProject, handleDeleteProject } = useProject();
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    await handleCreateProject(newName.trim(), newDesc.trim());
    setNewName("");
    setNewDesc("");
    setCreating(false);
  };

  return (
    <div style={{ marginBottom: "1rem" }}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", alignItems: "center" }}>
        {showAll && (
          <button
            onClick={() => setScope("all")}
            style={scope === "all" ? chipActive : chipBase}
          >
            All Papers
          </button>
        )}
        <button
          onClick={() => setScope("core")}
          style={scope === "core" ? chipActive : chipBase}
        >
          Core Library
        </button>
        {projects.map((p) => (
          <button
            key={p.name}
            onClick={() => setScope(p.name)}
            style={scope === p.name ? chipActive : chipBase}
          >
            {p.name}
            <span
              onClick={(e) => { e.stopPropagation(); handleDeleteProject(p.name); }}
              style={{ marginLeft: "0.4rem", opacity: 0.7, fontWeight: "bold" }}
              title={`Delete ${p.name}`}
            >
              x
            </span>
          </button>
        ))}
        {!creating && (
          <button onClick={() => setCreating(true)} style={{ ...chipBase, borderStyle: "dashed" }}>
            + New
          </button>
        )}
      </div>
      {creating && (
        <form onSubmit={handleCreate} style={{ display: "flex", gap: "0.4rem", marginTop: "0.5rem", alignItems: "center" }}>
          <input
            type="text"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Project name"
            style={{ padding: "0.3rem 0.5rem", fontSize: "0.85rem" }}
            autoFocus
          />
          <input
            type="text"
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
            placeholder="Description (optional)"
            style={{ padding: "0.3rem 0.5rem", fontSize: "0.85rem" }}
          />
          <button type="submit" style={{ padding: "0.3rem 0.6rem", fontSize: "0.85rem" }}>Create</button>
          <button type="button" onClick={() => { setCreating(false); setNewName(""); setNewDesc(""); }} style={{ padding: "0.3rem 0.6rem", fontSize: "0.85rem" }}>Cancel</button>
        </form>
      )}
    </div>
  );
}
