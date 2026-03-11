import { createContext, useContext, useState, useEffect, useCallback, type ReactNode } from "react";
import { listProjects, createProject, deleteProject, type Project } from "../api";
import { useAuth } from "./AuthContext";

const STORAGE_KEY = "selectedScope";

/** "core" = core library, anything else = project name */
export type Scope = "core" | string;

interface ProjectContextValue {
  projects: Project[];
  scope: Scope;
  setScope: (scope: Scope) => void;
  refreshProjects: () => Promise<Project[]>;
  handleCreateProject: (name: string, description?: string) => Promise<void>;
  handleDeleteProject: (name: string) => Promise<void>;
}

const ProjectContext = createContext<ProjectContextValue | null>(null);

export function ProjectProvider({ children }: { children: ReactNode }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [scope, setScopeState] = useState<Scope>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) ?? "core";
    } catch {
      return "core";
    }
  });

  const { user } = useAuth();

  const refreshProjects = useCallback(async () => {
    const list = await listProjects();
    setProjects(list);
    return list;
  }, []);

  useEffect(() => {
    if (user) {
      refreshProjects().then((list) => {
        // If the saved scope is a project that no longer exists, reset to "core"
        if (scope !== "core" && !list.some((p) => p.name === scope)) {
          setScopeState("core");
          localStorage.removeItem(STORAGE_KEY);
        }
      });
    } else {
      setProjects([]);
      setScopeState("core");
    }
  }, [user]);

  const setScope = useCallback((s: Scope) => {
    setScopeState(s);
    localStorage.setItem(STORAGE_KEY, s);
  }, []);

  const handleCreateProject = useCallback(async (name: string, description = "") => {
    try {
      await createProject(name, description);
    } catch (err: any) {
      const msg = err.response?.data?.detail || "Failed to create project";
      alert(msg);
      return;
    }
    await refreshProjects();
    setScope(name);
  }, [refreshProjects, setScope]);

  const handleDeleteProject = useCallback(async (name: string) => {
    if (!confirm(`Delete project "${name}"?`)) return;
    await deleteProject(name);
    const list = await refreshProjects();
    if (scope === name || !list.some((p) => p.name === scope)) {
      setScope("core");
    }
  }, [refreshProjects, setScope, scope]);

  return (
    <ProjectContext.Provider value={{ projects, scope, setScope, refreshProjects, handleCreateProject, handleDeleteProject }}>
      {children}
    </ProjectContext.Provider>
  );
}

export function useProject() {
  const ctx = useContext(ProjectContext);
  if (!ctx) throw new Error("useProject must be used within ProjectProvider");
  return ctx;
}
