import { useEffect, useMemo, useState } from "react";
import type {
  Library,
  ProjectPayload,
  RunInfo,
  RunResult,
  SymbolDef,
} from "./types";
import type { Selection } from "./Canvas";
import { fmtSI } from "./geometry";

export interface PanelCtx {
  payload: ProjectPayload;
  symbols: Record<string, SymbolDef>;
  libraries: Library[];
  selection: Selection;
  setSelection: (s: Selection) => void;
  apply: (ops: Record<string, unknown>[], note?: string) => Promise<any>;
  reload: () => Promise<void>;
  toast: (t: string, k?: "info" | "error") => void;
  runId: string | null;
  runInfo: RunInfo | null;
  result: RunResult | null;
  waveSel: Set<string>;
  addWave: (expr: string) => void;
  log: string;
  netlist: { text: string; errors: string[]; warnings: string[] } | null;
  startRun: (analysis: string, settings: Record<string, unknown>) => void;
  cancelRun: () => void;
  refreshNetlist: (corner?: string, analysis?: string) => void;
  history: any[];
  diff: any;
  loadDiff: (v: number) => void;
  undo: () => void;
  redo: () => void;
  restore: (v: number) => void;
  policy: Record<string, string>;
  setPolicy: (p: Record<string, string>) => void;
}

/* ------------------------------------------------------------------ */
/* 属性面板                                                            */
/* ------------------------------------------------------------------ */

function ParamField({
  label, value, unit, onCommit, kind, choices,
}: {
  label: string;
  value: string;
  unit?: string;
  onCommit: (v: string) => void;
  kind?: string;
  choices?: string[];
}) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  if (kind === "enum" && choices) {
    return (
      <label className="field">
        <span>{label}</span>
        <select value={value} onChange={(e) => onCommit(e.target.value)}>
          {choices.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
      </label>
    );
  }
  return (
    <label className="field">
      <span>{label}{unit ? <em> ({unit})</em> : null}</span>
      <input
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => draft !== value && onCommit(draft)}
        onKeyDown={(e) => {
          if (e.key === "Enter") (e.target as HTMLInputElement).blur();
          if (e.key === "Escape") setDraft(value);
        }}
        spellCheck={false}
      />
    </label>
  );
}

export function Inspector({ ctx }: { ctx: PanelCtx }) {
  const { payload, symbols, libraries, selection, apply, setSelection } = ctx;
  const doc = payload.doc;

  const dev = selection?.kind === "device" ? doc.devices.find((d) => d.id === selection.id) : undefined;
  const wire = selection?.kind === "wire" ? doc.wires.find((w) => w.id === selection.id) : undefined;
  const label = selection?.kind === "label" ? doc.labels.find((l) => l.id === selection.id) : undefined;

  const diags = payload.view.diagnostics;
  const errors = diags.filter((d) => d.level === "error");
  const warns = diags.filter((d) => d.level === "warning");

  if (dev) {
    const def = symbols[dev.type];
    const pins = Object.entries(def.pins).map(([i, p]) => p);
    const pinRows = (def.pins as any[]).map((p) => {
      const netId = payload.view.pin_net[`${dev.id}:${p[0]}`];
      const net = payload.view.nets.find((n) => n.id === netId);
      return { pin: p[0], net: net?.name ?? "（未连接）", spice: net?.spice_name ?? "—" };
    });
    const paramKeys = Object.keys(def.params);
    const wf = dev.params.waveform ?? "dc";
    const visible = paramKeys.filter((k) => {
      const g = def.params[k].group;
      if (!g) return true;
      return g === wf;
    });
    const modelOpts = libraries.flatMap((l) =>
      (l.descriptor.devices ?? [])
        .filter((e) => (e.model_kind === "nmos" || e.model_kind === "pmos"))
        .map((e) => ({ lib: l, entry: e })),
    ).filter((o) =>
      dev.type === "NMOS" ? o.entry.model_kind === "nmos" : o.entry.model_kind === "pmos",
    );

    return (
      <div className="panel-body">
        <div className="prop-head">
          <input
            className="name-input"
            value={dev.name}
            onChange={(e) => apply([{ op: "update_device", device_id: dev.id, name: e.target.value }])}
          />
          <span className="tag">{dev.type}</span>
        </div>

        <div className="group">
          <div className="group-title">实例参数</div>
          {visible.map((k) => (
            <ParamField
              key={k}
              label={def.params[k].label}
              unit={def.params[k].unit}
              value={dev.params[k] ?? ""}
              kind={def.params[k].kind}
              choices={def.params[k].choices}
              onCommit={(v) =>
                apply([{ op: "update_device", device_id: dev.id, params: { [k]: v } }])
              }
            />
          ))}
        </div>

        {def.needs_model && (
          <div className="group">
            <div className="group-title">工艺模型（模型参数在库文件里，不在此修改）</div>
            <select
              value={dev.model ? `${dev.model.library_id}::${dev.model.model}` : ""}
              onChange={(e) => {
                const [library_id, model] = e.target.value.split("::");
                apply([{ op: "update_device", device_id: dev.id, model: { library_id, model } }]);
              }}
            >
              <option value="">（未绑定）</option>
              {modelOpts.map((o) => (
                <option key={`${o.lib.id}::${o.entry.model}`} value={`${o.lib.id}::${o.entry.model}`}>
                  {o.entry.display} · {o.lib.name}
                </option>
              ))}
            </select>
            <div className="hint">
              {libraries.find((l) => l.id === dev.model?.library_id)?.nature_label ?? ""}
            </div>
          </div>
        )}

        <div className="group">
          <div className="group-title">SPICE 引脚 → 节点</div>
          <table className="pin-table">
            <thead>
              <tr><th>引脚</th><th>网络</th><th>网表节点</th></tr>
            </thead>
            <tbody>
              {pinRows.map((r) => (
                <tr key={r.pin}>
                  <td className="mono strong">{r.pin}</td>
                  <td>{r.net}</td>
                  <td className="mono">{r.spice}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {dev.type === "NMOS" || dev.type === "PMOS" ? (
            <div className="hint">网表顺序 D G S B（漏/栅/源/体），与符号引脚的对应关系如上表。</div>
          ) : null}
        </div>

        {(() => {
          const cur = ctx.result?.series.find((s) => s.device_id === dev.id && s.kind === "current");
          return cur ? (
            <div className="row">
              <button onClick={() => ctx.addWave(cur.expr)}>
                {ctx.waveSel.has(cur.expr) ? "电流已在波形中" : `查看电流波形 ${cur.label}`}
              </button>
            </div>
          ) : null;
        })()}

        <div className="group">
          <div className="group-title">布局</div>
          <div className="row">
            <ParamField label="X" value={String(dev.layout.x)}
              onCommit={(v) => apply([{ op: "move_device", device_id: dev.id, x: Number(v) }])} />
            <ParamField label="Y" value={String(dev.layout.y)}
              onCommit={(v) => apply([{ op: "move_device", device_id: dev.id, y: Number(v) }])} />
          </div>
          <div className="row">
            <button onClick={() => apply([{ op: "move_device", device_id: dev.id, rot: (dev.layout.rot + 90) % 360 }])}>
              旋转 90°
            </button>
            <button onClick={() => apply([{ op: "move_device", device_id: dev.id, mirror: !dev.layout.mirror }])}>
              镜像
            </button>
            <button className="danger" onClick={() => { setSelection(null); apply([{ op: "delete_device", device_id: dev.id }]); }}>
              删除
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (wire) {
    const net = payload.view.nets.find((n) => n.wire_ids.includes(wire.id));
    const vs = ctx.result?.series.find((s) => s.net_id === net?.id && s.kind === "voltage");
    return (
      <div className="panel-body">
        <div className="prop-head"><span className="mono">{wire.id}</span><span className="tag">wire</span></div>
        <div className="kv"><span>所属网络</span><b>{net?.name ?? "—"}</b></div>
        <div className="kv"><span>网表节点</span><b className="mono">{net?.spice_name ?? "—"}</b></div>
        {vs && (
          <div className="row">
            <button onClick={() => ctx.addWave(vs.expr)}>
              {ctx.waveSel.has(vs.expr) ? "已在波形中" : `加入波形 ${vs.label}`}
            </button>
          </div>
        )}
        <div className="group">
          <div className="group-title">折点（{wire.points.length}）</div>
          <pre className="points">{wire.points.map((p) => `(${p[0]}, ${p[1]})`).join("\n")}</pre>
        </div>
        <button className="danger" onClick={() => { setSelection(null); apply([{ op: "delete_wire", wire_id: wire.id }]); }}>
          删除导线
        </button>
      </div>
    );
  }

  if (label) {
    const lnet = payload.view.nets.find((n) => n.label_ids.includes(label.id));
    const lser = ctx.result?.series.find((s) => s.net_id === lnet?.id && s.kind === "voltage");
    return (
      <div className="panel-body">
        <div className="prop-head"><span className="tag">net label</span></div>
        <div className="kv"><span>所属网络</span><b>{lnet?.name ?? "—"}</b></div>
        <div className="kv"><span>网表节点</span><b className="mono">{lnet?.spice_name ?? "—"}</b></div>
        {lser && (
          <div className="row">
            <button onClick={() => ctx.addWave(lser.expr)}>
              {ctx.waveSel.has(lser.expr) ? "已在波形中" : `加入波形 ${lser.label}`}
            </button>
          </div>
        )}
        <ParamField
          label="网名" value={label.text}
          onCommit={(v) => apply([{ op: "update_label", label_id: label.id, text: v }])}
        />
        <div className="hint">同名标签在 SPICE 里是同一个节点，会自动合并。</div>
        <button className="danger" onClick={() => { setSelection(null); apply([{ op: "delete_label", label_id: label.id }]); }}>
          删除标签
        </button>
      </div>
    );
  }

  return (
    <div className="panel-body">
      <div className="group">
        <div className="group-title">工程</div>
        <div className="kv"><span>名称</span><b>{payload.project.name}</b></div>
        <div className="kv"><span>版本</span><b>v{payload.project.version}</b></div>
        <div className="kv"><span>器件 / 导线 / 标签</span>
          <b>{doc.devices.length} / {doc.wires.length} / {doc.labels.length}</b></div>
        <div className="kv"><span>网络数</span><b>{payload.view.nets.length}</b></div>
        <div className="kv"><span>电气哈希</span><b className="mono small">{payload.electrical_hash.slice(0, 12)}</b></div>
      </div>

      <div className="group">
        <div className="group-title">检查结果 {errors.length > 0 && <span className="badge err">{errors.length} 错误</span>}</div>
        {diags.length === 0 && <div className="ok-line">没有发现问题</div>}
        <ul className="diag-list">
          {errors.map((d, i) => (
            <li key={i} className="err" onClick={() => d.device_id && setSelection({ kind: "device", id: d.device_id })}>
              ✕ {d.message}
            </li>
          ))}
          {warns.map((d, i) => (
            <li key={`w${i}`} className="warn">
              ! {d.message}
            </li>
          ))}
        </ul>
      </div>
      <div className="hint">
        提示：点击画布上的器件/导线/标签查看属性；从引脚拖出可直接连线。
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 仿真面板                                                            */
/* ------------------------------------------------------------------ */

export function SimPanel({ ctx }: { ctx: PanelCtx }) {
  const { payload, runInfo, result, log, netlist, startRun, cancelRun, refreshNetlist, libraries } = ctx;
  const sim = payload.doc.sim;
  const [analysis, setAnalysis] = useState(sim.analysis);
  const [corner, setCorner] = useState(sim.corner ?? "");
  const [tranStep, setTranStep] = useState(sim.tran_step);
  const [tranStop, setTranStop] = useState(sim.tran_stop);
  const [temp, setTemp] = useState(String(sim.temperature));
  const [acStart, setAcStart] = useState(sim.ac_fstart);
  const [acStop, setAcStop] = useState(sim.ac_fstop);
  const [inner, setInner] = useState<"netlist" | "log">("netlist");

  const corners = useMemo(() => {
    const s = new Set<string>();
    for (const l of libraries) for (const c of l.corners ?? []) s.add(c);
    return Array.from(s);
  }, [libraries]);

  // 切换工程时表单要跟着换成该工程的仿真设置，否则会用上一个工程的参数去跑
  useEffect(() => {
    setAnalysis(sim.analysis);
    setCorner(sim.corner ?? "");
    setTranStep(sim.tran_step);
    setTranStop(sim.tran_stop);
    setTemp(String(sim.temperature));
    setAcStart(sim.ac_fstart);
    setAcStop(sim.ac_fstop);
  }, [payload.project.id]);

  useEffect(() => {
    refreshNetlist(corner || undefined, analysis);
  }, [corner, analysis, payload.project.version]);

  const busy = runInfo?.status === "queued" || runInfo?.status === "running";

  return (
    <div className="panel-body">
      <div className="group">
        <div className="group-title">分析类型</div>
        <div className="seg">
          {(["op", "tran", "ac"] as const).map((a) => (
            <button key={a} className={analysis === a ? "on" : ""} onClick={() => setAnalysis(a)}>
              {a === "op" ? "OP 工作点" : a === "tran" ? "瞬态" : "AC 小信号"}
            </button>
          ))}
        </div>
      </div>

      <div className="group">
        {analysis === "tran" && (
          <>
            <label className="field"><span>步长 step</span>
              <input value={tranStep} onChange={(e) => setTranStep(e.target.value)} /></label>
            <label className="field"><span>终止时间 stop</span>
              <input value={tranStop} onChange={(e) => setTranStop(e.target.value)} /></label>
          </>
        )}
        {analysis === "ac" && (
          <>
            <label className="field"><span>起始频率</span>
              <input value={acStart} onChange={(e) => setAcStart(e.target.value)} /></label>
            <label className="field"><span>终止频率</span>
              <input value={acStop} onChange={(e) => setAcStop(e.target.value)} /></label>
            <div className="hint">AC 需要源上有 AC 幅度（源参数里的 ac 字段）。</div>
          </>
        )}
        <label className="field"><span>工艺角 corner</span>
          <select value={corner} onChange={(e) => setCorner(e.target.value)}>
            <option value="">（库默认）</option>
            {corners.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <label className="field"><span>温度 (°C)</span>
          <input value={temp} onChange={(e) => setTemp(e.target.value)} /></label>
      </div>

      <div className="row">
        <button
          className="primary"
          disabled={busy}
          onClick={() =>
            startRun(analysis, {
              tran_step: tranStep, tran_stop: tranStop,
              ac_fstart: acStart, ac_fstop: acStop,
              temperature: Number(temp) || 27, corner: corner || null,
            })
          }
        >
          {busy ? "仿真中…" : "运行仿真"}
        </button>
        {busy && <button className="danger" onClick={cancelRun}>终止</button>}
      </div>

      {runInfo && (
        <div className="status-box">
          <div className="kv"><span>状态</span>
            <b className={runInfo.status === "done" ? "ok" : runInfo.status === "failed" ? "err" : ""}>
              {runInfo.status}
            </b></div>
          {runInfo.error && <div className="err-text">{runInfo.error}</div>}
          {runInfo.snapshot && (
            <>
              <div className="kv"><span>绑定版本</span><b>v{runInfo.snapshot.doc_version}</b></div>
              <div className="kv"><span>工艺角 / 温度</span><b>{runInfo.snapshot.corner ?? "默认"} / {runInfo.snapshot.temperature}°C</b></div>
              <div className="kv"><span>网表哈希</span><b className="mono small">{runInfo.snapshot.netlist_hash.slice(0, 12)}</b></div>
              <div className="kv"><span>模型</span><b>{runInfo.snapshot.library_files.map((l) => l.name).join(", ") || "—"}</b></div>
              <div className="kv"><span>引擎</span><b>{runInfo.snapshot.ngspice_version}</b></div>
            </>
          )}
        </div>
      )}

      {result && (
        <div className="group">
          <div className="group-title">结果概览</div>
          <div className="kv"><span>分析</span><b>{result.analysis.toUpperCase()}</b></div>
          <div className="kv"><span>数据点</span><b>{result.scale.length}</b></div>
          <div className="kv"><span>向量</span><b>{result.vectors_returned} / {result.vectors_expected}</b></div>
          <div className="kv"><span>对应电路</span>
            <b className={result.is_current ? "ok" : "err"}>
              v{result.doc_version} {result.is_current ? "（当前电路）" : "（已过期）"}
            </b></div>
          {result.op && (
            <div className="op-table">
              <div className="group-title">工作点</div>
              <table>
                <thead><tr><th>节点</th><th>电压 (V)</th></tr></thead>
                <tbody>
                  {Object.entries(result.op.nodes).map(([id, n]) => (
                    <tr key={id}><td>{n.name}</td><td className="mono">{n.v.toFixed(5)}</td></tr>
                  ))}
                </tbody>
              </table>
              <table>
                <thead><tr><th>器件</th><th>电流</th><th>Vgs</th><th>Vth</th></tr></thead>
                <tbody>
                  {Object.entries(result.op.devices).map(([id, d]) => (
                    <tr key={id}>
                      <td>{d.name}</td>
                      <td className="mono">{d.i !== undefined ? fmtSI(d.i, "A", 3) : "—"}</td>
                      <td className="mono">{d.vgs !== undefined ? d.vgs.toFixed(3) : "—"}</td>
                      <td className="mono">{d.vth !== undefined ? d.vth.toFixed(3) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <div className="group grow">
        <div className="seg small">
          <button className={inner === "netlist" ? "on" : ""} onClick={() => setInner("netlist")}>网表</button>
          <button className={inner === "log" ? "on" : ""} onClick={() => setInner("log")}>日志</button>
        </div>
        {inner === "netlist" && netlist && (
          <>
            {netlist.errors.length > 0 && (
              <div className="err-text">网表错误：{netlist.errors.join("；")}</div>
            )}
            {netlist.warnings.length > 0 && (
              <div className="warn-text">警告：{netlist.warnings.slice(0, 4).join("；")}</div>
            )}
            <pre className="code">{netlist.text}</pre>
          </>
        )}
        {inner === "log" && <pre className="code">{log || "（暂无日志）"}</pre>}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* 历史 / 差异                                                         */
/* ------------------------------------------------------------------ */

export function HistoryPanel({ ctx }: { ctx: PanelCtx }) {
  const { history, diff, loadDiff, undo, redo, restore } = ctx;
  return (
    <div className="panel-body">
      <div className="row">
        <button onClick={undo}>撤销</button>
        <button onClick={redo}>重做</button>
      </div>
      <div className="group">
        <div className="group-title">版本历史</div>
        <ul className="history-list">
          {history.map((h) => (
            <li key={h.version} onClick={() => loadDiff(h.version)}>
              <div className="hist-line">
                <b>v{h.version}</b>
                <span className={"author " + h.author}>{h.author === "ai" ? "AI" : h.author === "human" ? "人" : h.author}</span>
                <span className="time">{h.ts.slice(5, 19).replace("T", " ")}</span>
              </div>
              <div className="hist-sum">{h.summary}</div>
            </li>
          ))}
        </ul>
      </div>
      {diff && (
        <div className="group">
          <div className="group-title">v{diff.from_version} → v{diff.to_version} 差异</div>
          <div className="diff-summary">{diff.summary}</div>
          <table className="diff-table">
            <tbody>
              {diff.devices.added.map((d: any) => (
                <tr key={d.id} className="add"><td>+ {d.name}</td><td>{d.type}</td></tr>
              ))}
              {diff.devices.removed.map((d: any) => (
                <tr key={d.id} className="del"><td>− {d.name}</td><td>{d.type}</td></tr>
              ))}
              {diff.devices.changed.map((d: any) => (
                <tr key={d.id} className="mod">
                  <td>{d.name}</td>
                  <td className="mono">
                    {Object.entries(d.changes).map(([k, v]: any) =>
                      k === "params"
                        ? Object.entries(v).map(([pk, pv]: any) => `${pk}: ${pv.from ?? "∅"} → ${pv.to ?? "∅"}`).join(", ")
                        : `${k}: ${JSON.stringify(v.from)} → ${JSON.stringify(v.to)}`,
                    ).join("; ")}
                  </td>
                </tr>
              ))}
              {diff.wires.added.length > 0 && (
                <tr className="add"><td>+ {diff.wires.added.length} 导线</td><td /></tr>
              )}
              {diff.wires.removed.length > 0 && (
                <tr className="del"><td>− {diff.wires.removed.length} 导线</td><td /></tr>
              )}
              {diff.labels.added.map((l: any) => (
                <tr key={l.id} className="add"><td>+ 标签 {l.text}</td><td /></tr>
              ))}
            </tbody>
          </table>
          <button onClick={() => restore(diff.from_version)}>恢复到这个版本</button>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* AI 面板                                                             */
/* ------------------------------------------------------------------ */

export function AiPanel({ ctx }: { ctx: PanelCtx }) {
  const { policy, setPolicy, payload, reload, toast } = ctx;
  const [examples, setExamples] = useState<{ endpoints: string[]; markdown: string } | null>(null);

  useEffect(() => {
    fetch("/api/ai/examples").then((r) => r.json()).then(setExamples).catch(() => {});
  }, []);

  const approve = async (id: string, ok: boolean) => {
    const r = await fetch(`/api/reviews/${id}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approve: ok }),
    });
    if (!r.ok) {
      toast("审阅失败：" + (await r.text()).slice(0, 200), "error");
    } else {
      toast(ok ? "已通过并应用" : "已拒绝");
      await reload();
    }
  };

  return (
    <div className="panel-body">
      <div className="group">
        <div className="group-title">AI 权限策略</div>
        {(["param", "topology", "meta"] as const).map((k) => (
          <div key={k} className="kv policy-row">
            <span>{k === "param" ? "参数修改" : k === "topology" ? "拓扑修改" : "工程设置"}</span>
            <div className="seg small">
              <button className={policy[k] === "auto" ? "on" : ""} onClick={() => setPolicy({ [k]: "auto" })}>自动</button>
              <button className={policy[k] === "review" ? "on" : ""} onClick={() => setPolicy({ [k]: "review" })}>审阅</button>
            </div>
          </div>
        ))}
        <div className="hint">参数类默认自动应用；拓扑类默认需人工审阅。审阅中的修改不会落盘。</div>
      </div>

      <div className="group">
        <div className="group-title">待审阅修改 ({payload.pending_reviews.length})</div>
        {payload.pending_reviews.length === 0 && <div className="hint">没有待审阅的修改</div>}
        {payload.pending_reviews.map((r) => (
          <div key={r.id} className="review-card">
            <div className="review-head">
              <b>{r.summary}</b>
              <span className="time">{r.created}</span>
            </div>
            <pre className="code small">{JSON.stringify(r.ops, null, 1)}</pre>
            <div className="row">
              <button className="primary" onClick={() => approve(r.id, true)}>通过并应用</button>
              <button onClick={() => approve(r.id, false)}>拒绝</button>
            </div>
          </div>
        ))}
      </div>

      <div className="group">
        <div className="group-title">AI 接口</div>
        <ul className="endpoint-list">
          {(examples?.endpoints ?? []).map((e) => <li key={e} className="mono">{e}</li>)}
        </ul>
        <div className="hint">
          所有接口与界面共用同一操作层。带 <code>base_version</code> 的提交若与当前版本不符会被拒绝（409），
          避免人和 AI 互相覆盖。
        </div>
        <pre className="code small">{`curl -X POST http://127.0.0.1:8017/api/ai/apply \\
  -H "Content-Type: application/json" \\
  -d '{"base_version": ${payload.project.version},
       "ops": [{"op":"update_device","device_id":"${payload.doc.devices[0]?.id ?? "dev_x"}",
                "params":{"w":"2u"}}]}'`}</pre>
        <div className="hint">完整示例见 docs/ai_api_examples.md 与 examples/ai_client.py</div>
      </div>
    </div>
  );
}
