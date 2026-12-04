"""Recognize and draw series-parallel CMOS networks without changing terminal identities."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby, pairwise, product
from math import ceil

from .keepout import rect_overlap
from .library import _logical_lines
from .units import UnitError, parse_value


@dataclass(frozen=True)
class _Branch:
    top: str
    bottom: str
    device: str = ""
    parts: tuple[_Branch, ...] = ()
    series: bool = False

    def from_net(self, top):
        if top == self.top:
            return self
        parts = reversed(self.parts) if self.series else self.parts
        return _Branch(self.bottom, self.top, self.device,
                       tuple(b.from_net(b.bottom) for b in parts), self.series)


def _reduce(channels, top, bottom):
    """Reduce parallel edges and untapped degree-two junctions, not simple cycles."""
    neighbors = defaultdict(set)
    edges = {}

    def join(a, b, series):
        parts = tuple(p for c in (a, b) for p in (c.parts if c.series == series and c.parts else (c,)))
        return _Branch(a.top, b.bottom, parts=parts, series=series)

    def add(b):
        x, y = sorted((b.top, b.bottom))
        b = b.from_net(x)
        edges[x, y] = join(edges[x, y], b, False) if (x, y) in edges else b
        neighbors[x].add(y)
        neighbors[y].add(x)

    for channel in channels:
        add(channel)
    todo = sorted(neighbors, reverse=True)
    while todo:
        mid = todo.pop()
        if mid in (top, bottom) or len(neighbors[mid]) != 2:
            continue
        a, b = sorted(neighbors[mid])
        first = edges.pop(tuple(sorted((a, mid)))).from_net(a)
        second = edges.pop(tuple(sorted((mid, b)))).from_net(mid)
        neighbors[a].remove(mid)
        neighbors[b].remove(mid)
        neighbors[mid].clear()
        add(join(first, second, True))
        todo.extend((a, b))
    if len(edges) == 1:
        branch = edges.get(tuple(sorted((top, bottom))))
        if branch:
            return branch.from_net(top)
    return None


def _inverter_ports(dev, registry):
    """Only inspect a flat, four-terminal inverter with registered MOS model types."""
    if not registry:
        return None
    rows = [line.casefold().split() for line in _logical_lines(dev.block_subckt or "")]
    if len(rows) != 4 or rows[0][0] != ".subckt" or rows[-1][0] != ".ends":
        return None
    ports = rows[0][2:]
    if len(ports) != 4 or len(dev.block_pins) != 4 or rows[0][1] != (dev.block_name or "").casefold():
        return None
    devices = {}
    for row in rows[1:-1]:
        if len(row) < 6 or not row[0].startswith("m"):
            return None
        d, g, s, b, model = row[1:6]
        spec = registry.find_model(model)
        if not spec or b not in (d, s) or d == s:
            return None
        devices[spec[1]["type"]] = (g, d if s == b else s, b)
    if set(devices) != {"pmos", "nmos"}:
        return None
    (g, out, high), (ng, nout, low) = devices["pmos"], devices["nmos"]
    if (g, out) == (ng, nout) and len({g, out, high, low}) == 4 and set(ports) == {g, out, high, low}:
        return tuple(dev.block_pins[ports.index(n)]["name"] for n in (g, out, high, low))
    return None


def _control_ok(up, down, gates, inverted):
    def signature(branch, dual=False):
        if branch.device:
            return (gates[branch.device],)
        return (branch.series != dual, tuple(sorted((signature(b, dual) for b in branch.parts), key=repr)))

    if signature(up, True) == signature(down):
        return True

    # Non-dual networks can be three-state or use inverter-generated complementary inputs.
    controls = set(gates.values())
    links = defaultdict(list)
    for a, b in inverted:
        links[a].append(b)
        links[b].append(a)
    polarities, groups = {}, 0
    for gate in sorted(controls):
        if gate in polarities:
            continue
        todo = [(gate, False)]
        while todo:
            node, neg = todo.pop()
            if node in polarities:
                if polarities[node] != (groups, neg):
                    return False
                continue
            polarities[node] = (groups, neg)
            todo.extend((other, not neg) for other in links[node])
        groups += 1
        if groups > 8:
            return False

    def conducts(branch, state, active):
        if branch.device:
            i, neg = polarities[gates[branch.device]]
            return (state[i] ^ neg) == active
        combine = all if branch.series else any
        return combine(conducts(b, state, active) for b in branch.parts)

    outputs = {}
    for state in product((False, True), repeat=groups):
        u, d = conducts(up, state, False), conducts(down, state, True)
        if u and d:
            return False
        outputs[state] = int(u) - int(d)
    levels = set(outputs.values())
    if levels == {-1, 1}:
        return True
    # A three-state inverter either inverts both data values or floats for both.
    return levels == {-1, 0, 1} and any(
        all(out == -outputs[state[:i] + (not state[i],) + state[i+1:]] for state, out in outputs.items())
        for i in range(groups))


def _logic_groups(view, movable, roles, inverters, registry):
    kinds = {d.id: d.type for d in view.doc.devices}
    pins = view.pin_net
    adj = {k: defaultdict(list) for k in ("PMOS", "NMOS")}
    rails = {"PMOS": {n for n, role in roles.items() if role == "power"},
             "NMOS": {n for n, role in roles.items() if role == "ground"}}
    bulk_rails = {kind: set() for kind in adj}
    for did, kind in kinds.items():
        if kind not in adj:
            continue
        d, s, b = (pins[f"{did}:{p}"] for p in "DSB")
        if d == s:
            continue
        adj[kind][d].append((did, s))
        adj[kind][s].append((did, d))
        if b in (d, s) and roles[b] != ("ground" if kind == "PMOS" else "power"):
            bulk_rails[kind].add(b)

    for dev in view.doc.devices:
        if dev.type != "V":
            continue
        dc = dev.source_expr if dev.source_expr is not None else (
            dev.params.get("dc", "0") if dev.params.get("waveform", "dc").casefold() == "dc" else "")
        try:
            voltage = parse_value(dc.strip().lower().removeprefix("dc "))
        except UnitError:
            continue
        p, n = pins[f"{dev.id}:p"], pins[f"{dev.id}:n"]
        high, low = (p, n) if voltage > 0 else (n, p)
        if voltage and high in adj["PMOS"] and low in adj["NMOS"]:
            rails["PMOS"].add(high)
            rails["NMOS"].add(low)

    stops = rails["PMOS"] | rails["NMOS"]
    outputs = (adj["PMOS"].keys() & adj["NMOS"].keys()) - stops
    if not outputs:
        return []
    inferred_stops = stops | bulk_rails["PMOS"] | bulk_rails["NMOS"]
    inferred_rails = {kind: rails[kind] | bulk_rails[kind] for kind in adj}

    inverted = defaultdict(set)
    for cell in inverters:
        if cell.supply:
            inverted[cell.rails].add(cell.signals)
    for dev in view.doc.devices:
        if dev.type == "BLOCK" and (ports := _inverter_ports(dev, registry)):
            g, out, high, low = (pins[f"{dev.id}:{p}"] for p in ports)
            if len({g, out, high, low}) == 4:
                inverted[high, low].add((g, out))

    pin_refs = {n.id: n.pins for n in view.nets}

    def trace(kind, out, end_rails, boundaries):
        if not end_rails or out in boundaries:
            return None
        devices, ends, seen = {}, set(), {out}
        stack = [out]
        while stack:
            node = stack.pop()
            for did, other in adj[kind][node]:
                if did not in movable:
                    return None
                devices.setdefault(did, _Branch(node, other, did))
                if other in boundaries:
                    ends.add(other)
                elif other not in seen:
                    if any(p.pin not in ("D", "S", "B") or kinds[p.device_id] != kind for p in pin_refs[other]):
                        return None
                    seen.add(other)
                    stack.append(other)
        if len(ends) != 1:
            return None
        rail = next(iter(ends))
        if rail not in end_rails:
            return None
        return rail, devices

    candidates = []
    claims = Counter()
    for out in sorted(outputs):
        # Explicit rails take precedence over body ties at internal stack nodes.
        p, n = (trace(kind, out, rails[kind], stops) or trace(kind, out, inferred_rails[kind], inferred_stops)
                for kind in ("PMOS", "NMOS"))
        if not p or not n or p[0] == n[0]:
            continue
        high, ps = p
        low, ns = n
        ids = ps.keys() | ns.keys()
        if len(ids) <= 2:
            continue
        gates = {did: pins[f"{did}:G"] for did in ids}
        if {high, low, out} & set(gates.values()):
            continue
        up, down = _reduce(ps.values(), high, out), _reduce(ns.values(), out, low)
        # An SST-like output bank can share a drain without sharing any gates.
        # Use the same rail geometry, but do not infer a complementary logic gate.
        bank = (len(ps) >= 2 and len(ns) >= 2 and len(set(gates.values())) == len(ids)
                and all(pins[f"{did}:D"] == out and pins[f"{did}:S"] == pins[f"{did}:B"] == rail
                        for side, rail in ((ps, high), (ns, low)) for did in side))
        if up and down and (bank or _control_ok(up, down, gates, inverted[high, low])):
            candidates.append((up, down, ids))
            claims.update(ids)
    return [(p, n, ids) for p, n, ids in sorted(candidates, key=lambda c: min(c[2]))
            if all(claims[did] == 1 for did in ids)]


def place_logic(doc, view, movable, barriers, roles, inverters, registry, wire):
    devices = {d.id: d for d in doc.devices}
    nets = {n.id: n.name for n in view.nets}
    pin = view.pin_net
    pitch_x, pitch_y = 180, 120
    cells, boxes = set(), []

    def size(b):
        if b.device:
            return 1, 1
        widths, heights = zip(*(size(t) for t in b.parts))
        return (max(widths), sum(heights)) if b.series else (sum(widths), max(heights))

    def order(b, upper):
        if b.device:
            return nets[pin[f"{b.device}:G"]].casefold(), devices[b.device].name.casefold(), b.device
        if b.series:
            return order(b.parts[-1 if upper else 0], upper)
        return min(order(p, upper) for p in b.parts)

    for up, down, ids in _logic_groups(view, movable, roles, inverters, registry):
        x0 = ceil(min(devices[did].layout.x for did in ids)/10)*10
        y0 = ceil(min(devices[did].layout.y for did in ids)/10)*10
        wp, hp = size(up)
        wn, hn = size(down)
        while True:
            box = x0-90, y0-70, x0+(max(wp, wn)-1)*pitch_x+90, y0+(hp+hn-1)*pitch_y+70
            hits = [r for r in barriers + boxes if rect_overlap(box, r)]
            if not hits:
                break
            y0 = ceil((max(r[3] for r in hits)+70)/10)*10
        boxes.append(box)
        cells.update(ids)
        terminals = defaultdict(list)
        columns = defaultdict(list)
        body_ties = {}

        def draw(b, x, top, bottom, upper):
            if b.device:
                dev = devices[b.device]
                d_top = pin[f"{dev.id}:D"] == b.top
                dev.layout.x = x
                dev.layout.y = bottom-pitch_y//2 if upper else top+pitch_y//2
                dev.layout.rot, dev.layout.mirror = (0, False) if d_top else (180, True)
                pts = dev.pin_positions()
                columns[x].append(dev)
                for net, t, track in ((b.top, "D" if d_top else "S", top),
                                      (b.bottom, "S" if d_top else "D", bottom)):
                    terminals[net, track].append(((dev.id, t), pts[t]))
                    if pin[f"{dev.id}:B"] == net:
                        sx, sy = pts[t]
                        bx, by = pts["B"]
                        body_ties[dev.id] = sorted((sy, by))
                        wire((dev.id, "logic-body"), [(sx, sy), (bx+10, sy), (bx+10, by), (bx, by)])
            elif b.series:
                for i, t in enumerate(b.parts):
                    end = bottom if i == len(b.parts)-1 else top+size(t)[1]*pitch_y
                    draw(t, x, top, end, upper)
                    top = end
            else:
                for t in sorted(b.parts, key=lambda p: order(p, upper)):
                    draw(t, x, top, bottom, upper)
                    x += size(t)[0]*pitch_x

        output_y = y0+(hp-.5)*pitch_y
        draw(up, x0, y0-pitch_y//2, output_y, True)
        draw(down, x0, output_y, output_y+hn*pitch_y, False)
        for (_, y), endpoints in terminals.items():
            if len(endpoints) < 2:
                continue
            legs = defaultdict(list)
            for _, (x, py) in endpoints:
                legs[x].append(py)
            xs = sorted(legs)
            key = (min(endpoints)[0], "logic")
            if len(legs) > 1:
                wire((*key, "rail"), [(xs[0], y), (xs[-1], y)])
            for i, x in enumerate(xs):
                a, b = min(y, *legs[x]), max(y, *legs[x])
                if len(xs) > 1 and a < y < b:
                    # Without an endpoint here, the middle columns only cross the rail.
                    wire((*key, i), [(x, a), (x, y)])
                    wire((*key, i, "lower"), [(x, y), (x, b)])
                else:
                    wire((*key, i), [(x, a), (x, b)])

        for col in columns.values():
            col.sort(key=lambda d: d.layout.y)
            for _, run in groupby(enumerate(col), key=lambda item: (pin[f"{item[1].id}:G"],
                                                                     item[1].layout.y - item[0]*pitch_y)):
                group = [(d.id, d.pin_positions()["G"]) for _, d in run]
                if len(group) < 2:
                    continue
                x, start = group[0][1]
                end = group[-1][1][1]
                wire((group[0][0], "logic-gates"), [(x, start), (x-10, start), (x-10, end), (x, end)])
                for did, (_, y) in group[1:-1]:
                    wire((did, "logic-gate-tap"), [(x, y), (x-10, y)])
            for a, b in pairwise(col):
                if b.layout.y - a.layout.y != pitch_y or pin[f"{a.id}:B"] != pin[f"{b.id}:B"]:
                    continue
                if (a.id in body_ties) == (b.id in body_ties):
                    continue
                free, tied = (b, a) if a.id in body_ties else (a, b)
                x, y = free.pin_positions()["B"]
                lo, hi = body_ties[tied.id]
                wire((free.id, tied.id, "logic-bulk"), [(x, y), (x+10, y), (x+10, min(hi, max(lo, y)))])
    return cells, boxes
