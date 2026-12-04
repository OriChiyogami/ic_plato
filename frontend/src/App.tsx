import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { Canvas, tools, type Selection, type Tool } from "./Canvas";
import { AiPanel, HistoryPanel, Inspector, SimPanel, type PanelCtx } from "./Panels";
import { Waveform } from "./Waveform";
import type {
  Library,
  OpData,
  ProjectPayload,
  RunInfo,
  RunResult,
  SymbolDef,
} from "./types";
import type { Transform } from "./geometry";

type Tab = "props" | "sim" | "history" | "ai";

function editScope(payload: ProjectPayload) {
  return { project_id: payload.project.id, base_version: payload.project.version };
}

export default function App() {
  const [symbols, setSymbols] = useState<Record<string, SymbolDef>>({});
  const [libraries, setLibraries] = useState<Library[]>([]);
  const [projects, setProjects] = useState<any[]>([]);
  const [initial, open] = useState<ProjectPayload | null>(null);
  const [bootErr, setBootErr] = useState<string | null>(null);
  useEffect(() => {
    Promise.all([api.symbols(), api.libraries(), api.project(), api.projects()])
      .then(([sym, libs, project, list]) => {
        setSymbols(sym); setLibraries(libs.libraries); setProjects(list.projects); open(project);
      }).catch((e) => setBootErr(e.message));
  }, []);
  if (bootErr) {
    return (
      <div className="boot-error">
        <h2>无法连接后端</h2>
        <p>{bootErr}</p>
        <p className="mono">请确认已运行：cd backend &amp;&amp; python -m uvicorn app.main:app --port 8017</p>
      </div>
    );
  }
  if (!initial) return <div className="boot-loading">正在载入工程…</div>;

  return <ProjectWorkspace key={initial.project.id} initial={initial} symbols={symbols} libraries={libraries}
    projects={projects} setProjects={setProjects} open={open} />;
}

// A tab owns its displayed project. Switching it discards gestures, results and late UI responses together.
function ProjectWorkspace({ initial, symbols, libraries, projects, setProjects, open }: {
  initial: ProjectPayload; symbols: Record<string, SymbolDef>; libraries: Library[];
  projects: any[]; setProjects: (p: any[]) => void; open: (p: ProjectPayload) => void;
}) {
  const [payload, setPayload] = useState(initial);
  const id = initial.project.id;
  const [tool, setTool] = useState<Tool>({ kind: "select" });
  const [sel, setSelState] = useState<Selection>(null);
  // 选中器件/导线/标签时自动切到属性页，符合"点一下就想看参数"的直觉
  const setSel = useCallback((s: Selection) => {
    setSelState(s);
    if (s) setTab((t) => (t === "props" ? t : "props"));
  }, []);
  const [tf, setTf] = useState<Transform>({ x: 400, y: 300, k: 1 });
  const [tab, setTab] = useState<Tab>("props");
  const [toast, setToast] = useState<{ text: string; kind: "info" | "error" } | null>(null);
  const [result, setResult] = useState<RunResult | null>(null);
  const [op, setOp] = useState<OpData | null>(null);
  const [opHash, setOpHash] = useState<string | null>(null);
  const [showOp, setShowOp] = useState(true);
  const [runId, setRunId] = useState<string | null>(null);
  const [runInfo, setRunInfo] = useState<RunInfo | null>(null);
  const [log, setLog] = useState("");
  const [netlist, setNetlist] = useState<{ text: string; errors: string[]; warnings: string[] } | null>(null);
  const [waveOpen, setWaveOpen] = useState(true);
  const [waveSel, setWaveSel] = useState<Set<string>>(new Set());
  const [history, setHistory] = useState<any[]>([]);
  const [diff, setDiff] = useState<any>(null);
  const toastTimer = useRef<number | undefined>(undefined);

  const notify = useCallback((text: string, kind: "info" | "error" = "info") => {
    setToast({ text, kind });
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), kind === "error" ? 9000 : 3500);
  }, []);

  const refreshHistory = useCallback(async (id: string) => {
    try {
      const h = await api.history(id);
      setHistory(h.history);
    } catch { /* ignore */ }
  }, []);

  useEffect(() => { void refreshHistory(id); }, [id, refreshHistory]);
  const reload = useCallback(async () => {
    setPayload(await api.project(id));
    setProjects((await api.projects()).projects);
    await refreshHistory(id);
  }, [id, refreshHistory, setProjects]);

  const apply = useCallback(
    async (ops: Record<string, unknown>[], note = "") => {
      try {
        const r = await api.apply(ops, payload.project.version, { note, project_id: payload.project.id });
        if (r.status === "applied") {
          setPayload(r.payload);
          if (r.diff?.summary) notify(r.diff.summary);
          void refreshHistory(payload.project.id);
        } else if (r.status === "pending_review") {
          notify("修改包含拓扑变更，已提交审阅（AI 面板确认后才生效）");
          await reload();
        } else {
          notify("已校验（未落盘）");
        }
        return r;
      } catch (e) {
        if (e instanceof ApiError) {
          if (e.status === 409) {
            notify("版本冲突：电路已被其他操作修改，已重新载入最新版本，请重试", "error");
            await reload();
          } else {
            notify(e.message, "error");
          }
        } else {
          notify(String(e), "error");
        }
        return null;
      }
    },
    [payload, notify, reload, refreshHistory],
  );

  const undo = useCallback(async () => {
    try {
      setPayload(await api.undo(editScope(payload)));
      void refreshHistory(payload.project.id);
      notify("已撤销");
    } catch (e: any) {
      notify(e.message ?? "无法撤销", "error");
    }
  }, [notify, refreshHistory, payload]);

  const redo = useCallback(async () => {
    try {
      setPayload(await api.redo(editScope(payload)));
      void refreshHistory(payload.project.id);
      notify("已重做");
    } catch (e: any) {
      notify(e.message ?? "无法重做", "error");
    }
  }, [notify, refreshHistory, payload]);

  const restore = useCallback(async (v: number) => {
    try {
      setPayload(await api.restore(v, editScope(payload)));
      void refreshHistory(payload.project.id);
      notify(`已恢复到 v${v}（生成新版本）`);
    } catch (e: any) {
      notify(e.message ?? "恢复失败", "error");
    }
  }, [notify, refreshHistory, payload]);

  const loadDiff = useCallback(async (v: number) => {
    try {
      setDiff(await api.diff(id, Math.max(0, v - 1), v));
    } catch (e: any) {
      notify(e.message ?? "无法读取差异", "error");
    }
  }, [id, notify]);

  const refreshNetlist = useCallback(async (corner?: string, analysis?: string) => {
    try {
      const n = await api.netlist(id, corner, analysis);
      setNetlist({ text: n.text, errors: n.errors, warnings: n.warnings });
    } catch { /* ignore */ }
  }, [id]);

  const startRun = useCallback(
    async (analysis: string, settings: Record<string, unknown>) => {
      try {
        const r = await api.run(editScope(payload), analysis, settings);
        setRunId(r.run_id);
        setRunInfo({ run_id: r.run_id, status: "queued", created: "", elapsed: 0, error: "", warnings: [], exit_code: null, snapshot: r.snapshot });
        setLog("");
        setTab("sim");
      } catch (e: any) {
        notify(e?.message ?? "启动仿真失败", "error");
      }
    },
    [notify, payload],
  );

  const cancelRun = useCallback(async () => {
    if (!runId) return;
    await api.cancel(runId);
    notify("已请求终止");
  }, [runId, notify]);

  // 轮询运行状态
  useEffect(() => {
    if (!runId) return;
    let stopped = false;
    let timer: number | undefined;

    const tick = async () => {
      try {
        const info = await api.runStatus(runId, id);
        if (stopped) return;
        setRunInfo(info);
        if (info.status === "done") {
          const res = await api.result(runId, id);
          if (stopped) return;
          setResult(res);
          if (res.analysis !== "op") {
            const init = new Set<string>();
            res.series.filter((x) => x.kind === "voltage").slice(0, 4).forEach((x) => init.add(x.expr));
            if (init.size === 0) res.series.slice(0, 3).forEach((x) => init.add(x.expr));
            setWaveSel(init);
          }
          // OP 标注只在与当前电路电气一致时显示，避免旧工作点冒充新电路
          if (res.op) {
            setOp(res.op);
            setOpHash(res.electrical_hash);
          } else if (opHash && opHash !== res.electrical_hash) {
            setOp(null);
            setOpHash(null);
          }
          setWaveOpen(true);
          const lg = await api.log(runId, id);
          setLog(lg.log);
          notify(`${res.analysis.toUpperCase()} 完成：${res.scale.length} 点`);
          return;
        }
        if (info.status === "failed" || info.status === "cancelled") {
          const lg = await api.log(runId, id);
          setLog(lg.log);
          notify(info.error || "仿真失败", "error");
          return;
        }
        timer = window.setTimeout(tick, 350);
      } catch (e: any) {
        if (!stopped) notify(e?.message ?? "读取状态失败", "error");
      }
    };
    timer = window.setTimeout(tick, 250);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [id, runId, notify]);

  // 快捷键
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName)) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        e.shiftKey ? void redo() : void undo();
        return;
      }
      if (e.key === "Escape") { setSelState(null); setTool({ kind: "select" }); return; }
      if (!e.ctrlKey && !e.metaKey && !e.altKey) {
        const t = tools.find((item) => item.key === e.key.toUpperCase());
        if (t) { setTool({ kind: t.kind }); return; }
      }
      if (!sel || tool.kind !== "select") return;
      if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        if (sel.kind === "device") void apply([{ op: "delete_device", device_id: sel.id }]);
        else if (sel.kind === "wire") void apply([{ op: "delete_wire", wire_id: sel.id }]);
        else if (sel.kind === "label") void apply([{ op: "delete_label", label_id: sel.id }]);
        setSelState(null);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "r" && sel.kind === "device") {
        e.preventDefault();
        const d = payload.doc.devices.find((x) => x.id === sel.id);
        if (d) void apply([{ op: "move_device", device_id: d.id, rot: (d.layout.rot + 90) % 360 }]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [sel, payload, apply, undo, redo, tool.kind]);

  const ctx: PanelCtx = useMemo(() => {
    return {
      payload, symbols, libraries, selection: sel, setSelection: setSel,
      apply, reload, toast: notify,
      runId, runInfo, result, log, netlist,
      waveSel,
      addWave: (expr: string) => setWaveSel(new Set([...waveSel, expr])),
      startRun: (a, s) => void startRun(a, s),
      cancelRun: () => void cancelRun(),
      refreshNetlist: (c, a) => void refreshNetlist(c, a),
      history, diff, loadDiff: (v) => void loadDiff(v),
      undo: () => void undo(), redo: () => void redo(),
      restore: (v) => void restore(v),
      policy: payload.project.policy,
      setPolicy: (p) => {
        api.policy(id, p).then(() => reload()).catch((e) => notify(e.message, "error"));
      },
    };
  }, [payload, symbols, libraries, sel, apply, reload, notify, runId, runInfo, result, log,
      netlist, startRun, cancelRun, refreshNetlist, history, diff, loadDiff, undo, redo, restore,
      waveSel]);

  // 结果是否过期，以"当前电路的电气哈希"实时判断，不依赖服务端上次返回的标记
  const stale = result ? result.electrical_hash !== payload.electrical_hash : false;
  const opValid = op !== null && opHash === payload.electrical_hash;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">ic_plato</span>
          <span className="sub">原理图 · 真实 ngspice</span>
        </div>

        <select
          className="proj-select"
          value={payload.project.id}
          onChange={async (e) => {
            open(await api.openProject(e.target.value));
          }}
        >
          {projects.map((p) => (
            <option key={p.id} value={p.id}>{p.name} (v{p.version})</option>
          ))}
        </select>

        <div className="ver">v{payload.project.version}</div>
        <button onClick={() => void undo()} title="撤销 Ctrl+Z">↶</button>
        <button onClick={() => void redo()} title="重做 Ctrl+Shift+Z">↷</button>
        <button onClick={async () => { try { await api.save(editScope(payload)); notify("已保存到工程目录"); } catch (e) { notify((e as Error).message, "error"); } }}>保存</button>

        <div className="spacer" />
        <button
          className={showOp && opValid ? "on" : ""}
          onClick={() => setShowOp(!showOp)}
          title={opValid ? "在原理图上叠加工作点电压/电流" : "先运行一次 OP 分析"}
          style={{ opacity: opValid ? 1 : 0.55 }}
        >
          OP 标注
        </button>
        <button className="primary" onClick={() => { setTab("sim"); void startRun(payload.doc.sim.analysis, {}); }}>
          运行 {payload.doc.sim.analysis.toUpperCase()}
        </button>
      </header>

      <div className="body">
        <aside className="left">
          <div className="panel-title">器件</div>
          <div className="palette">
            {["R", "C", "L", "V", "I", "NMOS", "PMOS", "GND"].map((t) => (
              <button
                key={t}
                className={"palette-btn" + (tool.kind === "place" && tool.type === t ? " on" : "")}
                onClick={() => setTool({ kind: "place", type: t })}
              >
                <span className="sym">{SYMBOL_CHAR[t]}</span>
                <span>{symbols[t]?.label ?? t}</span>
              </button>
            ))}
          </div>

          <div className="panel-title">工艺库</div>
          {libraries.map((l) => (
            <div key={l.id} className="lib-card">
              <div className="lib-head">
                <b>{l.name}</b>
                <span className={"nature " + l.nature}>{l.nature_label}</span>
              </div>
              <div className="lib-note">{l.nature_note}</div>
              <div className="lib-models">
                {(l.descriptor.devices ?? [])
                  .filter((d) => d.model_kind === "nmos" || d.model_kind === "pmos")
                  .map((d) => (
                    <button
                      key={d.entry_id}
                      className="lib-dev"
                      title={`${d.display} · 模型 ${d.model}`}
                      onClick={() =>
                        setTool({
                          kind: "place",
                          type: d.model_kind === "nmos" ? "NMOS" : "PMOS",
                          model: { library_id: l.id, model: d.model, entry_id: d.entry_id },
                        })
                      }
                    >
                      {d.display}
                    </button>
                  ))}
                {(l.descriptor.devices ?? []).some((d) => d.model_kind === "subckt") && (
                  <div className="hint">
                    .subckt 单元：{l.subckts.length} 个（导入时展开为晶体管级，不直接放置）
                  </div>
                )}
              </div>
            </div>
          ))}

          <div className="panel-title">工程</div>
          <button
            className="wide"
            onClick={async () => {
              const name = window.prompt("新工程名称", "circuit_" + (payload.project.version + 1));
              if (name) {
                const opened = await api.newProject(name);
                setProjects((await api.projects()).projects);
                open(opened);
              }
            }}
          >
            ＋ 新建工程
          </button>
        </aside>

        <main className="center">
          <nav className="sheet-tools" aria-label="原理图工具">
            <strong>原理图</strong>
            {tools.map((t) => <button key={t.kind} className={tool.kind === t.kind ? "on" : ""}
              title={`${t.label} (${t.key})`} aria-pressed={tool.kind === t.kind} onClick={() => setTool({ kind: t.kind })}>
              <span className={`tool-icon ${t.kind}`} aria-hidden="true" />{t.label}
            </button>)}
          </nav>
          <Canvas
            project={payload.project}
            doc={payload.doc}
            view={payload.view}
            symbols={symbols}
            libraries={libraries}
            tool={tool}
            setTool={setTool}
            selection={sel}
            setSelection={setSel}
            transform={tf}
            setTransform={setTf}
            apply={apply}
            showOp={showOp && opValid}
            op={op}
            onMessage={notify}
          />
          {result && result.analysis !== "op" && (
            <div className={"dock" + (waveOpen ? "" : " closed")}>
              <div className="dock-head">
                <button onClick={() => setWaveOpen(!waveOpen)}>{waveOpen ? "▾" : "▸"} 波形</button>
                <span className="dock-info">
                  {result.analysis.toUpperCase()} · {result.scale.length} 点 · v{result.doc_version}
                  {result.corner ? ` · ${result.corner}` : ""}
                  {stale && <b className="err"> · 电路已变更，结果过期</b>}
                </span>
                <button onClick={() => setResult(null)}>关闭</button>
              </div>
              {waveOpen && (
                <Waveform
                  result={result}
                  stale={stale}
                  height={250}
                  chosen={waveSel}
                  setChosen={setWaveSel}
                />
              )}
            </div>
          )}
        </main>

        <aside className="right">
          <div className="tabs">
            {(["props", "sim", "history", "ai"] as Tab[]).map((t) => (
              <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
                {t === "props" ? "属性" : t === "sim" ? "仿真" : t === "history" ? "历史" : "AI"}
              </button>
            ))}
          </div>
          <div key={tab} className="tab-body">
            {tab === "props" && <Inspector ctx={ctx} />}
            {tab === "sim" && <SimPanel ctx={ctx} />}
            {tab === "history" && <HistoryPanel ctx={ctx} />}
            {tab === "ai" && <AiPanel ctx={ctx} />}
          </div>
        </aside>
      </div>

      {toast && <div className={"toast " + toast.kind}>{toast.text}</div>}
    </div>
  );
}

const SYMBOL_CHAR: Record<string, string> = {
  R: "▭", C: "⊣⊢", L: "∿", V: "⊕", I: "◉", NMOS: "M", PMOS: "M", GND: "⏚",
};
