import type { SymbolDef } from "./types";

/** 按后端下发的符号定义渲染图形，保证"界面画的引脚"就是"网表用的引脚"。 */
export function SymbolShape({ def, color }: { def: SymbolDef; color: string }) {
  return (
    <>
      {def.shapes.map((s, i) => {
        if (s.k === "line") {
          return (
            <polyline
              key={i}
              points={s.pts.map((p: number[]) => p.join(",")).join(" ")}
              fill="none"
              stroke={color}
              strokeWidth={s.w ?? 2}
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
          );
        }
        if (s.k === "poly") {
          return (
            <polyline
              key={i}
              points={s.pts.map((p: number[]) => p.join(",")).join(" ")}
              fill={s.fill && s.fill !== "none" ? s.fill : "none"}
              stroke={color}
              strokeWidth={s.w ?? 2}
              strokeLinejoin="round"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
          );
        }
        if (s.k === "rect") {
          return (
            <rect
              key={i}
              x={s.x}
              y={s.y}
              width={s.w}
              height={s.h}
              fill={s.fill && s.fill !== "none" ? s.fill : "none"}
              stroke={color}
              strokeWidth={s.w_line ?? 2}
              vectorEffect="non-scaling-stroke"
            />
          );
        }
        if (s.k === "circle") {
          return (
            <circle
              key={i}
              cx={s.cx}
              cy={s.cy}
              r={s.r}
              fill={s.fill && s.fill !== "none" ? s.fill : "none"}
              stroke={color}
              strokeWidth={s.r < 5 ? 1.5 : 2}
              vectorEffect="non-scaling-stroke"
            />
          );
        }
        if (s.k === "text") {
          return (
            <text
              key={i}
              x={s.x}
              y={s.y}
              fontSize={s.size ?? 11}
              textAnchor={s.anchor ?? "start"}
              fill={color}
              stroke="none"
            >
              {s.s}
            </text>
          );
        }
        return null;
      })}
    </>
  );
}
