import { useEffect, useRef, useState } from "react";
import { api, type WorkspaceProject } from "./api";
import type { ProjectPayload } from "./types";

export function ProjectCatalog({ active, open, close }: {
  active: string; open: (payload: ProjectPayload) => void; close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [projects, setProjects] = useState<WorkspaceProject[]>([]);
  const [query, setQuery] = useState("");
  const [archived, setArchived] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);

  async function refresh() { setProjects((await api.workspaceTree()).projects); }
  async function run(action: () => Promise<unknown>, reload = true) {
    setError("");
    setBusy(true);
    try {
      await action();
      if (reload) await refresh();
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    const el = dialog.current;
    el?.showModal();
    let mounted = true;
    api.workspaceTree().then((r) => { if (mounted) setProjects(r.projects); })
      .catch((err) => { if (mounted) setError(err.message); })
      .finally(() => { if (mounted) setBusy(false); });
    return () => { mounted = false; el?.close(); };
  }, []);

  async function openCircuit(request: Promise<ProjectPayload>) {
    open(await request);
    close();
  }
  function createCircuit(project: WorkspaceProject) {
    const name = window.prompt(`所属项目：${project.name}\n电路图名称：`)?.trim();
    if (name) void run(() => openCircuit(api.newCircuit(name, project.id)), false);
  }
  const terms = query.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean);
  const matches = (text: string) => terms.every((term) => text.toLocaleLowerCase().includes(term));
  const groups = projects.map((project) => ({
    ...project,
    circuits: project.circuits.filter((c) => (c.archived || project.archived) === archived &&
      matches(`${project.name} ${project.id} ${c.name} ${c.id}`)),
  })).filter((p) => p.circuits.length || (p.archived === archived && matches(`${p.name} ${p.id}`)));

  return (
    <dialog ref={dialog} className="project-catalog" aria-label="项目管理器" onCancel={close}>
      <header>
        <strong>项目管理器</strong>
        <button onClick={close}>关闭</button>
      </header>
      <fieldset disabled={busy}>
        <div className="catalog-toolbar">
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索项目、电路图名或 ID" />
          <label><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> 已归档</label>
          <button onClick={() => {
            const name = window.prompt("项目名称：")?.trim();
            if (name) void run(() => api.createWorkspaceProject(name));
          }}>新建项目…</button>
        </div>
        {error && <p role="alert">{error}</p>}
        {groups.map((project) => (
          <details key={project.id} open={terms.length ? true : undefined}>
            <summary>{project.name} ({project.circuits.length}){project.archived ? " · 已归档" : ""}</summary>
            <div className="catalog-actions">
              {!project.archived && <button onClick={() => createCircuit(project)}>新建电路图…</button>}
              {project.id !== "unfiled" && <>
                <button onClick={() => {
                  const name = window.prompt("项目名称：", project.name)?.trim();
                  if (name && name !== project.name) void run(() => api.updateWorkspaceProject(project.id, { name }));
                }}>重命名…</button>
                <button onClick={() => void run(() => api.updateWorkspaceProject(project.id, { archived: !project.archived }))}>
                  {project.archived ? "恢复项目" : "归档项目"}
                </button>
                <button onClick={() => {
                  const count = project.circuits.length;
                  if (window.confirm(`删除项目「${project.name}」？${count} 张电路图将保留在「未归类」。`))
                    void run(() => api.deleteWorkspaceProject(project.id));
                }}>删除项目…</button>
              </>}
            </div>
            <ul>
              {project.circuits.map((c) => <li key={c.id}>
                <button aria-current={c.id === active} title={c.id}
                  onClick={() => void run(() => openCircuit(api.openProject(c.id)), false)}>{c.name} · v{c.version}</button>
                <select aria-label={`移动 ${c.name}`} value="" onChange={(e) => {
                  const group_id = e.target.value;
                  if (group_id) void run(() => api.updateWorkspaceCircuit(c.id, { group_id }));
                }}>
                  <option value="">移动到…</option>
                  {projects.filter((p) => !p.archived && p.id !== project.id).map((p) =>
                    <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
                <button onClick={() => void run(() => api.updateWorkspaceCircuit(c.id, { archived: !c.archived }))}>
                  {c.archived ? "恢复" : "归档"}
                </button>
                <button onClick={() => {
                  if (!window.confirm(`永久删除电路图「${c.name}」及其仿真结果、历史版本？`)) return;
                  void run(async () => {
                    const r = await api.deleteCircuit(c.id);
                    if (c.id === active && r.active) await openCircuit(api.project(r.active));
                  });
                }}>删除…</button>
              </li>)}
            </ul>
          </details>
        ))}
        {!groups.length && !busy && !error && <p>没有匹配的项目或电路图</p>}
      </fieldset>
    </dialog>
  );
}
