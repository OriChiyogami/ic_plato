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
WireSeg = tuple[tuple[float, float], tuple[float, float], str]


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


def _pin_local(dev: Device) -> list[tuple[float, float]]:
    """器件局部坐标下的引脚位置（BLOCK/BUSTAP 也走同一套）。"""
    out: list[tuple[float, float]] = []
    if dev.type == "BLOCK":
        for p in dev.block_pins:
            out.append((float(p.get("x", 0)), float(p.get("y", 0))))
        return out
    for p in dev.symbol.get("pins", []):
        out.append((float(p[1]), float(p[2])))
    return out


def _body_bbox(dev: Device) -> Rect | None:
    """全部可见符号图元的包围盒（含引脚引线）。

    排斥区 = 这个矩形再向内缩一格，所以引脚仍在框外，但黑色器件线不会被漏掉；
    这正是“端口最小矩形缩小一格”的等价实现，避免导线压到黑色引线。
    """
    shapes = dev.block_shapes if dev.type == "BLOCK" else dev.symbol.get("shapes") or []
    return _shape_bbox(shapes)


def keepout_local(dev: Device) -> tuple[float, float, float, float]:
    """排斥区（局部坐标矩形）。

    规则：优先用可见本体的包围盒；没有本体时退回“全部引脚包围盒缩小一格”。
    引脚引线不并入本体，因此端口仍然露在排斥区外；电容极板/沟道会被盖住。
    """
    bb = _body_bbox(dev)
    if bb is not None:
        x0, y0, x1, y1 = bb
        pins = _pin_local(dev)
        # 只在“引脚贴在包围盒边缘”的方向内缩一格；像电容极板这种内部图元不缩，
        # 否则排斥区会缩得比极板还小，导线仍能从中间穿过。
        if any(px <= x0 + 1.0 and px >= x0 - 1.0 for px, _ in pins):
            x0 += 10.0
        if any(px >= x1 - 1.0 and px <= x1 + 1.0 for px, _ in pins):
            x1 -= 10.0
        if any(py <= y0 + 1.0 and py >= y0 - 1.0 for _, py in pins):
            y0 += 10.0
        if any(py >= y1 - 1.0 and py <= y1 + 1.0 for _, py in pins):
            y1 -= 10.0
        if x1 - x0 < 6:
            cx = (x0 + x1) / 2
            x0, x1 = cx - 3, cx + 3
        if y1 - y0 < 6:
            cy = (y0 + y1) / 2
            y0, y1 = cy - 3, cy + 3
        return (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    if dev.type == "BLOCK" and len(dev.block_pins) < 2:
        # A legacy one-port symbol may have no shape; its pin is not the body center.
        return 0., 0., 12., 18.
    pins = _pin_local(dev)
    if pins:
        x0 = min(p[0] for p in pins) + 10
        x1 = max(p[0] for p in pins) - 10
        y0 = min(p[1] for p in pins) + 10
        y1 = max(p[1] for p in pins) - 10
        if x1 <= x0:
            cx = (min(p[0] for p in pins) + max(p[0] for p in pins)) / 2
            x0, x1 = cx - 10, cx + 10
        if y1 <= y0:
            cy = (min(p[1] for p in pins) + max(p[1] for p in pins)) / 2
            y0, y1 = cy - 10, cy + 10
        return (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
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


DEVICE_GAP = 10.0  # 器件本体/引脚外沿之间至少留一格


def device_envelope(dev: Device) -> Rect:
    """器件完整外沿（本体图元 + 引脚），用于器件-器件最小间距。"""
    bb = _body_bbox(dev)
    pins = _pin_local(dev)
    pts: list[tuple[float, float]] = []
    if bb:
        pts += [(bb[0], bb[1]), (bb[2], bb[1]), (bb[2], bb[3]), (bb[0], bb[3])]
    pts += pins
    if not pts:
        pts = [(-12, -18), (12, -18), (12, 18), (-12, 18)]
    world = [transform_point(x, y, dev.layout.x, dev.layout.y,
                             dev.layout.rot, dev.layout.mirror) for x, y in pts]
    xs = [p[0] for p in world]
    ys = [p[1] for p in world]
    return min(xs), min(ys), max(xs), max(ys)


def rect_overlap(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> bool:
    return (min(a[2], b[2]) - max(a[0], b[0]) > 1.0
            and min(a[3], b[3]) - max(a[1], b[1]) > 1.0)


def placement_rect(dev: Device, gap: float = DEVICE_GAP) -> Rect:
    """器件放置占位：完整外沿再向外扩 gap；与相邻器件不能相交。"""
    x0, y0, x1, y1 = device_envelope(dev)
    return x0 - gap, y0 - gap, x1 + gap, y1 + gap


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
    if a[0] == b[0]:
        return x0 <= a[0] <= x1 and max(a[1], b[1]) >= y0 and min(a[1], b[1]) <= y1
    if a[1] == b[1]:
        return y0 <= a[1] <= y1 and max(a[0], b[0]) >= x0 and min(a[0], b[0]) <= x1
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


def _parallel_conflict(a: tuple[float, float], b: tuple[float, float],
                       segs: list[WireSeg], clearance: float = 10.0) -> bool:
    """只禁止平行线段靠得太近；垂直交叉仍然允许。"""
    ax, ay = a
    bx, by = b
    for (c, d, _wid) in segs:
        cx, cy = c
        dx, dy = d
        if abs(ay - by) < 1e-6 and abs(cy - dy) < 1e-6 and abs(ay - cy) < clearance:
            lo1, hi1 = sorted((ax, bx))
            lo2, hi2 = sorted((cx, dx))
            if min(hi1, hi2) - max(lo1, lo2) > 1.0:
                return True
        if abs(ax - bx) < 1e-6 and abs(cx - dx) < 1e-6 and abs(ax - cx) < clearance:
            lo1, hi1 = sorted((ay, by))
            lo2, hi2 = sorted((cy, dy))
            if min(hi1, hi2) - max(lo1, lo2) > 1.0:
                return True
    return False


def path_clear(points: list[list[float]], obs: list[tuple[Rect, str]],
               clearance: float = 6.0, wire_obs: list[WireSeg] = ()) -> bool:
    for a, b in zip(points, points[1:]):
        for rect, _did in obs:
            if _seg_hits((a[0], a[1]), (b[0], b[1]), rect, clearance):
                return False
        if wire_obs and _parallel_conflict((a[0], a[1]), (b[0], b[1]), wire_obs):
            return False
    return True


def _orthogonalize(points: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = [list(points[0])]
    for b in points[1:]:
        a = out[-1]
        if abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6:
            corner = [b[0], a[1]] if abs(b[0] - a[0]) >= abs(b[1] - a[1]) else [a[0], b[1]]
            out.append(corner)
        out.append(list(b))
    return out


def simplify_points(points: list[list[float]]) -> list[list[float]]:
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
                  step: float = 10.0,
                  wire_obs: list[WireSeg] = ()) -> list[list[float]] | None:
    """A* 正交避障；没有可行路径时返回 None。"""
    bx0, bx1 = min(p0[0], p1[0]) - 120, max(p0[0], p1[0]) + 120
    by0, by1 = min(p0[1], p1[1]) - 120, max(p0[1], p1[1]) + 120
    obs = [(r, d) for r, d in obs
           if not (r[2] < bx0 or r[0] > bx1 or r[3] < by0 or r[1] > by1)]
    wire_obs = [x for x in wire_obs
                if not (max(x[0][0], x[1][0]) < bx0 or min(x[0][0], x[1][0]) > bx1
                        or max(x[0][1], x[1][1]) < by0 or min(x[0][1], x[1][1]) > by1)]
    for elbow in ([p1[0], p0[1]], [p0[0], p1[1]]):
        path = simplify_points([list(p0), elbow, list(p1)])
        if path_clear(path, obs, clearance, wire_obs):
            return path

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
    for (left, top, right, bottom), _ in obs:
        lo = max(0, math.ceil((left - clearance - x0) / step))
        hi = min(nx, math.floor((right + clearance - x0) / step) + 1)
        for iy in range(max(0, math.ceil((top - clearance - y0) / step)),
                        min(ny, math.floor((bottom + clearance - y0) / step) + 1)):
            blocked[iy * nx + lo:iy * nx + hi] = b'\x01' * (hi - lo)
    sx, sy = cell(*p0)
    ex, ey = cell(*p1)
    if not (0 <= sx < nx and 0 <= sy < ny and 0 <= ex < nx and 0 <= ey < ny):
        return None
    blocked[sy * nx + sx] = 0
    blocked[ey * nx + ex] = 0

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
            # 方向相关的线-线排斥：横向移动只和横向线冲突，纵向移动只和纵向线冲突，
            # 因此垂直交叉可以通过。
            cx, cy = xy(ix, iy)
            nx2, ny2 = xy(jx, jy)
            if _parallel_conflict((cx, cy), (nx2, ny2), wire_obs):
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
    return simplify_points(_orthogonalize(path))


def route_points(points: list[list[float]], obs: list[tuple[Rect, str]],
                 *, clearance: float = 7.0,
                 wire_obs: list[WireSeg] = ()) -> list[list[float]]:
    """对整条折线逐段避障；无法绕开时保留原段。"""
    if len(points) < 2 or (not obs and not wire_obs):
        return [list(p) for p in points]
    out: list[list[float]] = [[float(points[0][0]), float(points[0][1])]]
    for a, b in zip(points, points[1:]):
        p0 = (float(a[0]), float(a[1]))
        p1 = (float(b[0]), float(b[1]))
        routed = route_segment(p0, p1, obs, clearance=clearance, wire_obs=wire_obs)
        if routed:
            out.extend(routed[1:])
        else:
            out.append([p1[0], p1[1]])
    return simplify_points(out)

