import type {
  CircuitDoc,
  CircuitView,
  Library,
  ProjectPayload,
  RunInfo,
  RunResult,
  SymbolDef,
} from "./types";

const BASE = "";

export class ApiError extends Error {
  status: number;
  detail: any;
  constructor(status: number, detail: any) {
    const msg =
      typeof detail === "string"
        ? detail
        : detail?.detail?.message || detail?.message || JSON.stringify(detail);
    super(msg);
    this.status = status;
    this.detail = detail;
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(BASE + path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export type WorkspaceProject = {
  id: string; name: string; archived: boolean;
  circuits: { id: string; name: string; version: number; archived: boolean }[];
};

type EditScope = { project_id: string; base_version: number };
const projectQuery = (id: string) => `project_id=${encodeURIComponent(id)}`;

export const api = {
  health: () => call<any>("GET", "/api/health"),
  symbols: () => call<Record<string, SymbolDef>>("GET", "/api/symbols"),
  libraries: () => call<{ libraries: Library[] }>("GET", "/api/libraries"),
  project: (id?: string) => call<ProjectPayload>("GET", `/api/project${id ? `?${projectQuery(id)}` : ""}`),
  workspaceTree: () => call<{ projects: WorkspaceProject[] }>("GET", "/api/workspace/tree?include_archived=true"),
  createWorkspaceProject: (name: string) => call<unknown>("POST", "/api/workspace/projects", { name }),
  updateWorkspaceProject: (id: string, fields: { name?: string; archived?: boolean }) =>
    call<unknown>("PATCH", `/api/workspace/projects/${id}`, fields),
  deleteWorkspaceProject: (id: string) => call<unknown>("DELETE", `/api/workspace/projects/${id}`),
  updateWorkspaceCircuit: (id: string, fields: { group_id?: string; archived?: boolean }) =>
    call<unknown>("PATCH", `/api/workspace/circuits/${id}`, fields),
  newCircuit: (name: string, group_id: string) =>
    call<ProjectPayload>("POST", "/api/projects", { name, group_id }),
  openProject: (id: string) =>
    call<ProjectPayload>("POST", `/api/projects/${id}/open`),
  deleteCircuit: (id: string) => call<{ active: string | null }>("DELETE", `/api/projects/${id}`),
  save: (scope: EditScope) => call<any>("POST", "/api/project/save", scope),

  apply: (ops: Record<string, unknown>[], baseVersion: number, opts?: {
    project_id?: string;
    dry_run?: boolean;
    strict?: boolean;
    note?: string;
    author?: "human" | "ai";
  }) =>
    call<any>("POST", "/api/circuit/apply", {
      project_id: opts?.project_id,
      base_version: baseVersion,
      ops,
      dry_run: opts?.dry_run ?? false,
      strict: opts?.strict ?? false,
      note: opts?.note ?? "",
      author: opts?.author ?? "human",
    }),

  previewMove: (project_id: string, base_version: number, device_id: string, x: number, y: number) =>
    call<CircuitView>("POST", "/api/circuit/preview-move", { project_id, base_version, device_id, x, y }),

  undo: (scope: EditScope) => call<ProjectPayload>("POST", "/api/circuit/undo", scope),
  redo: (scope: EditScope) => call<ProjectPayload>("POST", "/api/circuit/redo", scope),
  restore: (v: number, scope: EditScope) => call<ProjectPayload>("POST", `/api/circuit/restore/${v}`, scope),
  history: (id: string) => call<{ history: any[] }>("GET", `/api/circuit/history?${projectQuery(id)}`),
  diff: (id: string, from: number, to: number) =>
    call<any>("GET", `/api/circuit/diff?${projectQuery(id)}&from_version=${from}&to_version=${to}`),

  netlist: (id: string, corner?: string, analysis?: string) => {
    const q = new URLSearchParams({ project_id: id });
    if (corner) q.set("corner", corner);
    if (analysis) q.set("analysis", analysis);
    return call<{ text: string; body: string; errors: string[]; warnings: string[]; vectors: any[]; valid: boolean }>(
      "GET",
      `/api/netlist?${q.toString()}`,
    );
  },

  run: (scope: EditScope, analysis: string, settings: Record<string, unknown>) =>
    call<{ run_id: string; status: string; snapshot: any }>("POST", "/api/sim/run", {
      ...scope, analysis, settings,
    }),
  runStatus: (id: string, project: string) => call<RunInfo>("GET", `/api/sim/${id}?${projectQuery(project)}`),
  cancel: (id: string) => call<any>("POST", `/api/sim/${id}/cancel`),
  result: (id: string, project: string) => call<RunResult>("GET", `/api/sim/${id}/result?${projectQuery(project)}`),
  log: (id: string, project: string) => call<{ log: string }>("GET", `/api/sim/${id}/log?${projectQuery(project)}`),

  review: (id: string, approve: boolean, project_id: string) =>
    call<any>("POST", `/api/reviews/${id}`, { approve, project_id }),
  policy: (project_id: string, p: Record<string, string>) => call<any>("PUT", "/api/policy", { ...p, project_id }),

  aiExamples: () => call<{ markdown: string; endpoints: string[] }>("GET", "/api/ai/examples"),
};

export type { CircuitDoc };
