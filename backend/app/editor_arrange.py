"""Whole-sheet placement and low-clutter routing for an existing netlist."""
from __future__ import annotations

from collections import defaultdict, deque
from functools import lru_cache
from itertools import combinations, pairwise
from math import ceil, floor, sqrt
from uuid import NAMESPACE_URL, uuid5

from .connectivity import SegmentIndex, build_view, on_segment, point_key
from .editor_cmos import place_cmos
from .editor_layered import place_layered_mos
from .editor_layout import RigidMove, group_wires, island_members, remember_node_names
from .keepout import keepout_rect, obstacles, path_clear, placement_rect, rect_overlap, route_segment, simplify_points
from .model import Label, Wire
from .signal_names import signal_role
from .wire_cleanup import _prune_tails

LABEL_ROLES = {"power", "ground", "clock", "control", "bus"}
RAIL_ROLES = {"power", "ground"}
PASSIVES = {"R", "C", "L"}
SLOT_GAP = 34
MAX_LINK = 220


def _length(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _segments(points, wid):
    return [(a, b, wid) for a, b in pairwise(points)]


def _crossings(path, segments):
    hits = set()
    for a, b in pairwise(path):
        axis = int(a[0] != b[0])  # constant coordinate of this orthogonal segment
        other = 1 - axis
        for c, d, _ in segments:
            if c[axis] == d[axis]:
                continue
            t = (a[axis] - c[axis]) / (d[axis] - c[axis])
            v = c[other] + t*(d[other] - c[other])
            if 0 <= t <= 1 and min(a[other], b[other]) <= v <= max(a[other], b[other]):
                hits.add(point_key(v, a[1]) if axis else point_key(a[0], v))
    return hits


def _id(kind, *keys):
    return kind + "_" + uuid5(NAMESPACE_URL, repr((kind, keys))).hex


def _pin(ref):
    return ref.device_id, ref.pin


def _rail_pin(dev, pin, role):
    if dev.type == "BLOCK":
        return signal_role(pin) == role
    return (dev.type == "V" or dev.type == "GND" and role == "ground"
            or dev.type in ("PMOS", "NMOS") and pin in ("D", "S"))


def _pairs(view, devices):
    for net in view.nets:
        if net.is_ground or not 2 <= len(net.pins) <= 4 or signal_role(net.name) in LABEL_ROLES:
            continue
        if any(devices[p.device_id].type == "BLOCK" and signal_role(p.pin) in LABEL_ROLES for p in net.pins):
            continue
        for a, b in combinations(map(_pin, net.pins), 2):
            if a[0] != b[0]:
                yield net.id, a, b, 1 / (len(net.pins) - 1)


def _pack(order, width, footprints, fixed, origin):
    x0, y = origin
    x, bottom = x0, y
    placed = {}
    for did in order:
        left, top, right, down = footprints[did]
        w, h = ceil((right-left)/10)*10, ceil((down-top)/10)*10
        while True:
            if x0 < x and x + w > x0 + width:
                x, y = x0, bottom
            box = (x, y, x+w, y+h)
            blocker = max((r[2] for r in fixed if rect_overlap(box, r)), default=x)
            if blocker <= x:
                break
            if bottom == y and x == x0 and blocker + w > x0 + width:
                # Starting row is occupied by fixed artwork; move below it.
                y = bottom = ceil(max(r[3] for r in fixed if rect_overlap(box, r))/10)*10
            else:
                x = ceil(blocker/10)*10
                bottom = max(bottom, y+h)
        placed[did] = (ceil((x-left)/10)*10, ceil((y-top)/10)*10)
        x += w + 10
        bottom = max(bottom, y+h+10)
    return placed


def _nearest_offset(boxes, obstacles):
    if not any(rect_overlap(box, r) for box in boxes for r in obstacles):
        return 0, 0
    offsets = {(dx, dy) for x0, y0, x1, y1 in boxes for a, b, c, d in obstacles for dx, dy in (
        (ceil((c-x0)/10)*10, 0), (floor((a-x1)/10)*10, 0),
        (0, ceil((d-y0)/10)*10), (0, floor((b-y1)/10)*10))}
    return next((dx, dy) for dx, dy in sorted(offsets, key=lambda d: (abs(d[0])+abs(d[1]), d[1] != 0, -d[0], -d[1]))
                if not any(rect_overlap((l+dx, t+dy, r+dx, b+dy), other)
                           for l, t, r, b in boxes for other in obstacles))


def _space_arrays(doc, devices, anchored, artwork):
    array_ids = {did for array in doc.arrays for did in array.device_ids}
    fixed = anchored | array_ids
    for array in doc.arrays:
        members = sorted((devices[did] for did in array.device_ids if did in devices),
                         key=lambda d: d.array_index if d.array_index is not None else 0)
        if len(members) < 2 or any(d.id in anchored for d in members):
            continue
        if [d.array_index for d in members] != list(range(len(members))):
            continue
        base = members[0].layout
        dx, dy = members[1].layout.x - base.x, members[1].layout.y - base.y
        if bool(dx) == bool(dy) or any(abs(d.layout.x - base.x - dx*i) > 1e-5 or
                                       abs(d.layout.y - base.y - dy*i) > 1e-5 for i, d in enumerate(members)):
            continue
        boxes = [placement_rect(d) for d in members]
        axis = 0 if dx else 1
        delta = dx or dy
        pitch = delta
        if any(rect_overlap(a, b) for a, b in pairwise(boxes)):
            # Each neighbor pair contributes its actual facing extents, including clearance.
            span = max(abs(delta) + (a[axis+2]-b[axis] if delta > 0 else b[axis+2]-a[axis])
                       for a, b in pairwise(boxes))
            pitch = (1 if delta > 0 else -1) * ceil(span/10)*10
        offsets = [(i*(pitch-delta) if axis == 0 else 0,
                    i*(pitch-delta) if axis == 1 else 0) for i in range(len(members))]
        placed = [tuple(box[j] + offset[j % 2] for j in range(4)) for box, offset in zip(boxes, offsets)]
        neighbors = artwork + [placement_rect(devices[did]) for did in fixed - {d.id for d in members}
                               if did in devices]
        for d in devices.values():
            if d.type == "BLOCK" and d.id not in fixed:
                box = placement_rect(d)
                if not any(rect_overlap(box, old) for old in boxes):
                    neighbors.append(box)
        tx, ty = _nearest_offset(placed, neighbors)
        for member, (x, y) in zip(members, offsets):
            member.layout.x += x + tx
            member.layout.y += y + ty
        if pitch != delta:
            array.rule.pitch_x, array.rule.pitch_y = (pitch, 0) if axis == 0 else (0, pitch)


def _wire_bounds(wires):
    return [(min(a[0], b[0])-8, min(a[1], b[1])-8, max(a[0], b[0])+8, max(a[1], b[1])+8)
            for line in wires for a, b in pairwise(line.points)]


def _anchor_blocks(devices, fixed_devs, artwork):
    boxes = artwork + [placement_rect(devices[did]) for did in fixed_devs]
    displaced = []
    for dev in devices.values():
        if dev.type != "BLOCK" or dev.id in fixed_devs:
            continue
        box = placement_rect(dev)
        if any(rect_overlap(box, r) for r in boxes):
            displaced.append(dev)
        else:
            boxes.append(box)
            fixed_devs.add(dev.id)
    return displaced


def _separate_blocks(displaced, obstacles):
    for dev in displaced:
        x0, y0, x1, y1 = placement_rect(dev)
        dx, dy = _nearest_offset([(x0, y0, x1, y1)], obstacles)
        dev.layout.x += dx
        dev.layout.y += dy
        obstacles.append((x0+dx, y0+dy, x1+dx, y1+dy))


def _place_passives(view, devices, movable, blocked):
    """Place unambiguous branch loads symmetrically, then bring lone passives near their pins."""
    roles = {n.id: "ground" if n.is_ground else signal_role(n.name) for n in view.nets}
    label_only = {"clock", "control", "bus"}
    groups, anchors = defaultdict(list), defaultdict(list)
    passives = {}
    for net in view.nets:
        if roles[net.id] in label_only:
            continue
        for p in net.pins:
            dev = devices[p.device_id]
            if roles[net.id] in RAIL_ROLES and not _rail_pin(dev, p.pin, roles[net.id]):
                continue
            if dev.id not in movable and (dev.type in ("BLOCK", "V", "I", "GND") or
                                          dev.type in ("PMOS", "NMOS") and p.pin in "DS"):
                anchors[net.id].append(dev.pin_positions()[p.pin])
    for did in sorted(movable):
        if (dev := devices[did]).type not in PASSIVES:
            continue
        a, b = (view.pin_net[f"{did}:{pin}"] for pin in "12")
        passives[did] = (a, b)
        if a != b:
            for common, branch, pin in ((a, b, "2"), (b, a, "1")):
                if roles[common] not in label_only:
                    groups[dev.type, common].append((did, branch, pin))

    placed = set()
    for (_, common), pair in groups.items():
        if len(pair) != 2:
            continue
        (a, na, pa), (b, nb, pb) = pair
        if na == nb or {a, b} & placed:
            continue
        fits = []
        for x, y in anchors[na]:
            for xx, yy in anchors[nb]:
                if y != yy or not 90 <= abs(x-xx) <= 440:
                    continue
                rail = min(anchors[common], key=lambda p: _length(p, ((x+xx)/2, y)), default=None)
                if rail and (_length(rail, ((x+xx)/2, y)) > 440 or rail[1] == y):
                    continue
                direction = -1 if rail and rail[1] < y else 1
                sign = 1 if x < xx else -1
                for offset in (0, 70, 90):
                    # Try an aligned row first, then a symmetric pair outside the columns.
                    cy = y if offset else y+100*direction
                    fits.append((abs(rail[1]-y) if rail else 0, offset, x-offset*sign, xx+offset*sign, cy, direction))
        da, db = devices[a], devices[b]
        original = da.layout.model_copy(), db.layout.model_copy()
        for _, _, x, xx, y, direction in sorted(fits):
            for dev, px, pin in ((da, x, pa), (db, xx, pb)):
                dev.layout.x, dev.layout.y = px, y
                dev.layout.rot, dev.layout.mirror = (0 if (pin == "2") == (direction < 0) else 180), False
            boxes = (placement_rect(da, 18), placement_rect(db, 18))
            if not rect_overlap(*boxes) and not any(rect_overlap(r, q) for r in boxes for q in blocked):
                blocked.extend(boxes)
                placed.update((a, b))
                break
        else:
            da.layout, db.layout = original

    for did, (a, b) in passives.items():
        if did in placed or not any(anchors[n] and roles[n] not in LABEL_ROLES for n in (a, b)):
            continue
        dev = devices[did]
        original = dev.layout.model_copy()
        centers = set(anchors[a] + anchors[b])
        for p in anchors[a]:
            if anchors[b]:
                q = min(anchors[b], key=lambda q: _length(p, q))
                if _length(p, q) <= MAX_LINK:
                    centers.add(tuple((p[i]+q[i])/2 for i in range(2)))
        slots = {(round((x+dx)/10)*10, round((y+dy)/10)*10) for x, y in centers
                 for dx, dy in ((0, 0), (0, 90), (0, -90), (80, 0), (-80, 0))}
        best = None
        for x, y in sorted(slots):
            for rot in (0, 90, 180, 270):
                dev.layout.x, dev.layout.y, dev.layout.rot, dev.layout.mirror = x, y, rot, False
                box = placement_rect(dev, 18)
                if any(rect_overlap(box, r) for r in blocked):
                    continue
                points, dirs = dev.pin_positions(), dev.pin_directions()
                cost = 0
                for pin, net in zip("12", (a, b)):
                    p, (dx, dy) = points[pin], dirs[pin]
                    cost += min((min(MAX_LINK+30, _length(p, q) + max(0, dx*(p[0]-q[0])+dy*(p[1]-q[1])))
                                 for q in anchors[net]), default=0)
                if cost < MAX_LINK+30 and (best is None or cost < best[0]):
                    best = cost, x, y, rot, box
        if best is None:
            dev.layout = original
        else:
            _, dev.layout.x, dev.layout.y, dev.layout.rot, box = best
            blocked.append(box)
            placed.add(did)
    return placed


def _bounds(boxes):
    return tuple(fn(r[i] for r in boxes) for i, fn in enumerate((min, min, max, max)))


def _place(out, moveable, pairs, artwork, input_devices, groups=(), carried=None):
    if not moveable:
        return
    devices = {d.id: d for d in out.devices}
    positions = {d.id: (d.layout.x, d.layout.y) for d in out.devices}
    units = {g.device_ids[0]: g.device_ids for g in groups}
    grouped = {d for ids in units.values() for d in ids}
    units.update({d: [d] for d in moveable - grouped})
    unit_of = {did: root for root, ids in units.items() for did in ids}
    moveable = units.keys()
    boxes = {d.id: placement_rect(d, SLOT_GAP) for d in out.devices}
    fixed = artwork + [r for did, r in boxes.items() if did not in unit_of]
    for g in groups:
        boxes[g.device_ids[0]] = _bounds([boxes[d] for d in g.device_ids] + _wire_bounds(carried[g.id]))
    footprints = {did: tuple(boxes[did][i] - positions[did][i % 2] for i in range(4)) for did in moveable}
    affinity = defaultdict(lambda: defaultdict(float))
    for _, (a, _), (b, _), weight in pairs:
        a, b = unit_of.get(a, a), unit_of.get(b, b)
        if a != b:
            affinity[a][b] += weight
            affinity[b][a] += weight
    name = lambda did: (devices[did].name.casefold(), did)
    input_devices = {unit_of.get(d, d) for d in input_devices}
    starts = sorted(moveable, key=lambda did: (did not in input_devices, len(affinity[did]), name(did)))
    visited, flow = set(), []
    for root in starts:
        if root in visited:
            continue
        agenda = deque([root])
        visited.add(root)
        while agenda:
            did = agenda.popleft()
            flow.append(did)
            for near in sorted(affinity[did], key=lambda b: (-affinity[did][b], name(b))):
                if near in moveable and near not in visited:
                    visited.add(near)
                    agenda.append(near)

    origin = tuple(ceil(min(positions[d][i] for d in moveable)/10)*10 for i in range(2))
    size = sqrt(sum((r-l+10)*(b-t+10) for l, t, r, b in footprints.values()))

    def score(layout):
        loc = {**positions}
        for did, root in unit_of.items():
            loc[did] = tuple(p+n-o for p, n, o in zip(positions[did], layout[root], positions[root]))
        length = sum(w*_length(loc[a[0]], loc[b[0]]) for _, a, b, w in pairs)
        span = sum(max(loc[d][i] + footprints[d][i+2] for d in moveable)
                   - min(loc[d][i] + footprints[d][i] for d in moveable) for i in range(2))
        return length + 0.8 * span

    placed = min((_pack(order, size * ratio, footprints, fixed, origin)
                  for order in (flow, flow[::-1], sorted(moveable, key=name)) for ratio in (1.05, 1.45, 1.95)),
                 key=score)
    for did, (x, y) in placed.items():
        px, py = positions[did]
        move = RigidMove((px, py), (x-px, y-py))
        for member in units[did]:
            devices[member].layout = move.layout(devices[member].layout)

    # Fit orientations to actual terminals, not the centers of the symbols.
    neighbors = defaultdict(list)
    for _, a, b, weight in pairs:
        if a[0] in unit_of and unit_of[a[0]] == unit_of.get(b[0]):
            continue
        neighbors[a[0]].append((a[1], b, weight))
        neighbors[b[0]].append((b[1], a, weight))
    poses = {d.id: d.pin_positions() for d in out.devices}
    group_boxes = {g.device_ids[0]: tuple(placed[g.device_ids[0]][i % 2] + v
                                         for i, v in enumerate(footprints[g.device_ids[0]])) for g in groups}
    boxes = {d.id: placement_rect(d, gap=20) for d in out.devices}
    boxes.update(group_boxes)
    for did in grouped - group_boxes.keys():
        boxes.pop(did)
    def orient_cost(dev, pins):
        dirs = dev.pin_directions()
        cost = 0.
        for pin, (other, port), weight in neighbors[dev.id]:
            a, b = pins[pin], poses[other][port]
            dx, dy = dirs.get(pin, (0, 0))
            away = dx*(a[0]-b[0]) + dy*(a[1]-b[1])
            cost += weight*(_length(a, b) + min(max(0, away), 100) * .4)
        return cost

    for order in (flow, flow[::-1]):
        for did in order:
            dev = devices[did]
            if did in group_boxes:
                members = [devices[d] for d in units[did]]
                original = [d.layout for d in members]
                start = dev.layout.x, dev.layout.y
                l, t, r, b = boxes[did]
                best = sum(orient_cost(d, poses[d.id]) for d in members), original, boxes[did]
                for rot in (90, 180, 270):
                    turn = RigidMove(start, rot=rot)
                    a, z = turn.point((l, t)), turn.point((r, b))
                    box = min(a[0], z[0]), min(a[1], z[1]), max(a[0], z[0]), max(a[1], z[1])
                    if any(rect_overlap(box, other) for other in artwork) or any(
                            other_id != did and rect_overlap(box, other) for other_id, other in boxes.items()):
                        continue
                    layouts = [turn.layout(lay) for lay in original]
                    for d, lay in zip(members, layouts):
                        d.layout = lay
                    cost = sum(orient_cost(d, d.pin_positions()) for d in members)
                    if cost < best[0] - 1e-6:
                        best = cost, layouts, box
                _, layouts, boxes[did] = best
                for d, lay in zip(members, layouts):
                    d.layout = lay
                    poses[d.id] = d.pin_positions()
                continue
            if not neighbors[did]:
                continue
            start = dev.layout.rot, dev.layout.mirror
            best = (orient_cost(dev, poses[did]), start, poses[did], boxes[did])
            for rot in (0, 90, 180, 270):
                for mirror in (False, True):
                    if (rot, mirror) == start:
                        continue
                    dev.layout.rot, dev.layout.mirror = rot, mirror
                    pins = dev.pin_positions()
                    cost = orient_cost(dev, pins)
                    if cost >= best[0] - 1e-6:
                        continue
                    box = placement_rect(dev, gap=20)
                    if not any(rect_overlap(box, other) for other in artwork) and not any(
                            other_id != did and rect_overlap(box, r) for other_id, r in boxes.items()):
                        best = (cost, (rot, mirror), pins, box)
            _, (dev.layout.rot, dev.layout.mirror), poses[did], boxes[did] = best


def _elbows(p, s, t, q):
    return [p, s, (t[0], s[1]), t, q], [p, s, (s[0], t[1]), t, q]


def _local_path(path, direct, obs, fixed, avoid, gate, limit=MAX_LINK):
    length = sum(_length(c, d) for c, d in pairwise(path))
    if (len(path) > (4 if gate else 5) or length > min(limit, direct*1.35+10)
            or not path_clear(path, obs, 4, fixed)):
        return None
    if any(any(on_segment(*r, *c, *d) for c, d in pairwise(path)) for r in avoid):
        return None
    return length + (len(path)-2)*18


def _passive_routes(out, before, movable, frozen, boundary=None, reposition=()):
    devices = {d.id: d for d in out.devices}
    passive = {did for did in movable if devices[did].type in PASSIVES}
    if not passive and not boundary:
        return
    pins = {d.id: d.pin_positions() for d in out.devices}
    dirs = {d.id: d.pin_directions() for d in out.devices}
    lines = [*out.wires, *out.bundles]
    fixed = [s for w in lines for s in _segments(w.points, w.id)]
    ends = {point_key(*w.points[i]) for w in lines for i in (0, -1)}
    obs = {did: r for r, did in obstacles(out)}
    boxes = {d.id: placement_rect(d) for d in out.devices}
    nets = {n.id: n for n in before.nets}
    roles = {n.id: "ground" if n.is_ground else signal_role(n.name) for n in before.nets}

    # Inspect physical islands even for raw SPICE (where node names also join nets).
    owners = {}
    physical_pins, physical_wires = island_members(build_view(out.model_copy(update={"labels": []})))
    for island, wires in physical_wires.items():
        refs = physical_pins[island]
        original = {before.pin_net[f"{p.device_id}:{p.pin}"] for p in refs}
        if len(original) == 1:
            nid = next(iter(original))
            role = roles[nid]
            if role not in RAIL_ROLES or any(_rail_pin(devices[d], p, role) for d, p in map(_pin, refs)):
                owners.update((w.id, nid) for w in wires)
    tracks = defaultdict(list)
    for a, b, wid in fixed:
        if wid in owners:
            tracks[owners[wid]].append((a, b, wid))

    def on_wires(p):
        return {wid for a, b, wid in fixed if on_segment(*p, *a, *b)}

    def scope(did, pin, wid):
        return (boundary is None or wid not in boundary
                or before.wire_island[wid] == before.pin_island[f"{did}:{pin}"])

    def peers(did, pin, nid):
        island = before.pin_island[f"{did}:{pin}"]
        for od, op in map(_pin, nets[nid].pins):
            if (od != did and (len(nets[nid].pins) <= 4 or devices[od].type not in PASSIVES)
                    and (roles[nid] not in RAIL_ROLES or _rail_pin(devices[od], op, roles[nid]))
                    and (boundary is None or od in movable or before.pin_island[f"{od}:{op}"] == island)):
                yield od, op

    def targets(did, pin, nid, p, pin_points):
        if did in passive:
            for od, op in peers(did, pin, nid):
                q = pins[od][op]
                if 0 < _length(p, q) <= MAX_LINK and not on_wires(q):
                    yield q, dirs[od][op], False, devices[od].type in ("PMOS", "NMOS") and op == "G"
        for a, b, wid in tracks[nid]:
            if not scope(did, pin, wid) or did not in passive and wid not in boundary:
                continue
            axis = 0 if a[1] == b[1] else 1
            lo, hi = sorted((a[axis], b[axis]))
            if a[1-axis] != b[1-axis] or hi-lo < 20 or abs(p[1-axis]-a[1-axis]) > MAX_LINK:
                continue
            for along in sorted({min(hi-10, max(lo+10, p[axis]+d)) for d in (0, -20, 20)}):
                q = (along, a[1]) if axis == 0 else (a[0], along)
                if point_key(*q) in pin_points or point_key(*q) in ends or on_wires(q) != {wid}:
                    continue
                sign = 1 if p[1-axis] >= q[1-axis] else -1
                yield q, (0, sign) if axis == 0 else (sign, 0), True, False

    def paths(did, pin, nid, p, direction, pin_points, obstacles):
        if on_wires(p):
            return
        dx, dy = direction
        s = p[0]+10*dx, p[1]+10*dy
        gate_pin = devices[did].type in ("PMOS", "NMOS") and pin == "G"
        for q, (ex, ey), tap, gate in targets(did, pin, nid, p, pin_points):
            direct = _length(p, q)
            if not 0 < direct <= MAX_LINK:
                continue
            t = q[0]+10*ex, q[1]+10*ey
            avoid = (pin_points | ends) - {point_key(*p), point_key(*q)}
            for raw in _elbows(p, s, t, q):
                path = simplify_points(raw)
                if tap and ((path[-2][0]-q[0])*ex + (path[-2][1]-q[1])*ey <= 0):
                    continue
                cost = _local_path(path, direct, obstacles, fixed, avoid, gate or gate_pin)
                if cost is not None:
                    hits = _crossings(path, fixed) - ({point_key(*q)} if tap else set())
                    if len(hits) <= 2:
                        yield cost + 40*len(hits), path, tap

    def add(nid, key, path, tap=False):
        wid = _id("wire", "passive", *key)
        out.wires.append(Wire(id=wid, points=path))
        segments = _segments(path, wid)
        fixed.extend(segments)
        ends.update((point_key(*path[0]), point_key(*path[-1])))
        if not tap:
            tracks[nid].extend(segments)

    def refresh(dev):
        did = dev.id
        pins[did], dirs[did] = dev.pin_positions(), dev.pin_directions()
        obs[did] = keepout_rect(dev)
        boxes[did] = placement_rect(dev)

    def pin_points_except(ids=()):
        return {point_key(*p) for did, points in pins.items() if did not in ids for p in points.values()}

    def clear(path, allowed, keepouts, points):
        return (path_clear(path, keepouts, 4, fixed) and not (_crossings(path, fixed) - allowed)
                and not any(on_segment(*p, *a, *b) for a, b in pairwise(path) for p in points))

    def output_trunk(net):
        # Try a single exterior rail for a row of ballast/load branches.
        refs = sorted(map(_pin, net.pins))
        ids = {d for d, _ in refs}
        if len(refs) != len(ids) or not 3 <= len(ids) <= 8 or not ids.issubset(reposition):
            return set()
        other_boxes = [r for d, r in boxes.items() if d not in ids] + _wire_bounds(out.wires + out.bundles)
        other_pins = pin_points_except(ids)
        keepouts = [(r, d) for d, r in obs.items() if d not in ids]
        branches = []
        for did, pin in refs:
            mate = "2" if pin == "1" else "1"
            nid = before.pin_net[f"{did}:{mate}"]
            if nid in frozen or roles[nid] in LABEL_ROLES or nid == net.id:
                return set()
            x = devices[did].layout.x
            taps = [((a[0]+b[0])/2, a[1]) for a, b, wid in tracks[nid]
                    if a[1] == b[1] and abs(a[0]-b[0]) >= 20 and scope(did, mate, wid)]
            taps = [q for q in taps if abs(q[0]-x) <= MAX_LINK and point_key(*q) not in other_pins | ends
                    and len(on_wires(q)) == 1]
            if not taps:
                return set()
            branches.append((devices[did], pin, nid, taps))
        for sign in (-1, 1):
            taps = [min(qs, key=lambda q: (abs(q[0]-d.layout.x), -sign*q[1], q)) for d, _, _, qs in branches]
            xs = [q[0] for q in taps]
            if max(xs)-min(xs) > 7*400 or max(q[1] for q in taps)-min(q[1] for q in taps) > 160:
                continue
            edge = (min if sign < 0 else max)(q[1] for q in taps)
            for offset in (80, 110, 140):
                y = edge + sign*offset
                rail_y = y + sign*50
                rail = [[min(xs), rail_y], [max(xs), rail_y]]
                row, row_boxes = [], []
                if not clear(rail, set(), keepouts, other_pins | ends):
                    continue
                for (dev, pin, nid, _), (x, qy) in zip(branches, taps):
                    trial = dev.model_copy(update={"layout": dev.layout.model_copy(update={
                        "x": x, "y": y, "rot": 0 if (pin == "1") == (sign < 0) else 180, "mirror": False})})
                    box = placement_rect(trial)
                    at = trial.pin_positions()
                    link, leaf = [at["2" if pin == "1" else "1"], (x, qy)], [at[pin], (x, rail_y)]
                    if (any(rect_overlap(box, r) for r in (*other_boxes, *row_boxes))
                            or not clear(link, {point_key(x, qy)}, keepouts, other_pins | ends)
                            or not clear(leaf, set(), keepouts, other_pins | ends)):
                        break
                    row.append((dev, trial.layout, pin, nid, link, leaf))
                    row_boxes.append(box)
                if len(row) != len(branches):
                    continue
                add(net.id, ("trunk", tuple(refs)), rail)
                for dev, layout, pin, nid, link, leaf in row:
                    dev.layout = layout
                    refresh(dev)
                    add(nid, ("branch", dev.id, pin), link, tap=True)
                    add(net.id, ("leaf", dev.id, pin), leaf, tap=True)
                return ids
        return set()

    def fit_both(dev):
        did = dev.id
        pair = [before.pin_net[f"{did}:{p}"] for p in "12"]
        if pair[0] == pair[1] or any(n in frozen or roles[n] in LABEL_ROLES - RAIL_ROLES for n in pair):
            return
        existing = pins[did]
        if any(on_wires(p) for p in existing.values()):
            return
        other_pins = pin_points_except({did})
        keepouts = [(r, d) for d, r in obs.items() if d != did]

        def choices(trial):
            at, direction = trial.pin_positions(), trial.pin_directions()
            avoid = other_pins | {point_key(*p) for p in at.values()}
            scene = [*keepouts, (keepout_rect(trial), did)]
            return [sorted(paths(did, pin, nid, at[pin], direction[pin], avoid, scene))[:3]
                    for pin, nid in zip("12", pair)]

        def joined(a, b):
            return (path_clear(a[1], [], 4, _segments(b[1], ""))
                    and not _crossings(a[1], _segments(b[1], "")))

        def best_pair(trial):
            a, b = choices(trial)
            return min(((i[0]+j[0], i, j) for i in a for j in b if joined(i, j)), default=None)

        def commit(layout, pair_of_routes):
            dev.layout = layout
            refresh(dev)
            for nid, pin, (_, path, tap) in zip(pair, "12", pair_of_routes[1:]):
                add(nid, (did, pin), path, tap)

        if good := best_pair(dev):
            commit(dev.layout, good)
            return
        seeds = []
        for pin, nid in zip("12", pair):
            points = {pins[d][p] for d, p in peers(did, pin, nid)}
            points.update(((a[0]+b[0])/2, (a[1]+b[1])/2) for a, b, wid in tracks[nid] if scope(did, pin, wid))
            seeds.append(sorted(points))
        if not all(seeds):
            return
        nearest = sorted((_length(a, b), a, b) for a in seeds[0] for b in seeds[1] if _length(a, b) <= 2*MAX_LINK+60)[:6]
        slots = set()
        for _, a, b in nearest:
            for t in (.25, .5, .75):
                x, y = (round((p+(q-p)*t)/10)*10 for p, q in zip(a, b))
                slots.update((x+dx, y+dy) for dx, dy in ((0, 0), (-50, 0), (50, 0), (0, -50), (0, 50)))
        other_boxes = [r for d, r in boxes.items() if d != did] + _wire_bounds(out.wires + out.bundles)
        best = None
        for x, y in sorted(slots):
            for rot in (0, 90, 180, 270):
                layout = dev.layout.model_copy(update={"x": x, "y": y, "rot": rot, "mirror": False})
                trial = dev.model_copy(update={"layout": layout})
                box = placement_rect(trial)
                if any(rect_overlap(box, r) for r in other_boxes):
                    continue
                at = trial.pin_positions()
                if any(min(_length(at[p], q) for q in ns) > MAX_LINK+20 for p, ns in zip("12", seeds)):
                    continue
                if (fit := best_pair(trial)) and (best is None or fit[0] < best[1][0]):
                    best = layout, fit
        if best:
            commit(*best)

    trunks = set()
    for net in sorted(before.nets, key=lambda n: n.spice_name.casefold()):
        if net.id not in frozen and roles[net.id] == "output" and all(p.device_id not in trunks for p in net.pins):
            trunks.update(output_trunk(net))
    for did in sorted(set(reposition) - trunks):
        fit_both(devices[did])

    pin_points = pin_points_except()
    keepouts = [(r, d) for d, r in obs.items()]
    for net in sorted(before.nets, key=lambda n: n.spice_name.casefold()):
        if net.id in frozen or roles[net.id] in ("clock", "control", "bus"):
            continue
        for did, pin in map(_pin, net.pins):
            if did not in passive and (not boundary or did not in movable):
                continue
            choice = min(paths(did, pin, net.id, pins[did][pin], dirs[did][pin], pin_points, keepouts), default=None)
            if choice:
                _, path, tap = choice
                add(net.id, (did, pin), path, tap)


def _supply_routes(out, trunks):
    if not trunks:
        return
    obs = obstacles(out)
    blocked = {point_key(*p) for d in out.devices for p in d.pin_positions().values()}
    blocked.update(point_key(*lb.resolved_xy(out)) for lb in out.labels if not lb.anchor_device_id)
    lines = out.wires + out.bundles
    fixed = [s for w in lines for s in _segments(w.points, w.id)]
    blocked.update(point_key(*w.points[i]) for w in lines for i in (0, -1))

    def clear(w, allowed):
        a, b = w.points
        return (path_clear(w.points, obs, 4, fixed) and not (_crossings(w.points, fixed) - allowed)
                and not any(on_segment(*p, *a, *b) for p in blocked - allowed))

    # Signal and passive routes are already in place. Take the whole rail or leave net labels.
    for trunk, drops in trunks:
        if clear(trunk, set()) and all(clear(w, {point_key(*w.points[0])}) for w in drops):
            out.wires.extend((trunk, *drops))
            for w in (trunk, *drops):
                fixed.extend(_segments(w.points, w.id))
                blocked.update(point_key(*w.points[i]) for i in (0, -1))


def _routes(out, pairs, frozen):
    pins = {d.id: d.pin_positions() for d in out.devices}
    directions = {d.id: d.pin_directions() for d in out.devices if pins[d.id]}
    mos = {d.id for d in out.devices if d.type in ("PMOS", "NMOS")}
    pin_points = {point_key(*p) for ps in pins.values() for p in ps.values()}
    old_index = SegmentIndex(out.wires)
    fixed_ends = {point_key(*w.points[i]) for w in out.wires for i in (0, -1)}
    fixed = [s for line in (*out.wires, *out.bundles) for s in _segments(line.points, line.id)]
    obs = obstacles(out)
    candidates = []
    for nid, a, b, _ in pairs:
        if nid in frozen:
            continue
        p, q = pins[a[0]][a[1]], pins[b[0]][b[1]]
        direct = _length(p, q)
        if direct == 0 or direct > MAX_LINK:
            continue
        dx, dy = directions[a[0]].get(a[1], (0., 0.))
        ex, ey = directions[b[0]].get(b[1], (0., 0.))
        s, t = (p[0]+dx*10, p[1]+dy*10), (q[0]+ex*10, q[1]+ey*10)
        paths = _elbows(p, s, t, q)
        choices = []
        gate = any(did in mos and pin == "G" for did, pin in (a, b))
        if any(on_segment(*r, *seg) for r in (p, q) for _, seg in old_index.at(*r)):
            continue
        for raw in (*paths, None):
            if raw is None:
                if choices:
                    break
                via = route_segment(s, t, obs, clearance=4, wire_obs=fixed)
                if not via:
                    break
                raw = [p, *via, q]
            path = simplify_points(raw)
            avoid = (pin_points - {point_key(*p), point_key(*q)}) | fixed_ends
            cost = _local_path(path, direct, obs, fixed, avoid, gate)
            if cost is None:
                continue
            if gate and len(_crossings(path, fixed)) >= 3:
                continue
            if path not in [c[1] for c in choices]:
                choices.append((cost, path))
        candidates.extend((price, nid, a, b, path) for price, path in choices)
    candidates.sort()
    return [candidates[i][1:] for i in _choose_routes(candidates)]


def _bridge_routes(out, before, movable, frozen, *, local=False, protected=(), rounds=5):
    """Join distinct, nearby physical islands; each new bridge can be tapped next round."""
    devices = {d.id: d for d in out.devices}
    nets = [n for n in before.nets if n.id not in frozen and 2 <= len(n.pins) <= 6
            and not n.is_ground and signal_role(n.name) not in LABEL_ROLES
            and not any(devices[p.device_id].type == "BLOCK" and signal_role(p.pin) in LABEL_ROLES for p in n.pins)]
    if not nets:
        return
    pins = {d.id: d.pin_positions() for d in out.devices}
    dirs = {d.id: d.pin_directions() for d in out.devices}
    points = {point_key(*p) for ps in pins.values() for p in ps.values()}
    free_labels = {point_key(lb.x, lb.y) for lb in out.labels if not lb.anchor_device_id}
    groups = {did: g.id for g in out.layout_groups for did in g.device_ids}
    used_ids = {w.id for w in out.wires}
    obs = obstacles(out)

    for _ in range(rounds):
        physical = build_view(out.model_copy(update={"labels": []}))
        by_pin, by_wire = island_members(physical)
        lines = [*out.wires, *out.bundles]
        fixed = [s for w in lines for s in _segments(w.points, w.id)]
        vertices = {point_key(*p) for w in lines for p in w.points}
        index = SegmentIndex(lines)
        blocked = points | free_labels | vertices
        exterior = {physical.wire_island[w] for w in protected}

        def contacts(p):
            return [wid for wid, seg in index.at(*p) if on_segment(*p, *seg)]

        def best_bridge(net):
            islands = sorted({physical.pin_island[f"{p.device_id}:{p.pin}"] for p in net.pins})
            if len(islands) < 2:
                return None
            ends, tracks, members = {}, {}, {}
            for island in islands:
                refs = [_pin(p) for p in by_pin[island]]
                ids = {did for did, _ in refs}
                if (local and (not ids <= movable or island in exterior)
                        or any(before.pin_net[f"{did}:{pin}"] != net.id for did, pin in refs)):
                    continue
                members[island] = ids
                ends[island] = [(pins[d][p], dirs[d][p]) for d, p in refs if not contacts(pins[d][p])]
                tracks[island] = []
                for w in by_wire[island]:
                    for a, b in pairwise(w.points):
                        axis = int(a[0] == b[0])
                        lo, hi = sorted((a[axis], b[axis]))
                        if a[1-axis] == b[1-axis] and hi-lo >= 20:
                            tracks[island].append((axis, a[1-axis], lo+10, hi-10, w.id))

            best = None

            def offer(raw, p, q, limit=MAX_LINK):
                nonlocal best
                direct = _length(p, q)
                if not 0 < direct <= limit or best and direct > best[0]:
                    return
                path = simplify_points(raw)
                allowed = {point_key(*p), point_key(*q)}
                cost = _local_path(path, direct, obs, fixed, blocked - allowed, True, limit)
                if cost is not None and (best is None or (cost, path) < best) and not (_crossings(path, fixed) - allowed):
                    best = cost, path

            def from_pin(p, v, q, e):
                s, t = (p[0]+10*v[0], p[1]+10*v[1]), (q[0]+10*e[0], q[1]+10*e[1])
                # Same-facing pins in adjacent columns can share one exterior U track.
                if v == e and (q[0]-p[0])*v[0] + (q[1]-p[1])*v[1] == 0:
                    offer([p, s, t, q], p, q, 340)
                    return
                if _length(p, q) > MAX_LINK:
                    return
                for raw in _elbows(p, s, t, q):
                    path = simplify_points(raw)
                    if len(path) >= 2 and all((b[0]-a[0])*dx + (b[1]-a[1])*dy > 0 for a, b, (dx, dy) in
                                              ((p, path[1], v), (q, path[-2], e))):
                        offer(path, p, q)

            def tap(track, along):
                axis, c, _, _, wid = track
                p = (c, along) if axis else (along, c)
                return p if p not in blocked and contacts(p) == [wid] else None

            for a, b in combinations(members, 2):
                ids = members[a] | members[b]
                if ids.isdisjoint(movable) or len(ids) == 1 or len({groups.get(d, d) for d in ids}) == 1:
                    continue
                for p, v in ends[a]:
                    for q, e in ends[b]:
                        from_pin(p, v, q, e)
                for i, j in ((a, b), (b, a)):
                    for p, v in ends[i]:
                        for tr in tracks[j]:
                            axis, c, lo, hi, _ = tr
                            if abs(p[1-axis]-c) > MAX_LINK:
                                continue
                            sign = 1 if p[1-axis] >= c else -1
                            for along in {min(hi, max(lo, p[axis]+d)) for d in (0, -20, 20)}:
                                if q := tap(tr, along):
                                    from_pin(p, v, q, (sign, 0) if axis else (0, sign))
                for first in tracks[a]:
                    for second in tracks[b]:
                        if first[0] != second[0] or not 0 < abs(first[1]-second[1]) <= MAX_LINK:
                            continue
                        lo, hi = max(first[2], second[2]), min(first[3], second[3])
                        if lo <= hi:
                            for along in (min(hi, max(lo, 10*round((lo+hi)/20))), lo, hi):
                                p, q = tap(first, along), tap(second, along)
                                if p and q:
                                    offer([p, q], p, q)
            return best

        proposed = []
        for n in nets:
            if best := best_bridge(n):
                cost, path = best
                proposed.append((cost, n.spice_name, path))
        added = []
        for _, name, path in sorted(proposed):
            if (not path_clear(path, [], 4, added) or _crossings(path, added) or any(
                    on_segment(*p, *a, *b) for a, b in pairwise(path) for c, d, _ in added for p in (c, d))
                    or any(on_segment(*p, *c, *d) for p in (path[0], path[-1]) for c, d, _ in added)):
                continue
            wid = _id("wire", "island-bridge", name, path)
            while wid in used_ids:
                wid = _id("wire", wid, "bridge")
            used_ids.add(wid)
            out.wires.append(Wire(id=wid, points=path))
            added.extend(_segments(path, wid))
        if not added:
            break


def _choose_routes(candidates):
    """Maximize direct links, then minimize total length/bends among the candidates."""
    count = len(candidates)
    blocked = [1 << i for i in range(count)]
    segments = [_segments(path, nid) for _, nid, _, _, path in candidates]
    rects = [(min(p[0] for p in path) - 6, min(p[1] for p in path) - 6,
              max(p[0] for p in path) + 6, max(p[1] for p in path) + 6)
             for _, _, _, _, path in candidates]
    for i, (_, _, _, _, p) in enumerate(candidates):
        for j in range(i):
            if not rect_overlap(rects[i], rects[j]):
                continue
            # Choose a label instead of introducing a new crossing or shared run.
            conflict = not path_clear(p, [], 4, segments[j]) or any(
                min(a[0], b[0]) <= max(c[0], d[0]) and min(c[0], d[0]) <= max(a[0], b[0])
                and min(a[1], b[1]) <= max(c[1], d[1]) and min(c[1], d[1]) <= max(a[1], b[1])
                for a, b, _ in segments[i] for c, d, _ in segments[j])
            if conflict:
                blocked[i] |= 1 << j
                blocked[j] |= 1 << i

    def indices(mask):
        while mask:
            bit = mask & -mask
            yield bit.bit_length() - 1
            mask ^= bit

    @lru_cache(None)
    def exact(mask):
        if not mask:
            return 0, 0, ()
        i = max(indices(mask), key=lambda j: (blocked[j] & mask).bit_count())
        n, cost, order = exact(mask & ~blocked[i])
        return min((n-1, cost+candidates[i][0], (i, *order)), exact(mask & ~(1 << i)))

    def greedy(order, component):
        result = []
        for i in order:
            if component & (1 << i):
                result.append(i)
                component &= ~blocked[i]
        return -len(result), sum(candidates[i][0] for i in result), result

    remaining = (1 << count) - 1
    while remaining:
        first = remaining & -remaining
        component, frontier = 0, first
        while frontier:
            component |= frontier
            neighbors = 0
            for i in indices(frontier):
                neighbors |= blocked[i]
            frontier = neighbors & ~component
        remaining &= ~component
        if component.bit_count() <= 18:
            yield from exact(component)[2]
            exact.cache_clear()
        else:
            order = list(indices(component))
            degree = sorted(order, key=lambda i: ((blocked[i] & component).bit_count(), candidates[i][0]))
            yield from min(greedy(o, component) for o in (order, order[::-1], degree))[2]


def _local_artwork(out, before, movable, fixed_wires):
    """Keep exterior wire islands and prune only the moving side of a mixed island."""
    pins, islands = island_members(before)
    free_labels = defaultdict(list)
    for lb in out.labels:
        if not lb.anchor_device_id and lb.id in before.label_island:
            free_labels[before.label_island[lb.id]].append(lb)
    wires = {w.id: w for w in out.wires}
    for island, members in islands.items():
        active = {point_key(p.x, p.y) for p in pins[island] if p.device_id in movable}
        outside = {point_key(p.x, p.y) for p in pins[island] if p.device_id not in movable}
        if not active:
            fixed_wires.update(w.id for w in members)
        elif outside:
            labels = [lb for lb in free_labels[island] if point_key(lb.x, lb.y) not in active]
            mixed = out.model_copy(update={"wires": [wires[w.id] for w in members], "labels": labels})
            # A branch ending at a local trunk's tee still belongs outside the selection.
            protected = fixed_wires | {w.id for w in members if all(point_key(*w.points[i]) not in active
                                                                    for i in (0, -1))}
            _prune_tails(mixed, outside, protected)
            fixed_wires.update(w.id for w in mixed.wires)


def _apply_net_labels(doc, before, frozen, fixed_wires, stable, local):
    remember_node_names(doc, before)
    geometry = build_view(doc)
    labels = {lb.id: lb for lb in doc.labels}
    pins = {d.id: d.pin_positions() for d in doc.devices}
    wires = {w.id: w for w in doc.wires}
    boundary = defaultdict(list)
    if local:
        old_ends = {(d.wire_id, d.point) for d in before.diagnostics if d.code == "wire_dangling_end"}
        for d in geometry.diagnostics:
            if d.code == "wire_dangling_end" and d.wire_id in fixed_wires and (d.wire_id, d.point) not in old_ends:
                boundary[d.wire_id].append(d.point)

    def pin_island(did, pin):
        return geometry.pin_island[f"{did}:{pin}"]

    for net in before.nets:
        if net.id in frozen:
            continue
        islands = {geometry.wire_island[wid]: (None, wid) for wid in net.wire_ids if wid in fixed_wires}
        for ref in net.pins:
            island = pin_island(*_pin(ref))
            if islands.get(island, (None,))[0] is None:
                islands[island] = (ref, None)
        covered = set()
        for lid in net.label_ids:
            lb = labels[lid]
            did, pin = lb.anchor_device_id, lb.anchor_pin
            if pin in pins.get(did, {}) and f"{did}:{pin}" in geometry.pin_island:
                if did not in stable:
                    lb.x, lb.y = pins[did][pin]
                covered.add(pin_island(did, pin))
            elif geometry.label_island.get(lid) in islands:
                covered.add(geometry.label_island[lid])
            else:
                ref = min(net.pins, key=lambda r: (
                    before.pin_island[":".join(_pin(r))] != before.label_island.get(lid),
                    _length((lb.x, lb.y), (r.x, r.y))))
                lb.anchor_device_id, lb.anchor_pin = did, pin = _pin(ref)
                lb.x, lb.y = pins[did][pin]
                covered.add(pin_island(did, pin))
        text = labels[net.label_ids[0]].text if net.label_ids else net.name
        # If a simple boundary route wasn't possible, explicitly terminate the old tee with its net name.
        for wid in net.wire_ids:
            for x, y in boundary.get(wid, ()):
                doc.labels.append(Label(id=_id("lbl", wid, x, y, text), text=text, x=x, y=y))
                covered.add(geometry.wire_island[wid])
        if len(islands) <= 1:
            continue
        for island, (ref, wid) in islands.items():
            if island in covered:
                continue
            if ref:
                did, pin = _pin(ref)
                x, y = pins[did][pin]
                doc.labels.append(Label(id=_id("lbl", did, pin, text), text=text, x=x, y=y,
                                        anchor_device_id=did, anchor_pin=pin))
            else:
                x, y = wires[wid].points[0]
                doc.labels.append(Label(id=_id("lbl", wid, text), text=text, x=x, y=y))


def plan_arrangement(doc, before=None, *, registry=None, device_ids=None, layout_hint=None):
    before = before or build_view(doc)
    if any(d.code in {"net_label_conflict", "conflicting_labels", "spice_node_conflict", "node_name_collision"}
           for d in before.diagnostics):
        raise ValueError("有网络命名冲突。请先在检查器中确认冲突网名，再重排。")
    out = doc.model_copy(deep=True)
    devs = {d.id: d for d in out.devices}
    local = device_ids is not None
    selected = set(device_ids) if local else devs.keys()
    if local and (not selected or selected - devs.keys()):
        raise ValueError("请选择要重排的有效器件")
    labels = {label.id: label for label in out.labels}
    wires = {wire.id: wire for wire in out.wires}
    taps = [d for d in out.devices if d.type == "BUSTAP"]
    tap_ids = {d.id for d in taps}
    tap_names = {name for d in taps for name in d.bundle_members}
    tap_points = {point_key(*xy) for d in taps for xy in d.pin_positions().values()}
    frozen = {n.id for n in before.nets if not n.pins or n.name in tap_names
              or any(p.device_id in tap_ids for p in n.pins)
              or any(wires[w].open_ends or any(point_key(*wires[w].points[i]) in tap_points for i in (0, -1))
                     for w in n.wire_ids)}
    fixed_wires = {w for n in before.nets if n.id in frozen for w in n.wire_ids}
    fixed_devs = {p.device_id for n in before.nets if n.id in frozen for p in n.pins}
    fixed_devs.update(devs.keys() - selected)
    fixed_devs.update(d.id for d in out.devices if d.type == "BUSTAP" or (d.locked and not doc.raw_spice))
    bundle_points = {point_key(*b.points[i]) for b in out.bundles for i in (0, -1)}
    fixed_devs.update(d.id for d in out.devices if any(point_key(*p) in bundle_points for p in d.pin_positions().values()))
    groups = []
    carried = defaultdict(list)
    for wid, gid in group_wires(before).items():
        carried[gid].append(wires[wid])
    for group in out.layout_groups:
        if local or not fixed_devs.isdisjoint(group.device_ids):
            fixed_devs.update(group.device_ids)
            fixed_wires.update(w.id for w in carried[group.id])
        else:
            groups.append(group)
    group_members = {did for g in groups for did in g.device_ids}
    artwork = _wire_bounds([wires[wid] for wid in fixed_wires] + out.bundles)
    if not local:
        _space_arrays(out, devs, fixed_devs, artwork)
    fixed_devs.update(did for array in out.arrays for did in array.device_ids if did in devs)
    displaced = _anchor_blocks({did: d for did, d in devs.items() if did not in group_members}, fixed_devs, artwork)
    stable = {d.id for d in doc.devices if d.id in fixed_devs and d.layout == devs[d.id].layout}
    if len(stable) == len(devs):
        return before
    frozen.update(n.id for n in before.nets if all(p.device_id in stable for p in n.pins))
    fixed_wires.update(w for n in before.nets if n.id in frozen for w in n.wire_ids)
    if local:
        _local_artwork(out, before, devs.keys() - stable, fixed_wires)
    out.wires = [w for w in out.wires if w.id in fixed_wires]
    artwork = _wire_bounds(out.wires + out.bundles)
    blocks = artwork + [placement_rect(devs[did]) for did in fixed_devs]
    _separate_blocks(displaced, blocks)
    fixed_devs.update(d.id for d in displaced)
    movable = devs.keys() - fixed_devs - group_members
    cells, rows, supply_trunks = place_cmos(out, before, movable, blocks, LABEL_ROLES, registry)
    reposition = {did for did in movable if devs[did].type in PASSIVES}
    fixed_devs.update(cells)
    layered, layered_boxes = place_layered_mos(out, before, devs.keys() - fixed_devs - group_members,
                                               blocks + rows, LABEL_ROLES, layout_hint=layout_hint)
    fixed_devs.update(layered)
    rows = rows + layered_boxes
    fixed_devs.update(_place_passives(before, devs, devs.keys() - fixed_devs - group_members,
                                     artwork + _wire_bounds(out.wires) + [placement_rect(devs[d]) for d in fixed_devs]))

    pairs = list(_pairs(before, devs))
    inputs = {p.device_id for n in before.nets if signal_role(n.name) == "input"
              for p in n.pins if devs[p.device_id].type == "V" or signal_role(p.pin) == "input"}
    _place(out, devs.keys() - fixed_devs, pairs, artwork + rows, inputs, groups, carried)

    motions = {}
    for group in groups:
        did = group.device_ids[0]
        old, new = doc.device(did).layout, devs[did].layout
        move = RigidMove((old.x, old.y), (new.x-old.x, new.y-old.y), (new.rot-old.rot) % 360)
        for wire in carried[group.id]:
            wire.points = move.path(wire.points)
            motions[wire.id] = move
            fixed_wires.add(wire.id)
            out.wires.append(wire)

    if local:
        movable = devs.keys() - stable
        pairs = [(nid, a, b, w) for nid, a, b, w in pairs if (a[0] in movable and b[0] in movable)
                 or (a[0] in movable or b[0] in movable) and before.pin_island[":".join(a)] == before.pin_island[":".join(b)]]
    else:
        owner = {did: g.id for g in out.layout_groups for did in g.device_ids}
        pairs = [(nid, a, b, w) for nid, a, b, w in pairs if a[0] not in owner or owner[a[0]] != owner.get(b[0])]

    _passive_routes(out, before, movable, frozen, fixed_wires if local else None, reposition)
    for _, a, b, path in _routes(out, pairs, frozen):
        out.wires.append(Wire(id=_id("wire", a, b), points=path))
    _supply_routes(out, supply_trunks)

    # A clipped exterior span can retain the ID of a formerly generated route.
    used = set(fixed_wires)
    for wire in out.wires:
        if wire.id in fixed_wires and wire is wires[wire.id]:
            continue
        original = wire.id
        i = 0
        while wire.id in used:
            wire.id = _id("wire", original, i)
            i += 1
        used.add(wire.id)

    _bridge_routes(out, before, devs.keys() - stable, frozen, local=local, protected=fixed_wires if local else ())

    if not doc.raw_spice:
        if motions:
            index = SegmentIndex(doc.wires)
            for lb in out.labels:
                if not lb.anchor_device_id:
                    for wid, seg in index.at(lb.x, lb.y):
                        if (wid in motions and before.wire_island[wid] == before.label_island.get(lb.id)
                                and on_segment(lb.x, lb.y, *seg)):
                            lb.x, lb.y = motions[wid].point((lb.x, lb.y))
                            break
        _apply_net_labels(out, before, frozen, fixed_wires, stable, local)

    after = build_view(out)
    def key(n):
        return (tuple(sorted(map(_pin, n.pins))), frozenset(lid for lid in n.label_ids if lid in labels),
                frozenset(n.wire_ids) & fixed_wires, n.spice_name)
    nets = {key(n): n for n in after.nets}
    if {key(n) for n in before.nets} != nets.keys() or len(before.nets) != len(after.nets):
        raise ValueError("无法在保留现有网络和 SPICE 节点名的情况下重排；没有写入改动。")

    remap = {n.id: nets[key(n)] for n in before.nets}
    wire_net = {w: n.id for n in before.nets for w in n.wire_ids}
    for probe in out.probes:
        t = probe.target
        wid = t.get("wire_id")
        net = remap.get(t.get("net_id") or wire_net.get(wid))
        if net and "net_id" in t:
            t["net_id"] = net.id
        if wid in motions and "x" in t and "y" in t:
            t["x"], t["y"] = motions[wid].point((t["x"], t["y"]))
        elif wid and net and net.pins:
            p = t.get("x", 0), t.get("y", 0)
            if wid not in fixed_wires or ("x" in t and "y" in t and not any(
                    on_segment(*p, *a, *b) for a, b in pairwise(wires[wid].points))):
                t.pop("wire_id", None)
                ref = min(net.pins, key=lambda r: _length((r.x, r.y), p))
                t.update(device_id=ref.device_id, pin=ref.pin, x=ref.x, y=ref.y)
        elif (did := t.get("device_id")) in devs and did not in stable and t.get("pin") in devs[did].pin_positions():
            t["x"], t["y"] = devs[did].pin_positions()[t["pin"]]
    return after
