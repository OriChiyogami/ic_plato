"""器件本体禁布区与正交避障。

禁布区只覆盖“本体”，引脚必须留在框外；走线可以进入引脚，但不能穿过本体。
桌面交互和后端移动器件共用这一份几何，避免两边规则不一致。
"""
from __future__ import annotations

import heapq
import math
from typing import Any, Iterable

from .model import Device
from .symbols import transform_point

# (cx, cy, half_w, half_h)，局部坐标。GND 的本体在引脚下方，不能以 (0,0) 为中心。
LOCAL_BOX: dict[str, tuple[float, float, float, float]] = {
    "R": (0, 0, 11, 21),
    "C": (0, 0, 17, 9),
    "L": (0, 0, 11, 19),
    "V": (0, 0, 16, 16),
    "I": (0, 0, 16, 16),
    "NMOS": (0, 0, 18, 21),
    "PMOS": (0, 0, 18, 21),
    "GND": (0, 14, 15, 11),
}

Rect = tuple[float, float, float, float]


def _shape_bbox(shapes: list[dict[str, Any]]) -> Rect | None:
    xs: list[float] = []
    ys: list[float] = []
    for sh in shapes or []:
        k = sh.get("k")
        if k in ("line", "poly"):
            for p in sh.get("pts") or []:
                xs.append(float(p[0]))
                ys.append(float(p[1]))
        elif k == "rect":
            xs.extend([float(sh["x"]), float(sh["x"]) + float(sh["w"])])
            ys.extend([float(sh["y"]), float(sh["y"]) + float(sh["h"])])
        elif k == "circle":
            xs.extend([float(sh["cx"]) - float(sh["r"]), float(sh["cx"]) + float(sh["r"])])
            ys.extend([float(sh["cy"]) - float(sh["r"]), float(sh["cy"]) + float(sh["r"])])
        elif k == "arc":
            xs.extend([float(sh["cx"]) - float(sh["r"]), float(sh["cx"]) + float(sh["r"])])
            ys.extend([float(sh["cy"]) - float(sh["r"]), float(sh["cy"]) + float(sh["r"])])
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def keepout_local(dev: Device) -> tuple[float, float, float, float]:
    if dev.type == "BUSTAP":
        if dev.tap_groups:
            n = max(len(dev.tap_groups.get("left") or []),
                    len(dev.tap_groups.get("right") or []), 1)
            return 0.0, 0.0, 40.0, max(30.0, n * 10.0 + 10.0)
        hh = max(12.0, (dev.bundle_count - 1) * 10.0 + 10.0)
        return 0.0, 0.0, 40.0, hh
    if dev.type == "BLOCK":
        bb = _shape_bbox(dev.block_shapes)
        if bb:
            x0, y0, x1, y1 = bb
            # 模块引脚在框线上；禁布区稍微内缩，给引脚留接线通道。
            return ((x0 + x1) / 2, (y0 + y1) / 2,
                    max(6.0, (x1 - x0) / 2 - 4.0), max(6.0, (y1 - y0) / 2 - 4.0))
        return 0.0, 0.0, 40.0, 60.0
    if dev.type in LOCAL_BOX:
        return LOCAL_BOX[dev.type]
    bb = _shape_bbox(dev.symbol.get("shapes") or [])
    if bb:
        x0, y0, x1, y1 = bb
        return ((x0 + x1) / 2, (y0 + y1) / 2,
                max(4.0, (x1 - x0) / 2 - 4.0), max(4.0, (y1 - y0) / 2 - 4.0))
    return 0.0, 0.0, 12.0, 18.0


def world_to_local(dev: Device, x: float, y: float) -> tuple[float, float]:
    dx, dy = x - dev.layout.x, y - dev.layout.y
    th = math.radians(-dev.layout.rot)
    lx = dx * math.cos(th) - dy * math.sin(th)
    ly = dx * math.sin(th) + dy * math.cos(th)
    if dev.layout.mirror:
        lx = -lx
    return lx, ly


def keepout_rect(dev: Device) -> Rect:
    cx, cy, hw, hh = keepout_local(dev)
    pts = [
        transform_point(cx - hw, cy - hh, dev.layout.x, dev.layout.y,
                        dev.layout.rot, dev.layout.mirror),
        transform_point(cx + hw, cy - hh, dev.layout.x, dev.layout.y,
                        dev.layout.rot, dev.layout.mirror),
        transform_point(cx + hw, cy + hh, dev.layout.x, dev.layout.y,
                        dev.layout.rot, dev.layout.mirror),
        transform_point(cx - hw, cy + hh, dev.layout.x, dev.layout.y,
                        dev.layout.rot, dev.layout.mirror),
    ]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def inside_keepout(dev: Device, x: float, y: float, *, pin_tol: float = 3.0) -> bool:
    # 引脚附近留出接线通道
    for px, py in dev.pin_positions().values():
        if math.hypot(px - x, py - y) <= pin_tol:
            return False
    lx, ly = world_to_local(dev, x, y)
    cx, cy, hw, hh = keepout_local(dev)
    return abs(lx - cx) <= hw and abs(ly - cy) <= hh


def obstacles(doc, ignore: Iterable[str] = ()) -> list[tuple[Rect, str]]:
    skip = set(ignore)
    out = []
    for dev in doc.devices:
        if dev.id in skip:
            continue
        out.append((keepout_rect(dev), dev.id))
    return out


def _seg_hits(a: tuple[float, float], b: tuple[float, float], rect: Rect,
              clearance: float) -> bool:
    x0, y0, x1, y1 = rect
    x0 -= clearance
    y0 -= clearance
    x1 += clearance
    y1 += clearance
    # 采样足够密即可；走线本身是正交/网格化的。
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    steps = max(2, int(length / 4.0) + 2)
    for k in range(steps + 1):
        t = k / steps
        x = a[0] + (b[0] - a[0]) * t
        y = a[1] + (b[1] - a[1]) * t
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True
    return False


def path_clear(points: list[list[float]], obs: list[tuple[Rect, str]],
               clearance: float = 6.0) -> bool:
    for a, b in zip(points, points[1:]):
        for rect, _did in obs:
            if _seg_hits((a[0], a[1]), (b[0], b[1]), rect, clearance):
                return False
    return True


def _simplify(points: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for p in points:
        q = [round(p[0], 3), round(p[1], 3)]
        if out and abs(out[-1][0] - q[0]) < 1e-6 and abs(out[-1][1] - q[1]) < 1e-6:
            continue
        out.append(q)
    changed = True
    while changed and len(out) > 2:
        changed = False
        keep = [out[0]]
        for i in range(1, len(out) - 1):
            a, b, c = keep[-1], out[i], out[i + 1]
            if (abs(a[0] - b[0]) < 1e-6 and abs(b[0] - c[0]) < 1e-6) or \
               (abs(a[1] - b[1]) < 1e-6 and abs(b[1] - c[1]) < 1e-6):
                changed = True
                continue
            keep.append(b)
        keep.append(out[-1])
        out = keep
    return out


def route_segment(p0: tuple[float, float], p1: tuple[float, float],
                  obs: list[tuple[Rect, str]], *, clearance: float = 7.0,
                  step: float = 10.0) -> list[list[float]] | None:
    """A* 正交避障；没有可行路径时返回 None。"""
    bx0, bx1 = min(p0[0], p1[0]) - 120, max(p0[0], p1[0]) + 120
    by0, by1 = min(p0[1], p1[1]) - 120, max(p0[1], p1[1]) + 120
    obs = [(r, d) for r, d in obs
           if not (r[2] < bx0 or r[0] > bx1 or r[3] < by0 or r[1] > by1)]
    if not any(_seg_hits(p0, p1, r, clearance) for r, _d in obs):
        # 直线不水平也不垂直时补一个拐角
        if abs(p0[0] - p1[0]) < 1e-6 or abs(p0[1] - p1[1]) < 1e-6:
            return [[p0[0], p0[1]], [p1[0], p1[1]]]
        cand1 = [[p0[0], p0[1]], [p1[0], p0[1]], [p1[0], p1[1]]]
        cand2 = [[p0[0], p0[1]], [p0[0], p1[1]], [p1[0], p1[1]]]
        return cand1 if path_clear(cand1, obs, clearance) else cand2

    step = float(step)
    xs = [p0[0], p1[0]]
    ys = [p0[1], p1[1]]
    for r, _d in obs:
        xs.extend([r[0], r[2]])
        ys.extend([r[1], r[3]])
    x0 = math.floor((min(xs) - 120) / step) * step
    x1 = math.ceil((max(xs) + 120) / step) * step
    y0 = math.floor((min(ys) - 120) / step) * step
    y1 = math.ceil((max(ys) + 120) / step) * step
    nx = int(round((x1 - x0) / step)) + 1
    ny = int(round((y1 - y0) / step)) + 1
    if nx * ny > 90000:
        return None

    def cell(x: float, y: float) -> tuple[int, int]:
        return (int(round((x - x0) / step)), int(round((y - y0) / step)))

    def xy(ix: int, iy: int) -> tuple[float, float]:
        return (x0 + ix * step, y0 + iy * step)

    blocked = bytearray(nx * ny)
    for iy in range(ny):
        cy = y0 + iy * step
        for ix in range(nx):
            cx = x0 + ix * step
            for r, _d in obs:
                if (r[0] - clearance <= cx <= r[2] + clearance
                        and r[1] - clearance <= cy <= r[3] + clearance):
                    blocked[iy * nx + ix] = 1
                    break
    sx, sy = cell(*p0)
    ex, ey = cell(*p1)
    if not (0 <= sx < nx and 0 <= sy < ny and 0 <= ex < nx and 0 <= ey < ny):
        return None
    blocked[sy * nx + sx] = 0
    blocked[ey * nx + ex] = 0
    if blocked[ey * nx + ex]:
        return None

    def h(ix: int, iy: int) -> int:
        return abs(ix - ex) + abs(iy - ey)

    start = (sx, sy)
    openq = [(h(sx, sy), 0, start)]
    came: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    cost: dict[tuple[int, int], int] = {start: 0}
    found = False
    while openq:
        _f, g, cur = heapq.heappop(openq)
        if cur == (ex, ey):
            found = True
            break
        if g != cost.get(cur):
            continue
        ix, iy = cur
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            jx, jy = ix + dx, iy + dy
            if not (0 <= jx < nx and 0 <= jy < ny):
                continue
            if blocked[jy * nx + jx]:
                continue
            ng = g + 1
            if ng >= cost.get((jx, jy), 1 << 30):
                continue
            cost[(jx, jy)] = ng
            came[(jx, jy)] = cur
            heapq.heappush(openq, (ng + h(jx, jy), ng, (jx, jy)))
    if not found:
        return None
    rev = []
    cur = (ex, ey)
    while cur is not None:
        rev.append(list(xy(*cur)))
        cur = came[cur]
    path = list(reversed(rev))
    path[0] = [p0[0], p0[1]]
    path[-1] = [p1[0], p1[1]]
    return _simplify(path)


def route_points(points: list[list[float]], obs: list[tuple[Rect, str]],
                 *, clearance: float = 7.0) -> list[list[float]]:
    """对整条折线逐段避障；无法绕开时保留原段。"""
    if len(points) < 2 or not obs:
        return [list(p) for p in points]
    out: list[list[float]] = [[float(points[0][0]), float(points[0][1])]]
    for a, b in zip(points, points[1:]):
        p0 = (float(a[0]), float(a[1]))
        p1 = (float(b[0]), float(b[1]))
        routed = route_segment(p0, p1, obs, clearance=clearance)
        if routed:
            out.extend(routed[1:])
        else:
            out.append([p1[0], p1[1]])
    return _simplify(out)
