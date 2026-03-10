import { useState } from "react";
import { useProject } from "../contexts/ProjectContext";
import useIsMobile from "../hooks/useIsMobile";


export default function ScopeSelector({ hideCore = false }: { hideCore?: boolean }) {
  const { projects, scope, setScope, handleCreateProject, handleDeleteProject } = useProject();
  const isMobile = useIsMobile();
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
    <div className="scope-bar">
      <div className="scope-chips">
        {!hideCore && (
          <button
            onClick={() => setScope("core")}
            className={`chip${scope === "core" ? " active" : ""}`}
          >
            Core Library
          </button>
        )}
        {projects.map((p) => (
          <button
            key={p.name}
            onClick={() => setScope(p.name)}
            className={`chip${scope === p.name ? " active" : ""}`}
          >
            {p.name}
            {!isMobile && (
              <span
                className="chip-delete"
                onClick={(e) => { e.stopPropagation(); handleDeleteProject(p.name); }}
                title={`Delete ${p.name}`}
              >
                x
              </span>
            )}
          </button>
        ))}
        {!creating && !isMobile && (
          <button onClick={() => setCreating(true)} className="chip chip-new">
            + New
          </button>
        )}
      </div>
      {creating && !isMobile && (
        <form onSubmit={handleCreate} className="scope-create-form">
          <input
            type="text"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Project name"
            autoFocus
          />
          <input
            type="text"
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
            placeholder="Description (optional)"
          />
          <button type="submit" className="btn btn-primary">Create</button>
          <button type="button" className="btn btn-secondary" onClick={() => { setCreating(false); setNewName(""); setNewDesc(""); }}>Cancel</button>
        </form>
      )}
    </div>
  );
}
