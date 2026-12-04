"""Layout for a rail-to-rail MOS feedback stack with a switched tap."""
from collections import Counter, defaultdict
from dataclasses import replace
from itertools import pairwise
from math import ceil

from .keepout import rect_overlap


def _stacks(view, movable, inverters):
    kinds = {d.id: d.type for d in view.doc.devices if d.type in ("PMOS", "NMOS")}
    pins = view.pin_net
    channels, gates = defaultdict(list), {}
    for did in kinds:
        d, s, g = (pins[f"{did}:{p}"] for p in "DSG")
        if d != s:
            channels[d].append((did, s))
            channels[s].append((did, d))
            gates[did] = g

    matches = []
    for (x, q), (high, low) in sorted({(c.signals, c.rails) for c in inverters if c.supply}):
        for kind, first, last in (("PMOS", high, low), ("NMOS", low, high)):
            for a, mid in channels[first]:
                if kinds[a] != kind or gates[a] != q or len(channels[mid]) != 2:
                    continue
                b, tap = next(edge for edge in channels[mid] if edge[0] != a)
                if kinds[b] != kind or len(channels[tap]) != 3 or len({high, low, x, q, mid, tap}) != 6:
                    continue
                for c, rail in channels[tap]:
                    if rail != last or kinds[c] == kind or gates[c] != q:
                        continue
                    sw, other = next(edge for edge in channels[tap] if edge[0] not in (b, c))
                    if (other != x or kinds[sw] != kinds[c]
                            or len({high, low, x, q, mid, tap, gates[b], gates[sw]}) != 8):
                        continue
                    legs = ((a, first, mid), (b, mid, tap), (c, tap, last))
                    if kind == "NMOS":
                        legs = tuple((did, below, above) for did, above, below in reversed(legs))
                    matches.append((legs, sw, tap, {a, b, c, sw}, (x, q), (high, low)))
    claims = Counter(did for _, _, _, ids, _, _ in matches for did in ids)
    return [m for m in sorted(matches, key=lambda m: min(m[3]))
            if m[3] <= movable and all(claims[did] == 1 for did in m[3])]


def place_feedback(doc, view, movable, barriers, cells, wire, draw_cell):
    devices = {d.id: d for d in doc.devices}
    pins = view.pin_net
    placed, boxes = set(), []
    stacks = _stacks(view, movable, cells)
    stack_members = {did for _, _, _, ids, _, _ in stacks for did in ids}
    readers = Counter((sig, rails) for *_, sig, rails in stacks)
    for legs, switch, tap, ids, sig, rails in stacks:
        # Fold the return inverter and the clock-matched input switch into this stage
        # only when they belong to a unique loop and are inside the selection.
        available = movable - placed - stack_members
        peers = [c for c in cells if c.rails == rails and {c.n.id, c.p.id} <= available]
        drivers = [c for c in peers if c.supply and c.signals == sig]
        inv = drivers[0] if len(drivers) == readers[sig, rails] == 1 else None
        clocks = {pins[f"{legs[1][0]}:G"], pins[f"{switch}:G"]}
        gates = [c for c in peers if not c.supply and sig[0] in c.signals
                 and {pins[f"{d.id}:G"] for d in (c.p, c.n)} == clocks]
        gate = gates[0] if inv and len(gates) == 1 else None
        for cell in (inv, gate):
            if cell:
                ids = ids | {cell.p.id, cell.n.id}
        x = ceil(min(devices[d].layout.x for d in ids)/10)*10
        y = ceil(min(devices[d].layout.y for d in ids)/10)*10
        # The input switch feeds the inverter above the stack; X returns on the left and Q on the right.
        offset = 370 if gate else 280
        while True:
            box = (x-100, y-65, x+offset+95 if inv else x+275, y+(525 if inv else 345))
            hits = [r for r in barriers + boxes if rect_overlap(box, r)]
            if not hits:
                break
            y = ceil((max(r[3] for r in hits)+65)/10)*10
        boxes.append(box)
        placed.update(ids)
        if inv:
            ix, iy = x+offset-130, y+80
            inlet, outlet = draw_cell(inv, ix, iy, view, wire)
            if gate:
                if gate.signals[1] != sig[0]:
                    gate = replace(gate, signals=gate.signals[::-1], left=gate.right, right=gate.left)
                _, feed = draw_cell(gate, x, iy, view, wire)
                wire((switch, "input"), [feed, inlet])
            x, y = x+offset, y+180
        side = -1 if inv else 1

        def pose(did, cx, cy, rot, mirror):
            lay = devices[did].layout
            lay.x, lay.y = cx, cy
            lay.rot, lay.mirror = ((-rot) % 360, not mirror) if inv else (rot, mirror)
            pts = devices[did].pin_positions()
            bx, by = pts["B"]
            for port in "DS":
                if pins[f"{did}:B"] == pins[f"{did}:{port}"]:
                    sx, sy = pts[port]
                    path = ([(sx, sy), (sx, by+10), (bx, by+10), (bx, by)] if did == switch else
                            [(sx, sy), (bx+10*side, sy), (bx+10*side, by), (bx, by)])
                    wire((did, "feedback-bulk"), path)
            return pts

        columns = []
        for i, (did, above, _) in enumerate(legs):
            top, bottom = ("D", "S") if pins[f"{did}:D"] == above else ("S", "D")
            at = pose(did, x, y+140*i, 0 if top == "D" else 180, top == "S")
            columns.append((at[top], at[bottom], at["G"]))
        for i, (a, b) in enumerate(pairwise(columns)):
            wire((switch, "feedback-stack", i), [a[1], b[0]])
            if legs[i][2] == tap:
                joint = a[1][0], (a[1][1]+b[0][1])/2
        port = "D" if pins[f"{switch}:D"] == tap else "S"
        at = pose(switch, x+210*side, joint[1]-20, 270 if port == "D" else 90, port == "D")
        wire((switch, "feedback-tap"), [at[port], joint])
        a, b = columns[0][2], columns[-1][2]
        gx = a[0]-20*side
        wire((switch, "feedback-gates"), [a, (gx, a[1]), (gx, b[1]), b])
        if inv:
            wire((switch, "feedback-q"), [outlet, (gx, outlet[1]), (gx, a[1])])
            end = at["S" if port == "D" else "D"]
            lead = (end[0]-20, iy)
            path = [lead, (lead[0], end[1]), end]
            wire((switch, "feedback-x"), path if gate else [inlet, *path])
    return placed, boxes
