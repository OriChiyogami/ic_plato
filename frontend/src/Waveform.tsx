import { useEffect, useMemo, useRef, useState } from "react";
import type { RunResult, Series } from "./types";
import { fmtSI } from "./geometry";

const COLORS = [
  "#e11d48", "#2563eb", "#059669", "#d97706", "#7c3aed",
  "#0891b2", "#be185d", "#4d7c0f", "#c2410c", "#1e40af",
];

interface Props {
  result: RunResult;
  height?: number;
  stale?: boolean;
  chosen: Set<string>;
  setChosen: (s: Set<string>) => void;
}

interface Box {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

export function Waveform({ result, height = 300, stale, chosen, setChosen }: Props) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [w, setW] = useState(900);

  const [box, setBox] = useState<Box | null>(null);
  const [curA, setCurA] = useState<number | null>(null);
  const [curB, setCurB] = useState<number | null>(null);
  const [db, setDb] = useState(false);
  const [drag, setDrag] = useState<{ sx: number; sy: number; box: Box } | null>(null);

  const isAC = result.analysis === "ac";
  const multi = isAC && db;

  useEffect(() => {
    if (!wrapRef.current) return;
    const el = wrapRef.current;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    setBox(null);
    setCurA(null);
    setCurB(null);
  }, [result.run_id]);

  const selected = useMemo(
    () => result.series.filter((s) => chosen.has(s.expr)),
    [result.series, chosen],
  );

  const active = selected.filter((s) => s.values.length > 0);
  const pts = result.scale.length;
  const step = Math.max(1, Math.ceil(pts / 4000));

  const autoBox = (): Box => {
    const xs = result.scale;
    let x0 = xs.length ? xs[0] : 0;
    let x1 = xs.length ? xs[xs.length - 1] : 1;
    if (isAC) {
      x0 = Math.max(x0, 1e-9);
      x1 = Math.max(x1, x0 * 10);
    }
    if (x1 - x0 < 1e-18) x1 = x0 + 1;
    let y0 = Infinity;
    let y1 = -Infinity;
    for (const s of active) {
      for (let i = 0; i < s.values.length; i += step) {
        let v = s.values[i];
        if (isAC && db) v = 20 * Math.log10(Math.max(v, 1e-12));
        if (!isFinite(v)) continue;
        if (v < y0) y0 = v;
        if (v > y1) y1 = v;
      }
    }
    if (!isFinite(y0) || !isFinite(y1)) {
      y0 = -1;
      y1 = 1;
    }
    if (Math.abs(y1 - y0) < 1e-12) {
      y0 -= 0.5;
      y1 += 0.5;
    }
    const pad = (y1 - y0) * 0.08;
    return { x0, x1, y0: y0 - pad, y1: y1 + pad };
  };

  const bx = box ?? autoBox();
  const M = { l: 58, r: 12, t: 10, b: 26 };
  const pw = Math.max(50, w - M.l - M.r);
  const ph = Math.max(50, height - M.t - M.b);

  const X = (v: number) => {
    if (isAC) {
      const a = Math.log10(Math.max(v, 1e-12));
      const b0 = Math.log10(Math.max(bx.x0, 1e-12));
      const b1 = Math.log10(Math.max(bx.x1, 1e-12));
      return M.l + ((a - b0) / (b1 - b0 || 1)) * pw;
    }
    return M.l + ((v - bx.x0) / (bx.x1 - bx.x0 || 1)) * pw;
  };
  const Y = (v: number) => M.t + ph - ((v - bx.y0) / (bx.y1 - bx.y0 || 1)) * ph;

  const ticksX = useMemo(() => {
    const out: number[] = [];
    const n = 6;
    if (isAC) {
      const a = Math.log10(Math.max(bx.x0, 1e-12));
      const b = Math.log10(Math.max(bx.x1, 1e-12));
      for (let i = 0; i <= n; i++) out.push(Math.pow(10, a + ((b - a) * i) / n));
    } else {
      for (let i = 0; i <= n; i++) out.push(bx.x0 + ((bx.x1 - bx.x0) * i) / n);
    }
    return out;
  }, [bx, isAC]);

  const ticksY = useMemo(() => {
    const out: number[] = [];
    for (let i = 0; i <= 4; i++) out.push(bx.y0 + ((bx.y1 - bx.y0) * i) / 4);
    return out;
  }, [bx]);

  const valueAt = (s: Series, t: number): number | null => {
    const xs = result.scale;
    if (!xs.length) return null;
    let lo = 0;
    let hi = xs.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (xs[mid] < t) lo = mid;
      else hi = mid;
    }
    const i = Math.abs(xs[lo] - t) < Math.abs(xs[hi] - t) ? lo : hi;
    const v = s.values[i];
    return v === undefined ? null : v;
  };

  const onWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const rect = svgRef.current!.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const fx = (mx - M.l) / pw;
    const fy = 1 - (my - M.t) / ph;
    if (fx < 0 || fx > 1) return;
    const factor = e.deltaY > 0 ? 1.15 : 1 / 1.15;
    let nb: Box;
    if (e.shiftKey) {
      const yc = bx.y0 + fy * (bx.y1 - bx.y0);
      nb = {
        ...bx,
        y0: yc + (bx.y0 - yc) * factor,
        y1: yc + (bx.y1 - yc) * factor,
      };
    } else if (isAC) {
      const a = Math.log10(bx.x0);
      const b = Math.log10(bx.x1);
      const xc = a + fx * (b - a);
      nb = {
        ...bx,
        x0: Math.pow(10, xc + (a - xc) * factor),
        x1: Math.pow(10, xc + (b - xc) * factor),
      };
    } else {
      const xc = bx.x0 + fx * (bx.x1 - bx.x0);
      nb = {
        ...bx,
        x0: xc + (bx.x0 - xc) * factor,
        x1: xc + (bx.x1 - xc) * factor,
      };
    }
    setBox(nb);
  };

  const onDown = (e: React.MouseEvent) => {
    const rect = svgRef.current!.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    if (mx < M.l || mx > M.l + pw || my < M.t || my > M.t + ph) return;
    if (e.button === 1 || e.altKey) {
      setDrag({ sx: mx, sy: my, box: bx });
      return;
    }
    const fx = (mx - M.l) / pw;
    const t = isAC
      ? Math.pow(10, Math.log10(bx.x0) + fx * (Math.log10(bx.x1) - Math.log10(bx.x0)))
      : bx.x0 + fx * (bx.x1 - bx.x0);
    if (e.shiftKey) setCurB(t);
    else setCurA(t);
  };

  const onMove = (e: React.MouseEvent) => {
    if (!drag) return;
    const rect = svgRef.current!.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const dx = ((mx - drag.sx) / pw) * (drag.box.x1 - drag.box.x0);
    const dy = ((my - drag.sy) / ph) * (drag.box.y1 - drag.box.y0);
    setBox({
      x0: drag.box.x0 - dx,
      x1: drag.box.x1 - dx,
      y0: drag.box.y0 + dy,
      y1: drag.box.y1 + dy,
    });
  };

  const unit = isAC ? "Hz" : result.analysis === "tran" ? "s" : "";
  const yUnit = isAC && db ? "dB" : "V";

  const readout = (t: number | null) =>
    t === null ? null : (
      <table className="cursor-table">
        <thead>
          <tr>
            <th>{isAC ? "f" : "t"}</th>
            <th>值</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>{fmtSI(t, unit, 4)}</td>
            <td />
          </tr>
          {selected.map((s) => {
            const v = valueAt(s, t);
            return (
              <tr key={s.expr}>
                <td style={{ color: colorOf(result, s.expr) }}>{s.label}</td>
                <td>{v === null ? "—" : isAC && db ? `${(20 * Math.log10(Math.max(v, 1e-12))).toFixed(2)} dB` : fmtSI(v, yUnit, 5)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    );

  return (
    <div className="wave-panel">
      <div className="wave-side">
        <div className="wave-side-head">
          <span>信号</span>
          <button onClick={() => setBox(null)}>自适应</button>
          {isAC && (
            <button className={db ? "on" : ""} onClick={() => setDb(!db)}>dB</button>
          )}
        </div>
        <div className="series-list">
          {result.series.map((s) => {
            const on = chosen.has(s.expr);
            return (
              <label key={s.expr} className={"series-item" + (on ? " on" : "")}>
                <input
                  type="checkbox"
                  checked={on}
                  onChange={() => {
                    const next = new Set(chosen);
                    if (on) next.delete(s.expr);
                    else next.add(s.expr);
                    setChosen(next);
                    setBox(null);
                  }}
                />
                <span className="swatch" style={{ background: colorOf(result, s.expr) }} />
                <span className="series-name">{s.label}</span>
                {s.complex && <span className="badge">AC</span>}
              </label>
            );
          })}
        </div>
      </div>
      <div className="wave-main" ref={wrapRef}>
        {stale && <div className="stale-banner">⚠ 该结果对应的电路版本已过期，不代表当前电路</div>}
        <svg
          ref={svgRef}
          width={w}
          height={height}
          onWheel={onWheel}
          onMouseDown={onDown}
          onMouseMove={onMove}
          onMouseUp={() => setDrag(null)}
          onMouseLeave={() => setDrag(null)}
          style={{ cursor: drag ? "grabbing" : "crosshair" }}
        >
          <rect x={M.l} y={M.t} width={pw} height={ph} fill="#fff" stroke="#e5e7eb" />
          {ticksY.map((v, i) => (
            <g key={`y${i}`}>
              <line x1={M.l} x2={M.l + pw} y1={Y(v)} y2={Y(v)} stroke="#f1f3f7" vectorEffect="non-scaling-stroke" />
              <text x={M.l - 6} y={Y(v) + 3} fontSize={10} textAnchor="end" fill="#6b7280">
                {isAC ? Math.abs(v).toPrecision(3) : v.toPrecision(3)}
              </text>
            </g>
          ))}
          {ticksX.map((v, i) => (
            <g key={`x${i}`}>
              <line x1={X(v)} x2={X(v)} y1={M.t} y2={M.t + ph} stroke="#f1f3f7" vectorEffect="non-scaling-stroke" />
              <text x={X(v)} y={M.t + ph + 15} fontSize={10} textAnchor="middle" fill="#6b7280">
                {fmtSI(v, unit, 3)}
              </text>
            </g>
          ))}
          <line x1={M.l} x2={M.l + pw} y1={M.t + ph} y2={M.t + ph} stroke="#9ca3af" vectorEffect="non-scaling-stroke" />
          <line x1={M.l} x2={M.l} y1={M.t} y2={M.t + ph} stroke="#9ca3af" vectorEffect="non-scaling-stroke" />

          {active.map((s) => {
            const d: string[] = [];
            for (let i = 0; i < s.values.length; i += step) {
              let v = s.values[i];
              if (isAC && db) v = 20 * Math.log10(Math.max(v, 1e-12));
              if (!isFinite(v)) continue;
              const x = X(result.scale[i]);
              const y = Y(v);
              d.push(`${d.length === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`);
            }
            return (
              <path
                key={s.expr}
                d={d.join(" ")}
                fill="none"
                stroke={colorOf(result, s.expr)}
                strokeWidth={1.0}
                vectorEffect="non-scaling-stroke"
                opacity={0.95}
              />
            );
          })}

          {[curA, curB].map((c, i) =>
            c === null ? null : (
              <g key={i}>
                <line x1={X(c)} x2={X(c)} y1={M.t} y2={M.t + ph}
                  stroke={i === 0 ? "#111827" : "#7c3aed"} strokeWidth={1} strokeDasharray="4 3"
                  vectorEffect="non-scaling-stroke" />
                <text x={X(c) + 4} y={M.t + 12} fontSize={10} fill={i === 0 ? "#111827" : "#7c3aed"}>
                  {i === 0 ? "A" : "B"} {fmtSI(c, unit, 4)}
                </text>
              </g>
            ),
          )}
        </svg>
        <div className="cursor-row">
          <div>{readout(curA)}</div>
          <div>{readout(curB)}</div>
        </div>
      </div>
    </div>
  );
}

function colorOf(result: RunResult, expr: string): string {
  const idx = result.series.findIndex((s) => s.expr === expr);
  return COLORS[(idx + COLORS.length) % COLORS.length];
}
