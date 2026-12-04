"""Schematic conventions for common complementary MOS pairs."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby, pairwise
from math import ceil, sqrt
from uuid import NAMESPACE_URL, uuid5

from .editor_analog import place_analog
from .editor_cmos_feedback import place_feedback
from .editor_cmos_logic import place_logic
from .keepout import rect_overlap
from .model import Device, Wire
from .signal_names import signal_role


@dataclass(frozen=True)
class _Cell:
    p: Device
    n: Device
    signals: tuple[str, str]
    rails: tuple[str, str]
    left: tuple[str, str]
    right: tuple[str, str]
    supply: tuple[str, str] | None = None


def _name(dev):
    return tuple(int(s) if s.isdigit() else s for s in re.split(r"(\d+)", dev.name.casefold())), dev.id


def _identify(devices, view, roles):
    pin = {d.id: {p: view.pin_net[f"{d.id}:{p}"] for p in "DGSB"} for d in devices}
    ps = sorted((d for d in devices if d.type == "PMOS"), key=_name)
    gates, channels = defaultdict(list), defaultdict(list)
    for n in sorted((d for d in devices if d.type == "NMOS"), key=_name):
        v = pin[n.id]
        gates[v["G"]].append(n)
        channels[frozenset((v["D"], v["S"]))].append(n)

    def terminal(nodes, net):
        return "D" if nodes["D"] == net else "S"

    def opposite(port):
        return "D" if port == "S" else "S"

    used, cells = set(), []
    for p in ps:
        a = pin[p.id]
        for n in gates[a["G"]]:
            b = pin[n.id]
            common = {a["D"], a["S"]} & {b["D"], b["S"]}
            if n.id in used or len(common) != 1:
                continue
            output = next(iter(common))
            pa, nb = terminal(a, output), terminal(b, output)
            top, bottom = opposite(pa), opposite(nb)
            vdd, vss = a[top], b[bottom]
            if (len({a["G"], output, vdd, vss}) == 4
                    and (vdd == a["B"] or roles[vdd] == "power")
                    and (vss == b["B"] or roles[vss] == "ground")
                    and roles[vdd] != "ground" and roles[vss] != "power"):
                cells.append(_Cell(p, n, (a["G"], output), (vdd, vss), ("G", "G"), (pa, nb), (top, bottom)))
                used.update((p.id, n.id))
                break

    inverse = {frozenset(c.signals) for c in cells}
    incoming, outgoing = {c.signals[0] for c in cells}, {c.signals[1] for c in cells}

    def signal_order(net):
        if roles[net] == "input":
            return -2
        if roles[net] == "output":
            return 2
        return int(net in incoming) - int(net in outgoing)

    candidates, by_n = defaultdict(list), defaultdict(list)
    for p in ps:
        a = pin[p.id]
        ds = frozenset((a["D"], a["S"]))
        if p.id in used or len(ds) != 2 or a["G"] in ds or a["B"] in ds:
            continue
        for n in channels[ds]:
            b = pin[n.id]
            if n.id in used or b["G"] in ds or b["B"] in ds or len({a["G"], b["G"], a["B"], b["B"]}) != 4:
                continue
            score = frozenset((a["G"], b["G"])) in inverse
            candidates[p.id].append((score, n))
            by_n[n.id].append(score)

    for p in ps:
        options = candidates[p.id]
        if not options:
            continue
        best = max(score for score, _ in options)
        mates = [n for score, n in options if score == best and by_n[n.id].count(score) == 1
                 and score == max(by_n[n.id])]
        if len(mates) != 1:
            continue
        n = mates[0]
        a, b = pin[p.id], pin[n.id]
        left, right = sorted((a["S"], a["D"]), key=signal_order)
        pa, nb = terminal(a, left), terminal(b, left)
        cells.append(_Cell(p, n, (left, right), (a["B"], b["B"]), (pa, nb), (opposite(pa), opposite(nb))))
    return cells


def _flow(cells):
    drivers = {c.signals[1] for c in cells}
    starts = sorted(cells, key=lambda c: (c.signals[0] in drivers, _name(c.p)))
    readers = defaultdict(list)
    for c in starts:
        readers[c.signals[0]].append(c)
    seen = set()
    for cell in starts:
        stack = [cell]
        while stack:
            c = stack.pop()
            if c.p.id not in seen:
                seen.add(c.p.id)
                yield c
                stack.extend(reversed(readers[c.signals[1]]))


def _pose(c, x, y):
    if c.supply:
        flip_p, flip_n = c.right[0] == "D", c.right[1] == "S"
        poses = ((180 if flip_p else 0, flip_p), (180 if flip_n else 0, flip_n))
    else:
        ps, ns = c.left[0] == "S", c.left[1] == "S"
        poses = ((90 if ps else 270, not ps), (90 if ns else 270, ns))
    for dev, dy, (rot, mirror) in zip((c.p, c.n), (-80, 80), poses):
        dev.layout.x, dev.layout.y, dev.layout.rot, dev.layout.mirror = x, y+dy, rot, mirror


def _draw_cell(c, x, y, view, wire):
    _pose(c, x, y)
    p, n = c.p.pin_positions(), c.n.pin_positions()
    ports = []
    for direction, (a, b) in zip((-1, 1), (c.left, c.right)):
        start, end = p[a], n[b]
        if direction > 0 and c.supply:
            track = start[0]
            path = [start, end]
        else:
            track = start[0] + direction*(20 if c.supply else 40)
            path = [start, (track, start[1]), (track, end[1]), end]
        wire((c.p.id, c.n.id, direction), path)
        ports.append((track, y))
    if c.supply:
        for d, at, supply in zip((c.p, c.n), (p, n), c.supply):
            if view.pin_net[f"{d.id}:{supply}"] == view.pin_net[f"{d.id}:B"]:
                sx, sy = at[supply]
                bx, by = at["B"]
                wire((d.id, "body"), [(sx, sy), (bx+10, sy), (bx+10, by), (bx, by)])
    return ports


def place_cmos(doc, view, movable, barriers, prefer_labels, registry):
    nets = {n.id: n for n in view.nets}
    roles = {nid: signal_role(n.name) for nid, n in nets.items()}
    def make_wire(key, path):
        wid = uuid5(NAMESPACE_URL, repr(("cmos", key))).hex
        return Wire(id=f"wire_{wid}", points=[list(p) for p in path])

    def wire(key, path):
        doc.wires.append(make_wire(key, path))

    analog, analog_boxes = place_analog(doc, view, movable, barriers, roles, wire)
    movable = movable - analog
    mos = [d for d in doc.devices if d.id in movable and d.type in ("PMOS", "NMOS")]
    cells = _identify(mos, view, roles)
    stacked, rows = place_logic(doc, view, movable, barriers + analog_boxes, roles, cells, registry, wire)
    rows = analog_boxes + rows
    all_mos = [d for d in doc.devices if d.type in ("PMOS", "NMOS")]
    inverters = cells if len(mos) == len(all_mos) else _identify(all_mos, view, roles)
    feedback, boxes = place_feedback(doc, view, movable - stacked, barriers + rows, inverters, wire, _draw_cell)
    stacked |= feedback
    rows += boxes
    if stacked:
        cells = _identify([d for d in mos if d.id not in stacked], view, roles)
    stacked |= analog
    if not cells:
        return stacked, rows, []
    supply_trunks = []
    devices = [d for c in cells for d in (c.p, c.n)]
    domains = defaultdict(list)
    for c in cells:
        domains[c.rails].append(c)
    x0 = ceil(min(d.layout.x for d in devices)/10)*10
    y = ceil(min(d.layout.y for d in devices)/10)*10 + 80
    longest = max(len(nets[nid].name) for c in cells for nid in (*c.signals, *c.rails))
    pitch = max(300, min(400, ceil((190+longest*5)/10)*10))
    for _, domain in sorted(domains.items(), key=lambda item: tuple(nets[n].name for n in item[0])):
        order = list(_flow(domain))
        columns = min(8, max(4, ceil(sqrt(2*len(order)))))
        for i in range(0, len(order), columns):
            row = order[i:i+columns]
            while True:
                box = (x0-100, y-155, x0+len(row)*pitch-100, y+155)
                hits = [r for r in barriers + rows if rect_overlap(r, box)]
                if not hits:
                    break
                y = ceil((max(r[3] for r in hits)+155)/10)*10
            rows.append(box)
            ports = [_draw_cell(c, x0+j*pitch, y, view, wire) for j, c in enumerate(row)]
            for j, (a, b) in enumerate(pairwise(row)):
                net = a.signals[1]
                if net == b.signals[0] and roles[net] not in prefer_labels and len(nets[net].pins) <= 6:
                    wire((a.p.id, b.p.id, "stage"), [ports[j][1], ports[j+1][0]])
            for inverter, run in groupby(row, key=lambda c: c.supply is not None):
                if not inverter:
                    continue
                run = list(run)
                if len(run) < 2:
                    continue
                for i, rail_y in enumerate((y-140, y+140)):
                    ends = [(c.p if i == 0 else c.n).pin_positions()[c.supply[i]] for c in run]
                    trunk = make_wire((run[0].p.id, i, "supply-trunk"), [(ends[0][0], rail_y), (ends[-1][0], rail_y)])
                    drops = [make_wire((c.p.id, i, "supply-drop"), [p, (p[0], rail_y)]) for c, p in zip(run, ends)]
                    supply_trunks.append((trunk, drops))
            y += 340
    return stacked | {d.id for d in devices}, rows, supply_trunks
