import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  CircuitDoc,
  CircuitView,
  Device,
  Library,
  NetLabel,
  OpData,
  SymbolDef,
  Wire,
} from "./types";
import { SymbolShape } from "./SymbolView";
import {
  distToPolyline,
  fmtSI,
  hitDevice,
  pinPositions,
  rotate,
  snap,
  toWorld,
  type Transform,
} from "./geometry";

export type Tool =
  | { kind: "select" }
  | { kind: "place"; type: string; model?: { library_id: string; model: string; entry_id?: string } }
  | { kind: "wire" }
  | { kind: "label" };

export type Selection =
  | { kind: "device"; id: string }
  | { kind: "wire"; id: string }
  | { kind: "label"; id: string }
  | null;

interface Props {
  doc: CircuitDoc;
  view: CircuitView;
  symbols: Record<string, SymbolDef>;
  libraries: Library[];
  tool: Tool;
  setTool: (t: Tool) => void;
  selection: Selection;
  setSelection: (s: Selection) => void;
  transform: Transform;
  setTransform: (t: Transform) => void;
  apply: (ops: Record<string, unknown>[], note?: string) => Promise<any>;
  showOp: boolean;
  op: OpData | null;
  onMessage: (text: string, kind?: "info" | "error") => void;
}

interface DragState {
  id: string;
  startX: number;
  startY: number;
  origX: number;
  origY: number;
  moved: boolean;
}

export function Canvas(props: Props) {
  const {
    doc, view, symbols, tool, setTool, selection, setSelection,
    transform, setTransform, apply, showOp, op, onMessage,
  } = props;

  const svgRef = useRef<SVGSVGElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ w: 900, h: 600 });
  const [drag, setDrag] = useState<DragState | null>(null);
  const [dragPos, setDragPos] = useState<{ x: number; y: number } | null>(null);
  const [pan, setPan] = useState<{ sx: number; sy: number; ox: number; oy: number } | null>(null);
  const [wirePts, setWirePts] = useState<number[][]>([]);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [hoverPin, setHoverPin] = useState<{ x: number; y: number } | null>(null);

  // ---- 容器尺寸 ----
  useEffect(() => {
    if (!wrapRef.current) return;
    const el = wrapRef.current;
    const ro = new ResizeObserver(() => {
      setSize({ w: el.clientWidth, h: el.clientHeight });
    });
    ro.observe(el);
    setSize({ w: el.clientWidth, h: el.clientHeight });
    return () => ro.disconnect();
  }, []);

  // ---- 缩放（非 passive，才能 preventDefault）----
  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const factor = Math.exp(-e.deltaY * 0.0015);
      const k = Math.min(6, Math.max(0.15, transform.k * factor));
      const wx = (mx - transform.x) / transform.k;
      const wy = (my - transform.y) / transform.k;
      setTransform({ k, x: mx - wx * k, y: my - wy * k });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [transform, setTransform]);

  // ---- 导线绘制时的键盘 ----
  useEffect(() => {
    if (wirePts.length === 0) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setWirePts([]);
        setTool({ kind: "select" });
      } else if (e.key === "Enter") {
        void finishWire();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const screenToWorld = (e: { clientX: number; clientY: number }) => {
    const rect = svgRef.current!.getBoundingClientRect();
    return toWorld({ x: e.clientX - rect.left, y: e.clientY - rect.top }, transform);
  };

  const allPins = useMemo(() => {
    const out: { x: number; y: number; dev: Device; pin: string }[] = [];
    for (const d of doc.devices) {
      const def = symbols[d.type];
      if (!def) continue;
      const pos = pinPositions(d, def);
      for (const [pin, xy] of Object.entries(pos)) {
        out.push({ x: xy[0], y: xy[1], dev: d, pin });
      }
    }
    return out;
  }, [doc.devices, symbols]);

  const nearestPin = (wx: number, wy: number, tol = 9) => {
    let best: { x: number; y: number; pin: string } | null = null;
    let bd = tol;
    for (const p of allPins) {
      const d = Math.hypot(p.x - wx, p.y - wy);
      if (d < bd) {
        bd = d;
        best = { x: p.x, y: p.y, pin: `${p.dev.name}.${p.pin}` };
      }
    }
    return best;
  };

  const hitDeviceAt = (wx: number, wy: number): Device | null => {
    for (let i = doc.devices.length - 1; i >= 0; i--) {
      const d = doc.devices[i];
      const def = symbols[d.type];
      if (def && hitDevice(d, def, wx, wy, 4)) return d;
    }
    return null;
  };

  // 点击器件名/参数文字也应选中该器件（否则要点到符号本体才行）
  const hitDeviceLabel = (wx: number, wy: number): Device | null => {
    for (let i = doc.devices.length - 1; i >= 0; i--) {
      const d = doc.devices[i];
      const def = symbols[d.type];
      if (!def) continue;
      const lp = deviceLabel(d, def);
      const w = Math.max(40, 7.2 * Math.max(d.name.length, 10));
      if (wx >= lp.x - 4 && wx <= lp.x + w && wy >= lp.y - 12 && wy <= lp.y + 30) return d;
    }
    return null;
  };

  const hitWireAt = (wx: number, wy: number): Wire | null => {
    let best: Wire | null = null;
    let bd = 7 / transform.k;
    for (const w of doc.wires) {
      const d = distToPolyline(wx, wy, w.points);
      if (d < bd) {
        bd = d;
        best = w;
      }
    }
    return best;
  };

  const hitLabelAt = (wx: number, wy: number): NetLabel | null => {
    for (const l of doc.labels) {
      if (Math.abs(l.x - wx) < 26 / transform.k && Math.abs(l.y - wy) < 12 / transform.k) return l;
    }
    return null;
  };

  // ---- 指针 ----
  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    const w = screenToWorld(e);
    if (e.button === 1 || (e.button === 0 && e.altKey)) {
      e.preventDefault();
      setPan({ sx: e.clientX, sy: e.clientY, ox: transform.x, oy: transform.y });
      (e.target as Element).setPointerCapture?.(e.pointerId);
      return;
    }
    if (e.button !== 0) return;

    if (tool.kind === "place") {
      void placeDevice(tool.type, snap(w.x), snap(w.y));
      return;
    }

    if (tool.kind === "label") {
      const pin = nearestPin(w.x, w.y);
      const onWire = hitWireAt(w.x, w.y);
      if (!pin && !onWire) {
        onMessage("网名标签必须放在导线或引脚上", "error");
        return;
      }
      const x = pin ? pin.x : snap(w.x);
      const y = pin ? pin.y : snap(w.y);
      const text = window.prompt("网名（SPICE 节点名）", "OUT");
      if (text && text.trim()) {
        void apply([{ op: "add_label", text: text.trim(), x, y }]);
      }
      return;
    }

    if (tool.kind === "wire") {
      const pin = nearestPin(w.x, w.y);
      const px = pin ? pin.x : snap(w.x);
      const py = pin ? pin.y : snap(w.y);
      const pts = [...wirePts];
      if (pts.length === 0) {
        pts.push([px, py]);
      } else {
        const last = pts[pts.length - 1];
        if (Math.abs(last[0] - px) > 1e-6 && Math.abs(last[1] - py) > 1e-6) {
          // 自动插入折点，保持正交走线
          if (Math.abs(px - last[0]) >= Math.abs(py - last[1])) pts.push([px, last[1]]);
          else pts.push([last[0], py]);
        }
        if (Math.abs(pts[pts.length - 1][0] - px) > 1e-6 || Math.abs(pts[pts.length - 1][1] - py) > 1e-6) {
          pts.push([px, py]);
        }
      }
      // 落在引脚上则结束本段
      if (pin && pts.length >= 2) {
        void commitWire(pts);
      } else {
        setWirePts(pts);
      }
      return;
    }

    // select 工具
    const pin = nearestPin(w.x, w.y, 7);
    if (pin) {
      // 从引脚开始拉线
      setWirePts([[pin.x, pin.y]]);
      setTool({ kind: "wire" });
      return;
    }
    const dev = hitDeviceAt(w.x, w.y) ?? hitDeviceLabel(w.x, w.y);
    if (dev) {
      setSelection({ kind: "device", id: dev.id });
      if (!dev.locked) {
        setDrag({
          id: dev.id, startX: w.x, startY: w.y,
          origX: dev.layout.x, origY: dev.layout.y, moved: false,
        });
      }
      return;
    }
    const wire = hitWireAt(w.x, w.y);
    if (wire) {
      setSelection({ kind: "wire", id: wire.id });
      return;
    }
    const lb = hitLabelAt(w.x, w.y);
    if (lb) {
      setSelection({ kind: "label", id: lb.id });
      return;
    }
    setSelection(null);
  };

  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (pan) {
      setTransform({
        ...transform,
        x: pan.ox + (e.clientX - pan.sx),
        y: pan.oy + (e.clientY - pan.sy),
      });
      return;
    }
    const w = screenToWorld(e);
    setCursor({ x: w.x, y: w.y });
    if (tool.kind === "wire") {
      const pin = nearestPin(w.x, w.y);
      setHoverPin(pin ? { x: pin.x, y: pin.y } : null);
    }
    if (drag) {
      const dx = w.x - drag.startX;
      const dy = w.y - drag.startY;
      if (Math.abs(dx) > 1 || Math.abs(dy) > 1) {
        setDrag({ ...drag, moved: true });
        setDragPos({ x: snap(drag.origX + dx), y: snap(drag.origY + dy) });
      }
    }
  };

  const onPointerUp = async (e: React.PointerEvent<SVGSVGElement>) => {
    if (pan) {
      setPan(null);
      return;
    }
    if (drag && drag.moved && dragPos) {
      const id = drag.id;
      const x = dragPos.x;
      const y = dragPos.y;
      setDrag(null);
      setDragPos(null);
      await apply([{ op: "move_device", device_id: id, x, y }]);
      return;
    }
    setDrag(null);
    setDragPos(null);
  };

  const placeDevice = async (type: string, x: number, y: number) => {
    const def = symbols[type];
    const params: Record<string, string> = {};
    for (const [k, spec] of Object.entries(def.params)) {
      if (spec.kind === "enum" || spec.group) continue;
      if (spec.default !== undefined) params[k] = spec.default;
    }
    const op: Record<string, unknown> = {
      op: "add_device", type, params, layout: { x, y, rot: 0, mirror: false },
    };
    if (def.needs_model) {
      if (props.tool.kind === "place" && props.tool.model) {
        op.model = props.tool.model;
      } else {
      const lib = props.libraries.find((l) =>
        l.descriptor.devices.some((d) => d.model_kind === (def.model_kind ?? "nmos")),
      );
      const entry = lib?.descriptor.devices.find((d) => d.model_kind === (def.model_kind ?? "nmos"));
      if (!lib || !entry) {
        onMessage("没有可用的工艺库模型，请先在库面板注册模型文件", "error");
        return;
      }
      op.model = { library_id: lib.id, model: entry.model, entry_id: entry.entry_id };
      }
    }
    const r = await apply([op]);
    if (r?.status === "applied" && r.created) {
      const ids = Object.keys(r.created);
      if (ids.length) setSelection({ kind: "device", id: ids[0] });
    }
  };

  const commitWire = async (pts: number[][]) => {
    setWirePts([]);
    setHoverPin(null);
    if (pts.length < 2) return;
    await apply([{ op: "add_wire", points: pts }]);
  };

  const finishWire = async () => {
    if (wirePts.length >= 2) {
      await commitWire(wirePts);
    } else {
      setWirePts([]);
    }
  };

  // ---- 视图自适应 ----
  const fit = useCallback(() => {
    const xs: number[] = [];
    const ys: number[] = [];
    for (const p of allPins) {
      xs.push(p.x);
      ys.push(p.y);
    }
    for (const w of doc.wires) for (const p of w.points) {
      xs.push(p[0]);
      ys.push(p[1]);
    }
    if (!xs.length) {
      setTransform({ x: size.w / 2, y: size.h / 2, k: 1 });
      return;
    }
    const pad = 80;
    const minX = Math.min(...xs) - pad;
    const maxX = Math.max(...xs) + pad;
    const minY = Math.min(...ys) - pad;
    const maxY = Math.max(...ys) + pad;
    const k = Math.min(size.w / (maxX - minX), size.h / (maxY - minY), 2.2);
    setTransform({
      k,
      x: size.w / 2 - ((minX + maxX) / 2) * k,
      y: size.h / 2 - ((minY + maxY) / 2) * k,
    });
  }, [allPins, doc.wires, size, setTransform]);

  useEffect(() => {
    if (doc.devices.length || doc.wires.length) {
      // 初次加载自动适配
      fit();
    } else {
      setTransform({ x: size.w / 2, y: size.h / 2, k: 1 });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.name]);

  // ---- 网格 ----
  const gridLines = useMemo(() => {
    const step = transform.k > 1.4 ? 10 : transform.k > 0.6 ? 50 : 100;
    const x0 = -transform.x / transform.k;
    const y0 = -transform.y / transform.k;
    const x1 = x0 + size.w / transform.k;
    const y1 = y0 + size.h / transform.k;
    const vx: number[] = [];
    const vy: number[] = [];
    for (let x = Math.floor(x0 / step) * step; x < x1; x += step) vx.push(x);
    for (let y = Math.floor(y0 / step) * step; y < y1; y += step) vy.push(y);
    return { vx, vy, x0, y0, x1, y1, step };
  }, [transform, size]);

  const selId = selection?.id;

  const deviceLabel = (d: Device, def: SymbolDef) => {
    if (d.type === "K") return { x: d.layout.x + 22, y: d.layout.y + 4 };
    const pos = pinPositions(d, def);
    // 用"相对器件中心的偏移"和本体半宽比较；拿绝对坐标跟常量取 max 会把标签钉在原点附近
    const xs = Object.values(pos).map((p) => p[0] - d.layout.x);
    const ys = Object.values(pos).map((p) => p[1] - d.layout.y);
    const halfW: Record<string, number> = { R: 10, C: 17, L: 10, V: 17, I: 17, NMOS: 8, PMOS: 8, GND: 15 };
    const dx = Math.max(Math.max(...xs), halfW[d.type] ?? 10) + 10;
    const dy = Math.min(...ys) + 14;
    return { x: d.layout.x + dx, y: d.layout.y + dy };
  };

  return (
    <div className="canvas-wrap" ref={wrapRef}>
      <svg
        ref={svgRef}
        width={size.w}
        height={size.h}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => { setCursor(null); setHoverPin(null); }}
        onDoubleClick={() => { if (tool.kind === "wire") void finishWire(); }}
        onContextMenu={(e) => { e.preventDefault(); setWirePts([]); }}
        style={{ cursor: pan ? "grabbing" : tool.kind === "select" ? "default" : "crosshair" }}
      >
        <rect x={0} y={0} width={size.w} height={size.h} fill="#fbfbfd" />
        <g transform={`translate(${transform.x},${transform.y}) scale(${transform.k})`}>
          {/* 网格 */}
          <g stroke={gridLines.step === 10 ? "#e8eaf0" : "#dfe3ec"} strokeWidth={1}>
            {gridLines.vx.map((x) => (
              <line key={`vx${x}`} x1={x} y1={gridLines.y0} x2={x} y2={gridLines.y1} vectorEffect="non-scaling-stroke" />
            ))}
            {gridLines.vy.map((y) => (
              <line key={`vy${y}`} x1={gridLines.x0} y1={y} x2={gridLines.x1} y2={y} vectorEffect="non-scaling-stroke" />
            ))}
          </g>

          {/* 导线 */}
          {doc.wires.map((w) => {
            const sel = selection?.kind === "wire" && selId === w.id;
            return (
              <polyline
                key={w.id}
                points={w.points.map((p) => p.join(",")).join(" ")}
                fill="none"
                stroke={sel ? "#f59e0b" : "#1d4ed8"}
                strokeWidth={sel ? 2.2 : 1.3}
                strokeLinecap="round"
                strokeLinejoin="round"
                vectorEffect="non-scaling-stroke"
                style={{ cursor: "pointer" }}
              />
            );
          })}

          {/* 节点圆点：只出现在真正连上的位置 */}
          {view.junctions.map((j, i) => (
            <circle key={i} cx={j[0]} cy={j[1]} r={Math.max(2.2, 3.0 / transform.k)} fill="#1d4ed8" />
          ))}

          {/* 器件 */}
          {doc.devices.map((d) => {
            const def = symbols[d.type];
            if (!def) return null;
            const sel = selection?.kind === "device" && selId === d.id;
            const isDrag = drag?.id === d.id && dragPos;
            const x = isDrag ? dragPos!.x : d.layout.x;
            const y = isDrag ? dragPos!.y : d.layout.y;
            const lp = deviceLabel({ ...d, layout: { ...d.layout, x, y } }, def);
            const p0 = d.type === "K" ? {} : pinPositions({ ...d, layout: { ...d.layout, x, y } }, def);
            return (
              <g key={d.id}>
                <g transform={`translate(${x},${y}) rotate(${d.layout.rot}) scale(${d.layout.mirror ? -1 : 1},1)`}>
                  <SymbolShape def={def} color={sel ? "#f59e0b" : "#111827"} />
                </g>
                {/* 引脚 */}
                {Object.entries(p0).map(([pin, xy]) => (
                  <circle
                    key={pin}
                    cx={xy[0]}
                    cy={xy[1]}
                    r={Math.max(1.4, 2.2 / transform.k)}
                    fill="#fff"
                    stroke={sel ? "#f59e0b" : "#6b7280"}
                    strokeWidth={1}
                    vectorEffect="non-scaling-stroke"
                  />
                ))}
                <text x={lp.x} y={lp.y} fontSize={11} fill={sel ? "#b45309" : "#111827"} style={{ userSelect: "none" }}>
                  {d.name}
                </text>
                <text x={lp.x} y={lp.y + 13} fontSize={10} fill="#4b5563" style={{ userSelect: "none" }}>
                  {primaryLabel(d)}
                </text>
                {sel && (
                  <rect
                    x={Math.min(...Object.values(p0).map((p) => p[0])) - 10}
                    y={Math.min(...Object.values(p0).map((p) => p[1])) - 10}
                    width={Math.max(...Object.values(p0).map((p) => p[0])) - Math.min(...Object.values(p0).map((p) => p[0])) + 20}
                    height={Math.max(...Object.values(p0).map((p) => p[1])) - Math.min(...Object.values(p0).map((p) => p[1])) + 20}
                    fill="none"
                    stroke="#f59e0b"
                    strokeDasharray="4 3"
                    strokeWidth={1}
                    vectorEffect="non-scaling-stroke"
                  />
                )}
                {showOp && op?.devices?.[d.id] && (
                  <text
                    x={lp.x} y={lp.y + 26} fontSize={10} fill="#0f766e"
                    style={{ userSelect: "none", paintOrder: "stroke", stroke: "#fbfbfd", strokeWidth: 3 }}
                  >
                    {opText(op.devices[d.id])}
                  </text>
                )}
              </g>
            );
          })}

          {/* 网名标签 */}
          {doc.labels.map((l) => {
            const sel = selection?.kind === "label" && selId === l.id;
            return (
              <g key={l.id} style={{ cursor: "pointer" }}>
                <rect
                  x={l.x - 3} y={l.y - 3} width={6} height={6}
                  fill={sel ? "#f59e0b" : "#1d4ed8"} transform={`rotate(45 ${l.x} ${l.y})`}
                />
                <text
                  x={l.x + 8} y={l.y - 4} fontSize={11}
                  fill={sel ? "#b45309" : "#1d4ed8"} fontWeight={600}
                  style={{ userSelect: "none", paintOrder: "stroke", stroke: "#fbfbfd", strokeWidth: 3 }}
                >
                  {l.text}
                </text>
              </g>
            );
          })}

          {/* OP 节点电压 */}
          {showOp && op && view.nets.map((n) => {
            if (n.is_ground) return null;
            const v = op.nodes?.[n.id];
            if (!v) return null;
            const p = n.pins[0];
            if (!p) return null;
            return (
              <text
                key={n.id} x={p.x + 6} y={p.y - 7} fontSize={10} fill="#b91c1c"
                style={{ userSelect: "none", paintOrder: "stroke", stroke: "#fbfbfd", strokeWidth: 3 }}
              >
                {v.v.toFixed(4)} V
              </text>
            );
          })}

          {/* 走线预览 */}
          {tool.kind === "wire" && wirePts.length > 0 && (
            <>
              <polyline
                points={[...wirePts, ...(cursor ? [[cursor.x, cursor.y]] : [])].map((p) => p.join(",")).join(" ")}
                fill="none" stroke="#0ea5e9" strokeWidth={2} strokeDasharray="5 4"
                vectorEffect="non-scaling-stroke"
              />
              {wirePts.map((p, i) => (
                <circle key={i} cx={p[0]} cy={p[1]} r={Math.max(2, 3 / transform.k)} fill="#0ea5e9" />
              ))}
              {hoverPin && (
                <circle cx={hoverPin.x} cy={hoverPin.y} r={Math.max(5, 7 / transform.k)}
                  fill="none" stroke="#0ea5e9" strokeWidth={2} vectorEffect="non-scaling-stroke" />
              )}
            </>
          )}

          {/* 放置预览 */}
          {tool.kind === "place" && cursor && (
            <circle cx={snap(cursor.x)} cy={snap(cursor.y)} r={Math.max(3, 4 / transform.k)} fill="#f59e0b" opacity={0.7} />
          )}
        </g>
      </svg>

      <div className="canvas-tools">
        <button onClick={fit} title="适应窗口 (F)">适应</button>
        <span className="zoom-label">{Math.round(transform.k * 100)}%</span>
        <button onClick={() => setTransform({ ...transform, k: Math.min(6, transform.k * 1.25) })}>＋</button>
        <button onClick={() => setTransform({ ...transform, k: Math.max(0.15, transform.k / 1.25) })}>－</button>
      </div>

      {tool.kind === "wire" && (
        <div className="hint-bar">
          点击放置折点 · 点在引脚上结束 · 双击/Enter 完成 · Esc 取消
        </div>
      )}
      {tool.kind === "place" && (
        <div className="hint-bar">点击画布放置 {symbols[tool.type]?.label} · Esc 退出</div>
      )}
      {tool.kind === "label" && (
        <div className="hint-bar">点击导线或引脚放置网名 · Esc 退出</div>
      )}
    </div>
  );
}

function primaryLabel(d: Device): string {
  if (d.type === "K") return `${d.params.l1 ?? "L1"} ↔ ${d.params.l2 ?? "L2"}  k=${d.params.k ?? "?"}`;
  if (d.source_expr) return d.source_expr.length > 96 ? `${d.source_expr.slice(0, 93)}...` : d.source_expr;
  switch (d.type) {
    case "R":
      return d.params.r ?? "";
    case "C":
      return d.params.c ?? "";
    case "L":
      return d.params.l ?? "";
    case "V":
    case "I": {
      const wf = d.params.waveform ?? "dc";
      if (wf === "pulse") return `PULSE ${d.params.v1 ?? 0}→${d.params.v2 ?? 0}`;
      if (wf === "sin") return `SIN ${d.params.va ?? 0}@${d.params.freq ?? 0}`;
      return `DC ${d.params.dc ?? 0}`;
    }
    case "NMOS":
    case "PMOS":
      return `${d.params.w ?? "?"}/${d.params.l ?? "?"}`;
    default:
      return "";
  }
}

function opText(x: { i?: number; vgs?: number; vds?: number; vth?: number }): string {
  const parts: string[] = [];
  if (x.i !== undefined) parts.push(`I=${fmtSI(x.i, "A", 3)}`);
  if (x.vgs !== undefined) parts.push(`Vgs=${x.vgs.toFixed(2)}`);
  if (x.vth !== undefined) parts.push(`Vth=${x.vth.toFixed(2)}`);
  return parts.join(" ");
}
