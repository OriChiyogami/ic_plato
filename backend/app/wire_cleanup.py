"""Canonicalize local wire geometry without creating new contacts."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import pairwise

from .connectivity import EPS, SegmentIndex, build_view, on_segment, point_key
from .keepout import simplify_points


def trim_tee_tails(points, index, pins, wire_id=None):
    """A branch's final collinear leg is redundant if a single trunk covers it."""
    path = simplify_points(points)
    for _ in range(2):
        if len(path) >= 3:
            tee, old = path[-2:]
            if point_key(*old) not in pins:
                hits = [(wid, seg) for wid, seg in index.at(*tee)
                        if wid != wire_id and on_segment(*tee, *seg)]
                # Never land a new end on a third conductor or an unrelated pin.
                if (len(hits) == 1 and point_key(*tee) not in pins
                        and on_segment(*old, *hits[0][1])
                        and all(wid in (wire_id, hits[0][0]) or not on_segment(*old, *seg)
                                for wid, seg in index.at(*old))):
                    path.pop()
        path.reverse()
    return path


def trim_overlaps(doc, changed=None):
    index = SegmentIndex(doc.wires)
    pins = {point_key(*p) for d in doc.devices for p in d.pin_positions().values()}
    pins.update(point_key(*label.resolved_xy(doc)) for label in doc.labels)
    probed = {p.target.get("wire_id") for p in doc.probes}
    for wire in doc.wires:
        if (changed is None or wire.id in changed) and wire.id not in probed and not any(wire.open_ends or ()):
            trimmed = trim_tee_tails(wire.points, index, pins, wire.id)
            if len(trimmed) < len(simplify_points(wire.points)):
                wire.points = trimmed


def _prune_tails(doc, pins, protected):
    label_points = [label.resolved_xy(doc) for label in doc.labels]
    label_points = [p for p in label_points if not any(abs(x-p[0]) <= EPS and abs(y-p[1]) <= EPS for x, y in pins)]
    while True:
        index = SegmentIndex(doc.wires)
        ends = {w.id: {point_key(*w.points[0]), point_key(*w.points[-1])} for w in doc.wires}
        touches = {wid: points & pins for wid, points in ends.items()}
        cuts = defaultdict(set)
        bridges, labeled = set(), set()
        for wid, points in ends.items():
            for p in points:
                for other, seg in index.at(*p):
                    if other != wid and on_segment(*p, *seg):
                        touches[wid].add(p)
                        cuts[other, seg].add(p)
                        if p in pins and p not in ends[other]:
                            # This end may be the only contact from the pin to a through-wire.
                            bridges.add(wid)
        for p in label_points:
            for wid, seg in index.at(*p):
                if on_segment(*p, *seg):
                    cuts[wid, seg].add(p)
                    labeled.add(wid)
                    break

        changed, kept = False, []
        for wire in doc.wires:
            wid, path = wire.id, wire.points
            if wid in protected:
                kept.append(wire)
                continue
            last = len(path)-1
            attach = [(i, path[i]) for i in (0, last) if point_key(*path[i]) in touches[wid]]
            for i, (a, b) in enumerate(pairwise(path)):
                dx, dy = b[0]-a[0], b[1]-a[1]
                for x, y in cuts.get((wid, tuple(a+b)), ()):
                    t = max(0., min(1., ((x-a[0])*dx + (y-a[1])*dy) / (dx*dx+dy*dy))) if dx or dy else 0.
                    attach.append((i+t, [round(a[0]+dx*t, 6), round(a[1]+dy*t, 6)]))
            if not attach or max(attach)[0] - min(attach)[0] < 1e-7:
                if wid not in labeled and wid not in bridges:
                    changed = True
                    continue
            else:
                lo, start = min(attach)
                hi, end = max(attach)

                def unsafe(p):
                    k = point_key(*p)
                    return (k in pins and not any(k in s for other, s in ends.items() if other != wid)) or any(
                        other != wid and k not in ends[other] and on_segment(*p, *seg)
                        for other, seg in index.at(*p))

                # Don't turn a label at an interior crossing into an electrical junction.
                if lo and unsafe(start):
                    lo, start = 0, path[0]
                if hi < last and unsafe(end):
                    hi, end = last, path[-1]
                if lo or hi < last:
                    wire.points = [start, *(p for i, p in enumerate(path) if lo < i < hi), end]
                    changed = True
            kept.append(wire)
        doc.wires = kept
        if not changed:
            return


def clean_wires(doc):
    before = build_view(doc)
    pins = {point_key(*p) for d in doc.devices for p in d.pin_positions().values()}
    bus_points = {point_key(*p) for d in doc.devices if d.type == "BUSTAP" for p in d.pin_positions().values()}
    bus_points.update(point_key(*bundle.points[i]) for bundle in doc.bundles for i in (0, -1))
    probe_wires = {p.target.get("wire_id") for p in doc.probes}
    probe_nets = {p.target.get("net_id") for p in doc.probes}
    protected = {w.id for w in doc.wires if w.id in probe_wires or any(w.open_ends or ())
                 or any(point_key(*w.points[i]) in bus_points for i in (0, -1))}
    protected.update(w for n in before.nets if n.id in probe_nets and not n.pins for w in n.wire_ids)
    isolated = {w for n in before.nets if not (n.pins or n.label_ids or protected.intersection(n.wire_ids))
                for w in n.wire_ids}
    doc.wires = [w for w in doc.wires if w.id not in isolated]
    trim_overlaps(doc, {w.id for w in doc.wires} - protected)
    _prune_tails(doc, pins | bus_points, protected)
    # Splits made by the old double click can be joined without opening the net.
    index = SegmentIndex(doc.wires)
    ends = defaultdict(list)
    wires = {wire.id: wire for wire in doc.wires}
    replacements = {}
    def survivor(wid):
        while wid in replacements:
            wid = replacements[wid]
        return wid

    for wire in doc.wires:
        for i in (0, -1):
            ends[point_key(*wire.points[i])].append((wire.id, i))
    for p, pair in ends.items():
        if p in pins or p in bus_points or len(pair) != 2:
            continue
        (a, ai), (b, bi) = pair
        if a == b or a not in wires or b not in wires or a in protected or b in protected:
            continue
        first, second = wires[a], wires[b]
        if first.width != second.width or any(survivor(w) not in (a, b) and on_segment(*p, *s)
                                               for w, s in index.at(*p)):
            continue
        left = first.points if ai == -1 else first.points[::-1]
        right = second.points if bi == 0 else second.points[::-1]
        q, r = left[-2], right[1]
        if q == r or not on_segment(*p, *q, *r):
            continue
        # At degree two, a straight splice keeps all through-contacts and labels.
        flags_a = first.open_ends or (False, False)
        flags_b = second.open_ends or (False, False)
        flags = (flags_a[-1 if ai == 0 else 0], flags_b[-1 if bi == 0 else 0])
        first.points = simplify_points(left + right[1:])
        first.open_ends = flags if any(flags) else None
        replacements[b] = a
        del wires[b]
        far = point_key(*right[-1])
        ends[far] = [(a, -1) if w == b else (w, i) if w != a else (a, 0)
                     for w, i in ends[far]]
        start = point_key(*left[0])
        ends[start] = [(a, 0) if w == a else (w, i) for w, i in ends[start]]
    doc.wires = list(wires.values())

    after = build_view(doc)
    def key(net):
        return (tuple((p.device_id, p.pin) for p in net.pins), tuple(net.label_ids),
                tuple(sorted({survivor(w) for w in net.wire_ids} & wires.keys())))

    expected = [n for n in before.nets if not n.wire_ids or any(key(n))]
    signature = Counter((key(n), n.spice_name) for n in expected)
    if signature != Counter((key(n), n.spice_name) for n in after.nets):
        # Erasing a floating component must not shift the surviving anonymous node numbers.
        names = dict(doc.anonymous_names or {})
        for net in expected:
            if net.label_ids or net.is_ground:
                continue
            if net.pins:
                ref = net.pins[0]
                names[f"pin:{ref.device_id}:{ref.pin}"] = net.spice_name
            elif kept := key(net)[2]:
                names[f"wire:{kept[0]}"] = net.spice_name
        doc.anonymous_names = names or None
        after = build_view(doc)

    if signature != Counter((key(n), n.spice_name) for n in after.nets):
        raise ValueError("整理会改变网络或节点名，已保留原走线")
    net_ids = {(key(n), n.spice_name): n.id for n in after.nets}
    remap = {n.id: net_ids[key(n), n.spice_name] for n in expected}
    wire_nets = {wid: n.id for n in after.nets for wid in n.wire_ids}
    for probe in doc.probes:
        t = probe.target
        if t.get("wire_id") in wire_nets:
            t["net_id"] = wire_nets[t["wire_id"]]
        elif t.get("net_id") in remap:
            t["net_id"] = remap[t["net_id"]]
