import axios from "axios";

const api = axios.create({ baseURL: "/" });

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

export const query = (question: string, opts?: { project?: string; core_only?: boolean }, topK = 15) =>
  api.post<QueryResult>("/query", { question, project: opts?.project, core_only: opts?.core_only, top_k: topK }).then((r) => r.data);

export const uploadPdf = (file: File, opts?: { project?: string; core?: boolean }) => {
  const form = new FormData();
  form.append("file", file);
  const params = new URLSearchParams();
  if (opts?.core) params.set("core", "true");
  else if (opts?.project) params.set("project", opts.project);
  const qs = params.toString();
  return api.post(`/papers${qs ? `?${qs}` : ""}`, form).then((r) => r.data);
};

export const addByDoi = (doi: string, opts?: { project?: string; core?: boolean }) =>
  api.post("/papers/doi", { doi, project: opts?.core ? undefined : opts?.project, core: opts?.core }).then((r) => r.data);

export const listPapers = (opts?: { project?: string; scope?: string }) => {
  const params: Record<string, string> = {};
  if (opts?.project) params.project = opts.project;
  if (opts?.scope) params.scope = opts.scope;
  return api.get<PaperInfo[]>("/papers", { params }).then((r) => r.data);
};

export const deletePaper = (paperId: string) =>
  api.delete(`/papers/${paperId}`).then((r) => r.data);

export const listProjects = () =>
  api.get<Project[]>("/projects").then((r) => r.data);

export const createProject = (name: string, description = "") =>
  api.post<Project>("/projects", { name, description }).then((r) => r.data);

export const deleteProject = (name: string) =>
  api.delete(`/projects/${name}`).then((r) => r.data);
