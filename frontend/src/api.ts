import type {
  CircuitDoc,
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

export const api = {
  health: () => call<any>("GET", "/api/health"),
  symbols: () => call<Record<string, SymbolDef>>("GET", "/api/symbols"),
  libraries: () => call<{ libraries: Library[] }>("GET", "/api/libraries"),
  project: () => call<ProjectPayload>("GET", "/api/project"),
  projects: () => call<{ projects: any[] }>("GET", "/api/projects"),
  newProject: (name: string) =>
    call<ProjectPayload>("POST", "/api/projects", { name }),
  openProject: (id: string) =>
    call<ProjectPayload>("POST", `/api/projects/${id}/open`),
  save: () => call<any>("POST", "/api/project/save", {}),

  apply: (ops: Record<string, unknown>[], baseVersion: number, opts?: {
    dry_run?: boolean;
    strict?: boolean;
    note?: string;
    author?: "human" | "ai";
  }) =>
    call<any>("POST", "/api/circuit/apply", {
      base_version: baseVersion,
      ops,
      dry_run: opts?.dry_run ?? false,
      strict: opts?.strict ?? false,
      note: opts?.note ?? "",
      author: opts?.author ?? "human",
    }),

  undo: () => call<ProjectPayload>("POST", "/api/circuit/undo"),
  redo: () => call<ProjectPayload>("POST", "/api/circuit/redo"),
  restore: (v: number) => call<ProjectPayload>("POST", `/api/circuit/restore/${v}`),
  history: () => call<{ history: any[] }>("GET", "/api/circuit/history"),
  diff: (from: number, to?: number) =>
    call<any>("GET", `/api/circuit/diff?from_version=${from}${to ? `&to_version=${to}` : ""}`),

  netlist: (corner?: string, analysis?: string) => {
    const q = new URLSearchParams();
    if (corner) q.set("corner", corner);
    if (analysis) q.set("analysis", analysis);
    return call<{ text: string; body: string; errors: string[]; warnings: string[]; vectors: any[]; valid: boolean }>(
      "GET",
      `/api/netlist?${q.toString()}`,
    );
  },

  run: (analysis: string, settings: Record<string, unknown>) =>
    call<{ run_id: string; status: string; snapshot: any }>("POST", "/api/sim/run", {
      analysis,
      settings,
    }),
  runStatus: (id: string) => call<RunInfo>("GET", `/api/sim/${id}`),
  cancel: (id: string) => call<any>("POST", `/api/sim/${id}/cancel`),
  result: (id: string) => call<RunResult>("GET", `/api/sim/${id}/result`),
  log: (id: string) => call<{ log: string }>("GET", `/api/sim/${id}/log`),
  runs: () => call<{ runs: any[] }>("GET", "/api/sim/list"),

  reviews: () => call<{ reviews: any[] }>("GET", "/api/reviews"),
  review: (id: string, approve: boolean) =>
    call<any>("POST", `/api/reviews/${id}`, { approve }),
  policy: (p: Record<string, string>) => call<any>("PUT", "/api/policy", p),

  aiExamples: () => call<{ markdown: string; endpoints: string[] }>("GET", "/api/ai/examples"),
};

export type { CircuitDoc };
