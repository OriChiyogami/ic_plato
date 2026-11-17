"""连接性推导（几何 -> 电气网络）。

规则（明确区分"交叉"与"连接"）：
1. 导线**端点**与引脚重合 -> 连接。导线只是从引脚上方穿过去（不终止在引脚）**不算连接**，
   并会产生"引脚未连接"警告——宁可显式报错，也不要静默短路。
2. 两条导线的端点重合 -> 连接。
3. 导线端点落在另一条导线内部（T 型）-> 连接，并显示节点圆点。
4. 两条导线在**内部**十字交叉、且交点不是任何一条的端点 -> **不连接**，不显示圆点。
5. 两个引脚坐标重合 -> 直接连接（无需导线）。
6. 同名网名标签把分离的导线组并成同一个 SPICE 节点（与 SPICE 语义一致）。
7. 所有地符号合并为节点 0。

不做隐式连接（不按名字猜、不按邻近猜），避免"看起来连着其实没连"。
"""
from __future__ import annotations

import math
from typing import Any

from .model import (
    CircuitDoc,
    CircuitView,
    Diagnostic,
    Label,
    NetInfo,
    PinRef,
    Wire,
)
from .units import sanitize_node

EPS = 0.51
CELL = 48.0


class _UF:
    def __init__(self) -> None:
        self.p: dict[str, str] = {}

    def add(self, k: str) -> None:
        self.p.setdefault(k, k)

    def find(self, k: str) -> str:
        self.p.setdefault(k, k)
        root = k
        while self.p[root] != root:
            root = self.p[root]
        while self.p[k] != root:
            self.p[k], k = root, self.p[k]
        return root

    def union(self, a: str, b: str) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        self.p[rb] = ra
        return True


def _key(x: float, y: float) -> tuple[float, float]:
    return (round(x, 2), round(y, 2))


def _on_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> bool:
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return abs(px - ax) <= EPS and abs(py - ay) <= EPS
    t = ((px - ax) * dx + (py - ay) * dy) / L2
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy) <= EPS


def _segments(w: Wire) -> list[tuple[float, float, float, float]]:
    return [
        (w.points[i][0], w.points[i][1], w.points[i + 1][0], w.points[i + 1][1])
        for i in range(len(w.points) - 1)
    ]


class _SegIndex:
    """粗粒度网格索引，避免 O(n^2) 线段遍历。"""

    def __init__(self, wires: list[Wire]) -> None:
        self.cells: dict[tuple[int, int], list[tuple[str, tuple[float, float, float, float]]]] = {}
        for w in wires:
            for seg in _segments(w):
                self._insert(w.id, seg)

    def _insert(self, wid: str, seg: tuple[float, float, float, float]) -> None:
        x0, y0, x1, y1 = seg
        for cx in range(int(min(x0, x1) // CELL) - 1, int(max(x0, x1) // CELL) + 2):
            for cy in range(int(min(y0, y1) // CELL) - 1, int(max(y0, y1) // CELL) + 2):
                self.cells.setdefault((cx, cy), []).append((wid, seg))

    def at(self, x: float, y: float) -> list[tuple[str, tuple[float, float, float, float]]]:
        cx, cy = int(x // CELL), int(y // CELL)
        out = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                out.extend(self.cells.get((cx + dx, cy + dy), []))
        return out


def build_view(doc: CircuitDoc) -> CircuitView:
    diags: list[Diagnostic] = []
    uf = _UF()

    # ---- 节点登记 ----
    pins: list[tuple[str, str, str, float, float]] = []  # (dev_id, pin, nodekey, x, y)
    implicit_labels: dict[str, str] = {}
    tap_member_nodes: dict[str, dict[str, str]] = {}
    tap_group_at: dict[tuple[float, float], tuple[Any, str, list[str]]] = {}
    for d in doc.devices:
        pos = d.pin_positions()
        if d.type == "K":
            continue
        if d.type == "BUSTAP" and d.tap_groups:
            for pname, g in d.tap_group_pins.items():
                if pname in pos:
                    tap_group_at[_key(*pos[pname])] = (d, pname, list(g["members"]))
            tap_member_nodes[d.id] = {}
            for member in d.bundle_members:
                nk = f"tap:{d.id}:{member}"
                uf.add(nk)
                tap_member_nodes[d.id][member] = nk
                implicit_labels[nk] = member
            continue
        for pname, (px, py) in pos.items():
            if d.type == "BUSTAP" and pname == "bus":
                continue  # 线束端口只是图形汇聚点，不是电气节点
            nodekey = f"pin:{d.id}:{pname}"
            uf.add(nodekey)
            pins.append((d.id, pname, nodekey, px, py))
            if d.type == "BUSTAP" and pname.startswith("b"):
                try:
                    index = int(pname[1:])
                except ValueError:
                    index = 0
                implicit_labels[nodekey] = d.bundle_member_name(index)

    for w in doc.wires:
        uf.add(f"wire:{w.id}")

    idx = _SegIndex(doc.wires)

    # ---- 规则 1/5：引脚 <-> 引脚 / 引脚 <-> 导线端点 ----
    wire_ends: dict[tuple[float, float], list[str]] = {}
    for w in doc.wires:
        for pt in (w.points[0], w.points[-1]):
            wire_ends.setdefault(_key(pt[0], pt[1]), []).append(f"wire:{w.id}")

    by_point: dict[tuple[float, float], list[str]] = {}
    for _dev, _pin, nk, px, py in pins:
        k = _key(px, py)
        by_point.setdefault(k, []).append(nk)
        for wid_node in wire_ends.get(k, []):
            uf.union(nk, wid_node)
    for group in by_point.values():
        for k in group[1:]:
            uf.union(group[0], k)

    # ---- 规则 2/3/4：导线 <-> 导线（只有**端点**参与）----
    # 端点落在另一条导线上（端点或内部）-> 连接，形成 T 型接点并显示圆点。
    # 仅在线段内部十字交叉、两端都不在此处终止 -> 不连接。
    for w in doc.wires:
        for pt in (w.points[0], w.points[-1]):
            px, py = pt[0], pt[1]
            for wid, seg in idx.at(px, py):
                if wid == w.id:
                    continue
                if _on_segment(px, py, *seg):
                    uf.union(f"wire:{w.id}", f"wire:{wid}")

    # Imported decks carry explicit SPICE node names independent of canvas geometry.
    spice_groups: dict[str, list[str]] = {}
    for dev in doc.devices:
        for pname, node_name in dev.spice_nodes.items():
            key = f"pin:{dev.id}:{pname}"
            spice_groups.setdefault(node_name.lower(), []).append(key)
    for group in spice_groups.values():
        for key in group[1:]:
            uf.union(group[0], key)

    # ---- 地符号合并（规则 7）----
    dtype = {d.id: d.type for d in doc.devices}
    ground_pins = [nk for (dev, _pname, nk, _x, _y) in pins if dtype.get(dev) == "GND"]
    spice_zero = [key for d in doc.devices for pname, node_name in d.spice_nodes.items()
                  if node_name == "0" for key in [f"pin:{d.id}:{pname}"]]
    for k in spice_zero[1:]:
        uf.union(spice_zero[0], k)
    for k in ground_pins:
        uf.union(spice_zero[0] if spice_zero else ground_pins[0], k)

    # ---- 标签吸附 ----
    label_comp: dict[str, str] = {}
    label_xy: dict[str, tuple[float, float]] = {}
    for lb in doc.labels:
        lx, ly = lb.resolved_xy(doc)
        label_xy[lb.id] = (lx, ly)
        target = None
        for _dev, _pin, nk, px, py in pins:
            if abs(px - lx) <= EPS and abs(py - ly) <= EPS:
                target = nk
                break
        if target is None:
            for wid, seg in idx.at(lx, ly):
                if _on_segment(lx, ly, *seg):
                    target = f"wire:{wid}"
                    break
        if target is None:
            diags.append(Diagnostic(
                level="error", code="label_floating", label_id=lb.id,
                message=f"标签 “{lb.text}” 没有落在任何导线或引脚上，网表里不会生效",
            ))
            continue
        label_comp[lb.id] = uf.find(target)

    # ---- 同名标签合并（规则 6）；线束分线器的成员名也按同名合并 ----
    by_text: dict[str, list[str]] = {}
    for lb in doc.labels:
        if lb.id in label_comp:
            by_text.setdefault(lb.text.strip(), []).append(label_comp[lb.id])
    for nk, text in implicit_labels.items():
        by_text.setdefault(text.strip(), []).append(uf.find(nk))
    for text, roots in by_text.items():
        for r in roots[1:]:
            if uf.union(roots[0], r):
                label_comp = {k: uf.find(v) for k, v in label_comp.items()}

    # ---- 可分组束线器的组端口 ----
    for (gx, gy), (dev, pname, members) in tap_group_at.items():
        for w in doc.wires:
            ends = [(w.points[0][0], w.points[0][1]), (w.points[-1][0], w.points[-1][1])]
            if not any(_key(*end) == _key(gx, gy) for end in ends):
                continue
            q = ends[1] if _key(*ends[0]) == _key(gx, gy) else ends[0]
            other = tap_group_at.get(_key(*q))
            if other:
                od, _op, om = other
                if od.id == dev.id or len(om) != len(members):
                    continue
                # 同宽组对接按成员顺序逐根映射（Q[1]↔P[1]…），不要求同名。
                for ma, mb in zip(members, om):
                    if ma in tap_member_nodes[dev.id] and mb in tap_member_nodes[od.id]:
                        uf.union(tap_member_nodes[dev.id][ma],
                                 tap_member_nodes[od.id][mb])
                uf.union(f"wire:{w.id}", tap_member_nodes[dev.id][members[0]])
                continue
            target = None
            for nk in by_point.get(_key(*q), []):
                target = nk
                break
            if target is None:
                for wid, seg in idx.at(q[0], q[1]):
                    if _on_segment(q[0], q[1], *seg):
                        target = f"wire:{wid}"
                        break
            if target is None:
                target = f"wire:{w.id}"
            for member in members:
                nk = tap_member_nodes[dev.id].get(member)
                if nk:
                    uf.union(nk, target)
            uf.union(f"wire:{w.id}", target)

    # ---- 线束端口（BUSTAP 的 bus）----
    # 线束不是一根公共线：同宽对接时按成员逐根连接；接到单线上时全部成员短接到该线
    # （允许画，但诊断里给 warning）；宽度不同不连接，由诊断给 error。
    tap_nodes: dict[str, list[str]] = {}
    tap_bus: dict[tuple[float, float], Any] = {}
    for d in doc.devices:
        if d.type != "BUSTAP":
            continue
        tap_nodes[d.id] = [f"pin:{d.id}:b{i}" for i in range(d.bundle_count)]
        pos = d.pin_positions().get("bus")
        if pos:
            tap_bus[_key(*pos)] = d
    for d in doc.devices:
        if d.type != "BUSTAP":
            continue
        pos = d.pin_positions().get("bus")
        if not pos:
            continue
        for w in doc.wires:
            ends = [(w.points[0][0], w.points[0][1]), (w.points[-1][0], w.points[-1][1])]
            if not any(_key(*end) == _key(*pos) for end in ends):
                continue
            q = ends[1] if _key(*ends[0]) == _key(*pos) else ends[0]
            other = tap_bus.get(_key(*q))
            if other is not None:
                if other.id == d.id or d.bundle_count != other.bundle_count:
                    continue
                for a, b in zip(tap_nodes[d.id], tap_nodes[other.id]):
                    uf.union(a, b)
                uf.union(f"wire:{w.id}", tap_nodes[d.id][0])
                continue
            target = None
            for nk in by_point.get(_key(*q), []):
                target = nk
                break
            if target is None:
                for wid, seg in idx.at(q[0], q[1]):
                    if _on_segment(q[0], q[1], *seg):
                        target = f"wire:{wid}"
                        break
            if target is None:
                target = f"wire:{w.id}"
            for nk in tap_nodes[d.id]:
                uf.union(nk, target)
            uf.union(f"wire:{w.id}", target)

    # ---- 汇总组件 ----
    comps: dict[str, dict[str, Any]] = {}
    for _dev, _pin, nk, _x, _y in pins:
        root = uf.find(nk)
        comps.setdefault(root, {"pins": [], "wires": set(), "labels": set()})["pins"].append(nk)
    for w in doc.wires:
        comps.setdefault(uf.find(f"wire:{w.id}"), {"pins": [], "wires": set(), "labels": set()})["wires"].add(w.id)
    for lb in doc.labels:
        if lb.id in label_comp:
            comps.setdefault(uf.find(label_comp[lb.id]), {"pins": [], "wires": set(), "labels": set()})["labels"].add(lb.id)
    for nk, text in implicit_labels.items():
        comp = comps.setdefault(uf.find(nk), {"pins": [], "wires": set(), "labels": set()})
        comp.setdefault("implicit_texts", set()).add(text)

    for dev in doc.devices:
        for member, nk in tap_member_nodes.get(dev.id, {}).items():
            comp = comps.setdefault(uf.find(nk), {"pins": [], "wires": set(), "labels": set()})
            comp.setdefault("implicit_texts", set()).add(member)

    dev_by_id = {d.id: d for d in doc.devices}
    label_by_id = {l.id: l for l in doc.labels}
    for dev in doc.devices:
        for pname, node_name in dev.spice_nodes.items():
            root = uf.find(f"pin:{dev.id}:{pname}")
            comps.setdefault(root, {"pins": [], "wires": set(), "labels": set(), "spice_names": set()})
            comps[root].setdefault("spice_names", set()).add(node_name)

    # ---- 命名 ----
    member_sets = [set(g["members"]) for d in doc.devices if d.type == "BUSTAP"
                   and d.tap_groups for g in d.tap_groups["left"] + d.tap_groups["right"]]
    all_tap_members = set().union(*member_sets) if member_sets else set()
    named: list[tuple[tuple[float, float], str, dict[str, Any]]] = []
    for root, c in comps.items():
        is_gnd = any(k in ground_pins for k in c["pins"])
        texts = sorted({label_by_id[i].text.strip() for i in c["labels"]}
                       | set(c.get("implicit_texts", set())))
        texts = [t for t in texts if t]
        spice_names = sorted(c.get("spice_names", set()), key=str.lower)
        if len(spice_names) > 1:
            diags.append(Diagnostic(level="error", code="spice_node_conflict",
                                    message=f"同一导入网络包含多个原始 SPICE 节点名 {spice_names}"))
        if is_gnd or (spice_names and spice_names[0] == "0"):
            name = "0"
        elif spice_names:
            name = spice_names[0]
        elif texts:
            if len(texts) > 1 and not (
                    any(set(texts) <= ms for ms in member_sets)
                    or (all_tap_members and set(texts) <= all_tap_members)):
                diags.append(Diagnostic(
                    level="error", code="net_label_conflict",
                    message=f"同一网络上有多个不同标签 {texts}，网表节点名不唯一",
                ))
            name = texts[0]
        else:
            name = ""
        pos = (0.0, 0.0)
        if c["pins"]:
            first = sorted(c["pins"])[0]
            _d, _p, _nk, px, py = next(p for p in pins if p[2] == first)
            pos = (py, px)
        elif c["wires"]:
            w = doc.wire(sorted(c["wires"])[0])
            if w:
                pos = (w.points[0][1], w.points[0][0])
        named.append((pos, name, {"root": root, **c}))

    named.sort(key=lambda t: (t[0][0], t[0][1], t[2]["root"]))
    auto_i = 0
    nets: list[NetInfo] = []
    used_spice: dict[str, str] = {}
    for _pos, name, c in named:
        if not name:
            auto_i += 1
            name = f"n{auto_i}"
        is_gnd = name == "0"
        spice = "0" if is_gnd else sanitize_node(name)
        low = spice.lower()
        if low in used_spice and not is_gnd:
            diags.append(Diagnostic(
                level="warning", code="node_name_collision",
                message=f"节点名 {spice} 与 {used_spice[low]} 冲突，已自动重命名",
            ))
            k = 2
            while f"{spice}_{k}".lower() in used_spice:
                k += 1
            spice = f"{spice}_{k}"
        used_spice[spice.lower()] = spice

        pin_refs = []
        for nk in sorted(c["pins"]):
            _, _d_id, pname = nk.split(":")
            d = dev_by_id[_d_id]
            px, py = d.pin_positions()[pname]
            pin_refs.append(PinRef(device_id=d.id, device_name=d.name, pin=pname, x=px, y=py))
        nets.append(NetInfo(
            id=f"net:{c['root']}",
            name=name,
            spice_name=spice,
            is_ground=is_gnd,
            pins=pin_refs,
            wire_ids=sorted(c["wires"]),
            label_ids=sorted(c["labels"]),
        ))

    pin_net = {}
    for n in nets:
        for pr in n.pins:
            pin_net[f"{pr.device_id}:{pr.pin}"] = n.id

    # ---- 节点圆点 ----
    junctions = _junctions(doc, pins, idx)

    # ---- 诊断 ----
    diags.extend(_structural_diags(doc, nets, pin_net))
    diags.extend(_bundle_diags(doc))
    # 导线从引脚上方穿过（端点不在引脚上）——不算连接，但极容易看错，必须提示
    seen_cross: set[tuple[str, str]] = set()
    for dev_id, pname, nk, px, py in pins:
        for wid, seg in idx.at(px, py):
            if not _on_segment(px, py, *seg):
                continue
            w = doc.wire(wid)
            if w is None:
                continue
            is_end = any(abs(p[0] - px) < 1e-6 and abs(p[1] - py) < 1e-6
                         for p in (w.points[0], w.points[-1]))
            if is_end:
                continue
            key = (nk, wid)
            if key in seen_cross:
                continue
            seen_cross.add(key)
            d = next((x for x in doc.devices if x.id == dev_id), None)
            diags.append(Diagnostic(
                level="warning", code="wire_crosses_pin",
                message=f"有导线从 {d.name if d else dev_id}.{pname} 上方穿过但未终止在该引脚，"
                        f"因此不算连接（如需连接请让导线端点落在引脚上）",
                device_id=dev_id,
            ))
    has_err = any(d.level == "error" for d in diags)

    return CircuitView(
        doc=doc,
        nets=nets,
        pin_net=pin_net,
        junctions=junctions,
        diagnostics=diags,
        has_errors=has_err,
    )


def _junctions(doc: CircuitDoc, pins: list[Any], idx: _SegIndex) -> list[list[float]]:
    """只在"确实连上"且分支数 >= 3 的位置画圆点；线段内部十字交叉不画。"""
    if not doc.wires:
        return []
    points: set[tuple[float, float]] = set()
    for w in doc.wires:
        points.add(_key(w.points[0][0], w.points[0][1]))
        points.add(_key(w.points[-1][0], w.points[-1][1]))
    for _dev, _pin, _nk, x, y in pins:
        points.add(_key(x, y))

    def is_end(w: Wire, x: float, y: float) -> bool:
        for p in (w.points[0], w.points[-1]):
            if abs(p[0] - x) < 1e-6 and abs(p[1] - y) < 1e-6:
                return True
        return False

    def touches(w: Wire, x: float, y: float) -> bool:
        for i in range(len(w.points) - 1):
            if _on_segment(x, y, *w.points[i], *w.points[i + 1]):
                return True
        return False

    out = []
    for (x, y) in sorted(points, key=lambda p: (p[1], p[0])):
        ends = [w for w in doc.wires if is_end(w, x, y)]
        pins_here = [1 for (_d, _p, _n, px, py) in pins
                     if abs(px - x) < 1e-6 and abs(py - y) < 1e-6]
        # 只有存在端点或引脚时，"穿过"的导线才算进分支（T 型接点）
        through = []
        if ends:
            through = [w for w in doc.wires
                       if not is_end(w, x, y) and touches(w, x, y)]
        branches = len(ends) + len(pins_here) + 2 * len(through)
        conductors = {w.id for w in ends} | {w.id for w in through}
        if pins_here:
            conductors.add("pin")
        if branches >= 3 and len(conductors) >= 2:
            out.append([x, y])
    return out


def _bundle_diags(doc: CircuitDoc) -> list[Diagnostic]:
    """线束输出端（BUSTAP 的 bus 引脚）的连接检查。

    线束本身仍是 n 根独立线；接到一根普通单线上，等价于把 n 根短接到同一个节点，
    这是可以画但必须提醒的行为（warning）。两个线束对接时宽度必须一致（error）。
    """
    out: list[Diagnostic] = []
    taps = [d for d in doc.devices if d.type == "BUSTAP"]
    bus_at: dict[tuple[float, float], Any] = {}
    for d in taps:
        pos = d.pin_positions().get("bus")
        if pos:
            bus_at[_key(*pos)] = d

    def other_end(w: Wire, p: tuple[float, float]):
        first = (w.points[0][0], w.points[0][1])
        return (w.points[-1][0], w.points[-1][1]) if _key(*first) == _key(*p) else first

    group_at: dict[tuple[float, float], tuple[Any, str, list[str]]] = {}
    for d in taps:
        if d.tap_groups:
            for pname, g in d.tap_group_pins.items():
                pos = d.pin_positions().get(pname)
                if pos:
                    group_at[_key(*pos)] = (d, pname, list(g["members"]))

    seen: set[tuple[str, str]] = set()
    for d in taps:
        if d.tap_groups:
            for pname, g in d.tap_group_pins.items():
                pos = d.pin_positions().get(pname)
                if not pos:
                    continue
                for w in doc.wires:
                    ends = [(w.points[0][0], w.points[0][1]),
                            (w.points[-1][0], w.points[-1][1])]
                    if not any(_key(*end) == _key(*pos) for end in ends):
                        continue
                    q = ends[1] if _key(*ends[0]) == _key(*pos) else ends[0]
                    other = group_at.get(_key(*q))
                    if other:
                        if other[0].id == d.id:
                            continue
                        if len(other[2]) != len(g["members"]):
                            out.append(Diagnostic(
                                level="error", code="bundle_width_mismatch",
                                device_id=d.id,
                                message=(f"线束宽度不一致：{g['label']} 是 {len(g['members'])} 根，"
                                         f"{other[2][0] if other[2] else '?'} 组是 {len(other[2])} 根"),
                            ))
                        continue
                    out.append(Diagnostic(
                        level="warning", code="bundle_to_single", device_id=d.id,
                        message=f"线束 {g['label']} 接到了单线/单端口，会把 {len(g['members'])} 根成员短接",
                    ))
            continue
        pos = d.pin_positions().get("bus")
        if not pos:
            continue
        for w in doc.wires:
            for p in (w.points[0], w.points[-1]):
                if _key(p[0], p[1]) != _key(*pos):
                    continue
                q = other_end(w, (p[0], p[1]))
                other = bus_at.get(_key(*q))
                pair = tuple(sorted((d.id, other.id))) if other else (d.id, w.id)
                if pair in seen:
                    continue
                seen.add(pair)
                if other is not None:
                    if d.bundle_count != other.bundle_count:
                        out.append(Diagnostic(
                            level="error", code="bundle_width_mismatch",
                            device_id=d.id,
                            message=(f"线束宽度不一致：{d.name} 是 {d.bundle_count} 根，"
                                     f"{other.name} 是 {other.bundle_count} 根，不能直接对接"),
                        ))
                    continue
                out.append(Diagnostic(
                    level="warning", code="bundle_to_single", device_id=d.id,
                    message=(f"{d.name} 的线束 {d.bundle_name}[{d.bundle_count}] "
                             "接到了单线上：这会把所有成员短接到同一个节点"),
                ))
    # 纯图形线束（Bundle）：端点接单线/单器件端口，或两个不同宽度线束对接
    if doc.bundles:
        pin_at: dict[tuple[float, float], Any] = {}
        for d in doc.devices:
            if d.type == "BUSTAP":
                continue
            for _pn, (px, py) in d.pin_positions().items():
                pin_at[_key(px, py)] = d
        wire_ends = {_key(w.points[0][0], w.points[0][1]) for w in doc.wires}
        wire_ends |= {_key(w.points[-1][0], w.points[-1][1]) for w in doc.wires}
        ends: dict[tuple[float, float], list[Any]] = {}
        for b in doc.bundles:
            for end in (b.points[0], b.points[-1]):
                ends.setdefault(_key(end[0], end[1]), []).append(b)
        seen_pairs: set[tuple[str, str]] = set()
        pin_warned: set[tuple[float, float]] = set()
        for key, items in ends.items():
            for i, b1 in enumerate(items):
                for b2 in items[i + 1:]:
                    pair = tuple(sorted((b1.id, b2.id)))
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)
                    if len(b1.members) != len(b2.members):
                        out.append(Diagnostic(
                            level="error", code="bundle_width_mismatch",
                            message=(f"线束宽度不一致：{b1.name}[{len(b1.members)}] 与 "
                                     f"{b2.name}[{len(b2.members)}] 直接相连"),
                        ))
            for b in items:
                if key in pin_at:
                    if key not in pin_warned:
                        pin_warned.add(key)
                        out.append(Diagnostic(
                            level="warning", code="bundle_to_single",
                            message=(f"线束 {b.name}[{len(b.members)}] 接到了单个器件端口 "
                                     f"{pin_at[key].name}，会把成员短接到该节点"),
                        ))
                    continue
                if len(items) > 1:
                    continue
                if key in wire_ends:
                    out.append(Diagnostic(
                        level="warning", code="bundle_to_single",
                        message=f"线束 {b.name}[{len(b.members)}] 接到了单线上，会把成员短接到该节点",
                    ))
    return out


def _structural_diags(doc: CircuitDoc, nets: list[NetInfo], pin_net: dict[str, str]) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    net_by_id = {n.id: n for n in nets}
    module_cache: dict[str, bool] = {}
    label_text = {lb.id: lb.text.strip() for lb in doc.labels}

    # 同一网络上有不同网名 -> 冲突（例如 Q[7] 和 Q[8] 接在同一根线上）
    for n in nets:
        texts = sorted({label_text[x] for x in n.label_ids
                        if x in label_text and label_text[x]})
        if len(texts) > 1:
            out.append(Diagnostic(
                level="error", code="conflicting_labels", net_id=n.id,
                message=f"同一网络上有多个不同网名：{', '.join(texts)}，请删掉其中一个",
            ))
        for text in texts:
            if ":" in text and len(n.pins) == 1:
                out.append(Diagnostic(
                    level="warning", code="bundle_to_single", net_id=n.id,
                    message=f"数组线束 {text} 接到了单个器件端口，会把整组短接到这个节点",
                ))
                break

    # 重复器件名
    seen: dict[str, str] = {}
    for d in doc.devices:
        low = d.name.lower()
        if low in seen:
            out.append(Diagnostic(level="error", code="dup_name",
                                  message=f"器件名 {d.name} 重复", device_id=d.id))
        seen[low] = d.id
        if not d.name or not d.name[0].isalpha():
            out.append(Diagnostic(level="error", code="bad_name",
                                  message=f"器件名 {d.name} 必须以字母开头", device_id=d.id))

    # 引脚悬空
    for n in nets:
        if len(n.pins) <= 1 and not n.label_ids:
            if n.pins:
                pr = n.pins[0]
                out.append(Diagnostic(
                    level="warning", code="dangling_net",
                    message=f"{pr.device_name}.{pr.pin} 只连到自己（悬空节点 {n.name}）",
                    net_id=n.id, device_id=pr.device_id,
                ))

    for d in doc.devices:
        if d.type in ("K", "BUSTAP"):
            continue
        if d.type == "BLOCK" and not str(d.block_subckt or "").strip():
            out.append(Diagnostic(
                level="error", code="block_lost", device_id=d.id,
                message=f"模块实例 {d.name} 找不到封装定义（LOST），请右键重新链接模块",
            ))
        elif d.type == "BLOCK" and d.block_module:
            try:
                mid = str(d.block_module)
                if mid not in module_cache:
                    from .modules import load_module
                    module_cache[mid] = load_module(mid) is not None
                if not module_cache[mid]:
                    out.append(Diagnostic(
                        level="warning", code="block_module_missing", device_id=d.id,
                        message=f"模块实例 {d.name} 的库文件已丢失（LOST），可右键重新链接",
                    ))
            except Exception:  # noqa: BLE001
                pass
        for pname, (_x, _y) in d.pin_positions().items():
            nid = pin_net.get(f"{d.id}:{pname}")
            if nid is None:
                out.append(Diagnostic(level="warning", code="pin_unconnected",
                                      message=f"{d.name}.{pname} 未连接", device_id=d.id))
                continue
            net = net_by_id[nid]
            if len(net.pins) == 1 and not net.label_ids and d.type != "GND":
                out.append(Diagnostic(level="warning", code="pin_unconnected",
                                      message=f"{d.name}.{pname} 未连接到其它器件", device_id=d.id))

        if d.type in ("NMOS", "PMOS"):
            if d.model is None:
                out.append(Diagnostic(level="error", code="missing_model",
                                      message=f"{d.name} 没有绑定工艺库模型", device_id=d.id))
            for p in ("w", "l"):
                if not d.params.get(p):
                    out.append(Diagnostic(level="error", code="missing_param",
                                          message=f"{d.name} 缺少参数 {p}", device_id=d.id))
        elif d.type in ("V", "I"):
            if (d.params.get("waveform") or "dc") == "dc" and not d.params.get("dc"):
                out.append(Diagnostic(level="error", code="missing_param",
                                      message=f"{d.name} 缺少直流值", device_id=d.id))
        elif d.symbol.get("primary"):
            key = d.symbol["primary"]
            if not d.params.get(key):
                out.append(Diagnostic(level="error", code="missing_param",
                                      message=f"{d.name} 缺少参数 {key}", device_id=d.id))

        # 电压源短路
        if d.type == "V":
            p = pin_net.get(f"{d.id}:p")
            n = pin_net.get(f"{d.id}:n")
            if p and p == n:
                out.append(Diagnostic(level="error", code="vsource_short",
                                      message=f"{d.name} 两端接在同一节点，会短路", device_id=d.id))

    # 完全孤立的器件（所有引脚都只属于单引脚网络）
    for d in doc.devices:
        if d.type in ("GND", "K", "BUSTAP"):
            continue
        ns = [pin_net.get(f"{d.id}:{p}") for p in d.pin_positions()]
        if all(n is None or (net_by_id[n] and len(net_by_id[n].pins) <= 1) for n in ns if n):
            out.append(Diagnostic(level="warning", code="isolated_device",
                                  message=f"{d.name} 似乎没有接入电路", device_id=d.id))
    return out
