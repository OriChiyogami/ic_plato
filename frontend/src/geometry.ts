import type { Device, Layout, SymbolDef } from "./types";

export interface Transform {
  x: number;
  y: number;
  k: number;
}

export const GRID = 10;

export function snap(v: number, g = GRID): number {
  return Math.round(v / g) * g;
}

export function toWorld(p: { x: number; y: number }, t: Transform): { x: number; y: number } {
  return { x: (p.x - t.x) / t.k, y: (p.y - t.y) / t.k };
}

export function rotate(x: number, y: number, deg: number): [number, number] {
  const th = (deg * Math.PI) / 180;
  const c = Math.cos(th);
  const s = Math.sin(th);
  return [x * c - y * s, x * s + y * c];
}

export function localOf(wx: number, wy: number, lay: Layout): [number, number] {
  let dx = wx - lay.x;
  let dy = wy - lay.y;
  const [rx, ry] = rotate(dx, dy, -lay.rot);
  return [lay.mirror ? -rx : rx, ry];
}

export function pinPositions(dev: Device, def: SymbolDef): Record<string, [number, number]> {
  const out: Record<string, [number, number]> = {};
  for (const [name, px, py] of def.pins) {
    let lx = dev.layout.mirror ? -px : px;
    const [rx, ry] = rotate(lx, py, dev.layout.rot);
    out[name] = [dev.layout.x + rx, dev.layout.y + ry];
  }
  return out;
}

const BODY: Record<string, [number, number]> = {
  R: [20, 36],
  C: [20, 36],
  L: [20, 36],
  V: [20, 36],
  I: [20, 36],
  NMOS: [46, 46],
  PMOS: [46, 46],
  GND: [20, 30],
  K: [30, 20],
};

export function hitDevice(dev: Device, def: SymbolDef, wx: number, wy: number, tol = 6): boolean {
  const [lx, ly] = localOf(wx, wy, dev.layout);
  const [hw, hh] = BODY[dev.type] ?? [20, 30];
  if (Math.abs(lx) <= hw + tol && Math.abs(ly) <= hh + tol) return true;
  // 引脚附近也算命中
  for (const [, px, py] of def.pins) {
    if (Math.hypot(lx - px, ly - py) <= 10) return true;
  }
  return false;
}

export function distToSegment(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number {
  const dx = bx - ax;
  const dy = by - ay;
  const L2 = dx * dx + dy * dy;
  if (L2 < 1e-9) return Math.hypot(px - ax, py - ay);
  let t = ((px - ax) * dx + (py - ay) * dy) / L2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

export function distToPolyline(px: number, py: number, pts: number[][]): number {
  let best = Infinity;
  for (let i = 0; i < pts.length - 1; i++) {
    const d = distToSegment(px, py, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]);
    if (d < best) best = d;
  }
  return best;
}

export function fmtSI(v: number | undefined | null, unit = "", digits = 4): string {
  if (v === undefined || v === null || !isFinite(v)) return "—";
  const a = Math.abs(v);
  const table: [number, string][] = [
    [1e9, "G"],
    [1e6, "M"],
    [1e3, "k"],
    [1, ""],
    [1e-3, "m"],
    [1e-6, "µ"],
    [1e-9, "n"],
    [1e-12, "p"],
    [1e-15, "f"],
  ];
  if (a === 0) return `0 ${unit}`.trim();
  for (const [mul, pre] of table) {
    if (a >= mul * 0.9999) {
      const q = v / mul;
      return `${q.toPrecision(digits)} ${pre}${unit}`.trim();
    }
  }
  return `${v.toExponential(3)} ${unit}`.trim();
}

/** Same elbow for the rubber band and its committed waypoint. */
export function orthoLeg(points: number[][], x: number, y: number): number[][] {
  if (!points.length) return [[x, y]];
  const [a, b] = points[points.length - 1];
  if (a === x && b === y) return points;
  if (a === x || b === y) return [...points, [x, y]];
  return [...points, Math.abs(x - a) >= Math.abs(y - b) ? [x, b] : [a, y], [x, y]];
}
