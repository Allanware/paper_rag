import { useState, useEffect, useCallback } from "react";
import { useAuth } from "../contexts/AuthContext";
import { useProject } from "../contexts/ProjectContext";
import useIsMobile from "../hooks/useIsMobile";
import * as api from "../api";
import ProjectGraph from "../components/ProjectGraph";
import ProjectDetailPanel from "../components/ProjectDetailPanel";
import { type NodeColor } from "../components/projectColors";

interface Member {
  id: number;
  username: string;
  is_admin: boolean;
  is_creator: boolean;
  added_at: string;
}

interface UserInfo {
  id: number;
  username: string;
}

interface ProjectWithMembers {
  name: string;
  description: string;
  created_date: string;
  members: Member[];
  isCreator: boolean;
}

export default function ProjectsPage() {
  const { user } = useAuth();
  const isMobile = useIsMobile();
  const { projects, refreshProjects } = useProject();
  const [projectData, setProjectData] = useState<ProjectWithMembers[]>([]);
  const [allUsers, setAllUsers] = useState<UserInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const colorKey = `projectColorMap:${user?.username ?? ""}`;

  const [colorMap, setColorMap] = useState<Record<string, NodeColor>>(() => {
    try {
      const saved = localStorage.getItem(colorKey);
      return saved ? JSON.parse(saved) : {};
    } catch {
      return {};
    }
  });

  const persistColors = useCallback((map: Record<string, NodeColor>) => {
    localStorage.setItem(colorKey, JSON.stringify(map));
  }, [colorKey]);

  const handleColorChange = useCallback((project: string, color: NodeColor) => {
    setColorMap((prev) => {
      const next = { ...prev, [project]: color };
      persistColors(next);
      return next;
    });
  }, [persistColors]);

  const removeProjectColor = useCallback((project: string) => {
    setColorMap((prev) => {
      const { [project]: _, ...rest } = prev;
      persistColors(rest);
      return rest;
    });
  }, [persistColors]);

  // New project form
  const [creating, setCreating] = useState(false);
  const [newProjName, setNewProjName] = useState("");
  const [newProjDesc, setNewProjDesc] = useState("");

  useEffect(() => {
    loadAll();
  }, [projects]);

  useEffect(() => {
    api.listUsers().then(setAllUsers).catch(() => {});
  }, []);

  const loadAll = async () => {
    setLoading(true);
    try {
      const results: ProjectWithMembers[] = [];
      for (const p of projects) {
        const members: Member[] = await api.listMembers(p.name);
        const isCreator = members.some(m => m.id === user?.id && m.is_creator);
        results.push({ ...p, members, isCreator });
      }
      setProjectData(results);
      if (!selectedNodeId && results.length > 0) {
        setSelectedNodeId(`project:${results[0].name}`);
      }
      // Prune colors for projects user is no longer in
      const currentNames = new Set(results.map((r) => r.name));
      setColorMap((prev) => {
        const pruned = Object.fromEntries(
          Object.entries(prev).filter(([k]) => currentNames.has(k))
        );
        if (Object.keys(pruned).length !== Object.keys(prev).length) {
          persistColors(pruned);
        }
        return pruned;
      });
    } catch {
      setError("Failed to load project data");
    } finally {
      setLoading(false);
    }
  };

  const handleAddMember = async (projectName: string, username: string) => {
    setError("");
    try {
      await api.addMember(projectName, username);
      await loadAll();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to add member");
    }
  };

  const handleRemoveMember = async (projectName: string, userId: number, newCreatorId?: number) => {
    setError("");
    try {
      const result = await api.removeMember(projectName, userId, newCreatorId);
      if (result.project_deleted) {
        removeProjectColor(projectName);
        setSelectedNodeId(null);
        refreshProjects();
        return;
      }
      await loadAll();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to remove member");
    }
  };

  const handleTransferCreator = async (projectName: string, newCreatorId: number) => {
    setError("");
    try {
      const result = await api.transferCreator(projectName, newCreatorId);
      if (result.caller_removed) {
        setSelectedNodeId(null);
        refreshProjects();
        return;
      }
      await loadAll();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to transfer creator");
    }
  };

  const handleDeleteProject = async (name: string) => {
    if (!confirm(`Delete project "${name}"? This cannot be undone.`)) return;
    setError("");
    try {
      await api.deleteProject(name);
      removeProjectColor(name);
      setSelectedNodeId(null);
      refreshProjects();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to delete project");
    }
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProjName.trim()) return;
    setError("");
    try {
      await api.createProject(newProjName.trim(), newProjDesc.trim());
      setNewProjName("");
      setNewProjDesc("");
      setCreating(false);
      refreshProjects();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to create project");
    }
  };

  if (!user) return null;

  return (
    <div className="projects-page">
      <div className="projects-header">
        <h2>Projects</h2>
        {!creating && !isMobile && (
          <button className="btn btn-primary" onClick={() => setCreating(true)}>+ New project</button>
        )}
      </div>

      {creating && !isMobile && (
        <form onSubmit={handleCreateProject} className="project-create-form">
          <input
            type="text"
            value={newProjName}
            onChange={e => setNewProjName(e.target.value)}
            placeholder="Project name"
            autoFocus
          />
          <input
            type="text"
            value={newProjDesc}
            onChange={e => setNewProjDesc(e.target.value)}
            placeholder="Description (optional)"
          />
          <button type="submit" className="btn btn-primary">Create</button>
          <button type="button" className="btn btn-secondary" onClick={() => { setCreating(false); setNewProjName(""); setNewProjDesc(""); }}>Cancel</button>
        </form>
      )}

      {error && <div className="status-banner error">{error}</div>}

      {loading ? (
        <p className="projects-empty">Loading...</p>
      ) : (
        <div className="projects-layout">
          <ProjectGraph
            projects={projectData}
            currentUserId={user.id}
            selectedNodeId={selectedNodeId}
            colorMap={colorMap}
            onSelectNode={setSelectedNodeId}
          />
          {selectedNodeId && (
            <ProjectDetailPanel
              selectedNodeId={selectedNodeId}
              projects={projectData}
              allUsers={allUsers}
              currentUserId={user.id}
              isAdmin={user.is_admin}
              colorMap={colorMap}
              onColorChange={handleColorChange}
              onAddMember={handleAddMember}
              onRemoveMember={handleRemoveMember}
              onTransferCreator={handleTransferCreator}
              onDeleteProject={handleDeleteProject}
              onClose={() => setSelectedNodeId(null)}
              readOnly={isMobile}
            />
          )}
        </div>
      )}
    </div>
  );
}
