import { useState, useEffect } from "react";
import { listProjects, createProject, type Project } from "../api";
import PaperList from "../components/PaperList";

export default function LibraryPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProject, setSelectedProject] = useState<string | undefined>();
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");

  useEffect(() => {
    listProjects().then(setProjects);
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    await createProject(newName, newDesc);
    setNewName("");
    setNewDesc("");
    setProjects(await listProjects());
  };

  return (
    <div style={{ display: "flex", gap: "2rem" }}>
      <div style={{ width: "250px", flexShrink: 0 }}>
        <h2>Projects</h2>
        <ul style={{ listStyle: "none", padding: 0 }}>
          <li>
            <button
              onClick={() => setSelectedProject(undefined)}
              style={{ fontWeight: !selectedProject ? "bold" : "normal", background: "none", border: "none", cursor: "pointer", padding: "0.3rem 0" }}
            >
              All Papers
            </button>
          </li>
          {projects.map((p) => (
            <li key={p.name}>
              <button
                onClick={() => setSelectedProject(p.name)}
                style={{ fontWeight: selectedProject === p.name ? "bold" : "normal", background: "none", border: "none", cursor: "pointer", padding: "0.3rem 0" }}
              >
                {p.name}
              </button>
            </li>
          ))}
        </ul>
        <form onSubmit={handleCreate} style={{ marginTop: "1rem" }}>
          <input type="text" value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New project" style={{ width: "100%", padding: "0.3rem", marginBottom: "0.3rem" }} />
          <input type="text" value={newDesc} onChange={(e) => setNewDesc(e.target.value)} placeholder="Description" style={{ width: "100%", padding: "0.3rem", marginBottom: "0.3rem" }} />
          <button type="submit" style={{ padding: "0.3rem 0.6rem" }}>Create</button>
        </form>
      </div>
      <div style={{ flex: 1 }}>
        <h2>{selectedProject ? `Project: ${selectedProject}` : "All Papers"}</h2>
        <PaperList project={selectedProject} />
      </div>
    </div>
  );
}
