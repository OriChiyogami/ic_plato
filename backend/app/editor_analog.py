"""Recognize common analog MOS motifs and draw their local connections."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import count
from math import ceil

from .keepout import rect_overlap


@dataclass(frozen=True)
class _Pair:
    devices: tuple[str, str]
    common: str
    outputs: tuple[str, str]


def _groups(view, kinds, movable, roles):
    # D and S are undirected for recognition only; drawing uses the actual pins.
    channels = defaultdict(dict)
    gates = {}
    for did in kinds:
        d, g, s = (view.pin_net[f"{did}:{pin}"] for pin in "DGS")
        if d != s:
            channels[d][did], channels[s][did] = s, d
            gates[did] = g

    names = {n.id: n.spice_name.casefold() for n in view.nets}
    cross = defaultdict(list)
    matches = []
    for common, legs in channels.items():
        reciprocal = defaultdict(list)
        for did, out in legs.items():
            if gates[did] not in (common, out):
                reciprocal[kinds[did], out, gates[did]].append(did)
        for (kind, out, gate), left in reciprocal.items():
            if names[out] < names[gate]:
                for a in left:
                    for b in reciprocal.get((kind, gate, out), ()):
                        cross[out, gate].append(_Pair((a, b), common, (out, gate)))

        if len(legs) != 3 or len({kinds[did] for did in legs}) != 1 or len(set(legs.values())) != 3:
            continue
        for a, out in legs.items():
            for ref, rail in channels[out].items():
                if kinds[ref] == kinds[a] or gates[ref] != out or rail in {common, *legs.values()}:
                    continue
                for b, other_out in legs.items():
                    if b == a:
                        continue
                    tail = next(did for did in legs if did not in (a, b))
                    control = {gates[did] for did in legs}
                    if len(control) == 3 and not control & {common, rail, *legs.values()}:
                        outputs = (out, other_out)
                        matches.extend((_Pair((a, b), common, outputs), _Pair((ref, load), rail, outputs), tail)
                                       for load, end in channels[other_out].items()
                                       if end == rail and kinds[load] == kinds[ref] and gates[load] == out)

    for outputs, pairs in cross.items():
        if any(roles[net] in ("power", "ground") for net in outputs):
            continue
        if len(pairs) == 1:
            matches.append((pairs[0], None, None))
        elif (len(pairs) == 2 and pairs[0].common != pairs[1].common
              and kinds[pairs[0].devices[0]] != kinds[pairs[1].devices[0]]):
            matches.append((*sorted(pairs, key=lambda p: kinds[p.devices[0]] != "PMOS"), None))

    def members(pair, other, tail):
        return set(pair.devices) | (set(other.devices) if other else set()) | ({tail} if tail else set())

    ids = [members(*match) for match in matches]
    claims = Counter(did for group in ids for did in group)
    for match, group in sorted(zip(matches, ids), key=lambda item: min(item[1])):
        if group <= movable and all(claims[did] == 1 for did in group):
            yield (*match, group)


def place_analog(doc, view, movable, barriers, roles, wire):
    devices = {d.id: d for d in doc.devices if d.type in ("PMOS", "NMOS")}
    kinds = {did: d.type for did, d in devices.items()}
    placed, boxes = set(), []
    for pair, other, tail, ids in _groups(view, kinds, movable, roles):
        x = ceil(min(devices[did].layout.x for did in ids)/10)*10
        y = ceil(min(devices[did].layout.y for did in ids)/10)*10
        height = 320 if tail else 160 if other else 0
        while True:
            box = (x-110, y-110, x+410, y+height+110)
            hits = [r for r in barriers + boxes if rect_overlap(box, r)]
            if not hits:
                break
            y = ceil((max(r[3] for r in hits)+110)/10)*10
        boxes.append(box)
        placed.update(ids)
        # Make x the leftmost symbol center, including on repeated arrangement.
        left = x+20 if tail else x-20
        right = left+300
        root = min(ids)
        wire_number = count()

        def draw(*points):
            wire((root, "analog", next(wire_number)), points)

        def mos(did, col, row, top_net, gate_right):
            dev = devices[did]
            top, bottom = ("D", "S") if view.pin_net[f"{did}:D"] == top_net else ("S", "D")
            dev.layout.x, dev.layout.y = col + (20 if gate_right else -20), row
            dev.layout.rot = 0 if top == "D" else 180
            dev.layout.mirror = gate_right == (top == "D")
            pts = dev.pin_positions()
            bx, by = pts["B"]
            jog = bx + (-10 if gate_right else 10)
            for pin in "DS":
                if view.pin_net[f"{did}:{pin}"] == view.pin_net[f"{did}:B"]:
                    sx, sy = pts[pin]
                    draw((sx, sy), (jog, sy), (jog, by), (bx, by))
            return pts[top], pts[bottom], pts["G"]

        def row(branch, yy, inside):
            pmos = kinds[branch.devices[0]] == "PMOS"
            return tuple(mos(did, col, yy, branch.common if pmos else out, facing)
                         for did, col, out, facing in zip(branch.devices, (left, right), branch.outputs,
                                                          (inside, not inside)))

        def rail(a, b, yy):
            draw(a, (a[0], yy), (b[0], yy), b)

        if tail:
            # Mirror load is diode-connected on the left; input gates face outward.
            sign = 1 if kinds[tail] == "NMOS" else -1
            load_y, input_y, tail_y = y+160-160*sign, y+160, y+160+160*sign
            i, j = row(pair, input_y, False), row(other, load_y, True)
            source, output = (1, 0) if sign > 0 else (0, 1)
            for a, b in zip(i, j):
                draw(a[output], b[source])
            rail(j[0][output], j[1][output], load_y-70*sign)
            draw(j[0][2], j[1][2])
            tap = j[0][2][0]+60
            middle = load_y+80*sign
            draw((tap, load_y), (tap, middle), (left, middle))
            top_net = pair.common if sign > 0 else next(view.pin_net[f"{tail}:{p}"] for p in "DS"
                                                        if view.pin_net[f"{tail}:{p}"] != pair.common)
            top, bottom, _ = mos(tail, (left+right)/2, tail_y, top_net, False)
            track = input_y+80*sign
            rail(i[0][source], i[1][source], track)
            draw(top if sign > 0 else bottom, ((left+right)/2, track))
        elif other:
            p, n = row(pair, y, True), row(other, y+160, True)
            rail(p[0][0], p[1][0], y-70)
            rail(n[0][1], n[1][1], y+230)
            spines = []
            for a, b, sign in zip(p, n, (1, -1)):
                draw(a[1], b[0])
                track = a[2][0]+60*sign
                draw(a[2], (track, y), (track, y+160), b[2])
                spines.append(track)
            # Two different Y tracks; only the ends form junctions at the opposite gates.
            draw((left, y+60), (spines[1], y+60))
            draw((right, y+100), (spines[0], y+100))
        else:
            a, b = row(pair, y, True)
            source, output, sign = (0, 1, 1) if kinds[pair.devices[0]] == "PMOS" else (1, 0, -1)
            rail(a[source], b[source], y-70*sign)
            for out, gate, dy, dx in ((a[output], b[2], 70, -60), (b[output], a[2], 100, 60)):
                draw(out, (out[0], y+dy*sign), (gate[0]+dx, y+dy*sign), (gate[0]+dx, y), gate)
    return placed, boxes
