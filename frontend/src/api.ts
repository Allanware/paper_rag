import axios from "axios";

const api = axios.create({ baseURL: "/api" });

// Attach auth token to every request
api.interceptors.request.use((config) => {
  const token = localStorage.getItem("auth_token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

export default api;

export interface Reference {
  citation_key: string;
  title: string;
  section: string;
  summary: string;
  paper_id: string;
  relevance_score: number;
}

export interface QueryResult {
  answer: string;
  references: Reference[];
}

export interface PaperInfo {
  paper_id: string;
  paper_title: string;
  paper_authors: string;
  paper_year: number;
  paper_doi: string;
  paper_journal: string;
  chunk_count: number;
  created_at: string;
  source: string;
  group: string;
}

export interface Project {
  name: string;
  description: string;
  created_date: string;
}

export type StageStatus = "pending" | "in_progress" | "done" | "failed";

export interface JobStatus {
  job_id: string;
  status: "pending" | "running" | "completed" | "failed";
  stages: {
    fetch: StageStatus;
    parse: StageStatus;
    embed: StageStatus;
    route: StageStatus;
  };
  result: Record<string, unknown> | null;
  error: string | null;
}

export const query = (question: string, opts?: { project?: string; core_only?: boolean }, topK = 15) =>
  api.post<QueryResult>("/query", { question, project: opts?.project, core_only: opts?.core_only, top_k: topK }).then((r) => r.data);

export const uploadPdf = (file: File, opts?: { project?: string; core?: boolean }): Promise<{ job_id: string }> => {
  const form = new FormData();
  form.append("file", file);
  const params = new URLSearchParams();
  if (opts?.core) params.set("core", "true");
  else if (opts?.project) params.set("project", opts.project);
  const qs = params.toString();
  return api.post<{ job_id: string }>(`/papers${qs ? `?${qs}` : ""}`, form).then((r) => r.data);
};

export const addByDoi = (doi: string, opts?: { project?: string; core?: boolean }): Promise<{ job_id: string }> =>
  api.post<{ job_id: string }>("/papers/doi", { doi, project: opts?.core ? undefined : opts?.project, core: opts?.core }).then((r) => r.data);

export const getJobStatus = (jobId: string): Promise<JobStatus> =>
  api.get<JobStatus>(`/papers/jobs/${jobId}`).then((r) => r.data);

export const pollJob = (
  jobId: string,
  onUpdate: (job: JobStatus) => void,
  interval = 2000,
): (() => void) => {
  let stopped = false;
  const poll = async () => {
    while (!stopped) {
      try {
        const job = await getJobStatus(jobId);
        onUpdate(job);
        if (job.status === "completed" || job.status === "failed") break;
      } catch {
        break;
      }
      await new Promise((r) => setTimeout(r, interval));
    }
  };
  poll();
  return () => { stopped = true; };
};

export const parseBib = (file: File) => {
  const form = new FormData();
  form.append("file", file);
  return api.post<{ entries: { title: string; doi: string | null; authors: string; year: string }[] }>("/papers/bib", form).then((r) => r.data);
};

export const listPapers = (opts?: { project?: string; scope?: string }) => {
  const params: Record<string, string> = {};
  if (opts?.project) params.project = opts.project;
  if (opts?.scope) params.scope = opts.scope;
  return api.get<PaperInfo[]>("/papers", { params }).then((r) => r.data);
};

export const deletePaper = (paperId: string, project?: string) =>
  api.delete(`/papers/${paperId}`, { params: project ? { project } : undefined }).then((r) => r.data);

export const listProjects = () =>
  api.get<Project[]>("/projects").then((r) => r.data);

export const createProject = (name: string, description = "") =>
  api.post<Project>("/projects", { name, description }).then((r) => r.data);

export const deleteProject = (name: string) =>
  api.delete(`/projects/${name}`).then((r) => r.data);

// Auth
export const loginUser = (username: string, password: string) =>
  api.post("/auth/login", { username, password }).then(r => r.data);

export const registerUser = (username: string, password: string, invite_code: string) =>
  api.post("/auth/register", { username, password, invite_code }).then(r => r.data);

export const getMe = () => api.get("/auth/me").then(r => r.data);

export const listUsers = () => api.get("/auth/users").then(r => r.data);

// Members
export const listMembers = (project: string) =>
  api.get(`/projects/${project}/members`).then(r => r.data);

export const addMember = (project: string, username: string) =>
  api.post(`/projects/${project}/members`, { username }).then(r => r.data);

export const removeMember = (project: string, userId: number, newCreatorId?: number) =>
  api.delete(`/projects/${project}/members/${userId}`, {
    params: newCreatorId != null ? { new_creator_id: newCreatorId } : undefined,
  }).then(r => r.data);

export const transferCreator = (project: string, newCreatorId: number) =>
  api.post(`/projects/${project}/transfer`, { new_creator_id: newCreatorId }).then(r => r.data);

export const deleteUser = (userId: number) =>
  api.delete(`/auth/users/${userId}`).then(r => r.data);

// Invite codes
export const createInvite = () =>
  api.post("/auth/invite").then(r => r.data);

export const listInvites = () =>
  api.get("/auth/invites").then(r => r.data);

export const revokeInvite = (code: string) =>
  api.delete(`/auth/invite/${code}`).then(r => r.data);

export interface Figure {
  paper_id: string; // the paper's DOI
  chunk_index: number;
  kind: "figure" | "table";
  label: string;
  caption: string;
  citing: string; // paragraphs separated by blank lines
  section: string;
  page: number;
  image: string;
  thumb: string;
  paper_title: string;
  paper_authors: string;
  paper_year: number;
  paper_journal: string;
}

export interface FigurePage {
  items: Figure[];
  page: number;
  pages: number;
  total: number;
}

export const listFigures = (q: string, page = 1) =>
  api.get<FigurePage>("/figures", { params: { q, page } }).then((r) => r.data);

export const figureUrl = (path: string) =>
  `/api/figures/img/${path.split("/").map(encodeURIComponent).join("/")}`;
