"""Plan an editor move from one immutable circuit snapshot, including its wire contacts."""
from __future__ import annotations

from collections import defaultdict
from itertools import pairwise
from math import dist
from uuid import NAMESPACE_URL, uuid5

from .connectivity import SegmentIndex, build_view, on_segment, point_key
from .editor_layout import RigidMove, group_wires, remember_node_names
from .keepout import (DEVICE_GAP, obstacles, path_clear, placement_rect,
                      rect_overlap, route_segment, simplify_points)
from .model import CircuitDoc, CircuitView, Wire
from .wire_cleanup import trim_overlaps

GRID = 10.0
Point = tuple[float, float]
ZERO = (0.0, 0.0)
NEARBY = sorted(((x, y) for x in range(-3, 4) for y in range(-3, 4)
                 if 0 < x*x + y*y <= 9), key=lambda p: (p[0]*p[0] + p[1]*p[1], p))


class MoveBlocked(ValueError):
    pass


def snap(n: float) -> float:
    return round(float(n) / GRID) * GRID


def _plus(p, delta) -> Point:
    return (p[0] + delta[0], p[1] + delta[1])


def _delta(a, b) -> Point:
    return (b[0] - a[0], b[1] - a[1])


def _partition(view, original_wires):
    # Net IDs and auto-generated names can change with union order or sheet position.
    groups = set()
    for net in view.nets:
        members = {('pin', p.device_id, p.pin) for p in net.pins}
        members.update(('wire', w) for w in net.wire_ids if w in original_wires)
        members.update(('label', l) for l in net.label_ids)
        if net.is_ground:
            members.add(('ground',))
        groups.add(frozenset(members))
    return groups


def _project(point, points):
    def closest(a, b):
        dx, dy = _delta(a, b)
        length = dx * dx + dy * dy
        t = max(0., min(1., ((point[0]-a[0])*dx + (point[1]-a[1])*dy) / length)) if length else 0.
        return a[0] + t * dx, a[1] + t * dy
    return min((closest(a, b) for a, b in pairwise(points)), key=lambda q: dist(q, point))


def _route(start, bends, end, obs, wire_obs, *, shorten=False):
    """A route may be simplified between contacts, never across a tee."""
    path = [list(start)]
    for target in [*bends, end]:
        x, y = path[-1]
        tx, ty = target
        if x != tx and y != ty:
            elbows = [[tx, y], [x, ty]]
            elbow = next((q for q in elbows if path_clear([path[-1], q, target], obs, 4, wire_obs)), elbows[0])
            path.append(elbow)
        path.append(list(target))
    path = simplify_points(path)
    if shorten:
        length = sum(dist(a, b) for a, b in pairwise(path))
        for elbow in ([end[0], start[1]], [start[0], end[1]]):
            direct = simplify_points([list(start), elbow, list(end)])
            cost = sum(dist(a, b) for a, b in pairwise(direct)), len(direct)
            if len(direct) >= 2 and cost < (length, len(path)) and path_clear(direct, obs, 4, wire_obs):
                return direct
    if path_clear(path, obs, 4, wire_obs):
        return path
    routed = route_segment(start, end, obs, clearance=4, wire_obs=wire_obs)
    if routed and path_clear(routed, obs, 4, wire_obs):
        return routed
    raise MoveBlocked("导线绕不开当前位置的器件或导线，请换一个网格位置")


class MoveScene:
    """The press-time geometry. Preview and commit both solve against this snapshot."""

    def __init__(self, doc: CircuitDoc, view: CircuitView | None = None):
        self.doc = doc
        self.view = view or build_view(doc)
        self.wires = {w.id: w for w in doc.wires}
        self.index = SegmentIndex(doc.wires)
        self.partition = _partition(self.view, self.wires)
        self.net_of = {wid: n.id for n in self.view.nets for wid in n.wire_ids}
        self.group_wires = group_wires(self.view)
        self.pins = {d.id: d.pin_positions() for d in doc.devices}
        self.pin_keys = {point_key(*p) for pins in self.pins.values() for p in pins.values()}
        self.contacts = defaultdict(set)
        self.ends = defaultdict(set)
        for w in doc.wires:
            for end in (w.points[0], w.points[-1]):
                p = point_key(*end)
                self.ends[p].add(w.id)
                for wid, seg in self.index.at(*p):
                    if wid != w.id and on_segment(*p, *seg):
                        self.contacts[wid, seg].add(p)

    def plan(self, op: dict) -> CircuitView:
        try:
            return self._plan(op, shorten=True)
        except MoveBlocked:
            if op.get("assist") and op["op"] == "move_selection":
                for x, y in NEARBY:
                    dx, dy = snap(op.get("dx", 0)) + x*GRID, snap(op.get("dy", 0)) + y*GRID
                    if (dx, dy) == ZERO:
                        continue
                    try:
                        return self._plan({**op, "dx": dx, "dy": dy}, shorten=True)
                    except MoveBlocked:
                        continue
            raise

    def _plan(self, op: dict, *, shorten: bool) -> CircuitView:
        if self.doc.raw_spice:
            raise ValueError("原始 SPICE 工程已锁定")
        single = op['op'] == 'move_device'
        delta = (snap(op.get('dx', 0)), snap(op.get('dy', 0)))
        ids = {op['device_id']} if single else set(op.get('device_ids', []))
        selected = set(op.get('wire_ids', []))
        bundles = set(op.get('bundle_ids', []))
        labels = set(op.get('label_ids', []))
        out = self.doc.model_copy(deep=True)
        if (ids - self.pins.keys() or selected - self.wires.keys() or
                bundles - {b.id for b in out.bundles} or labels - {l.id for l in out.labels}):
            raise ValueError("移动对象不存在，请重新选择")
        rotate = int(op.get('rotate', 0)) % 360
        if single:
            picked = out.device(op['device_id']).layout
            rotate = (int(op.get('rot', picked.rot)) - picked.rot) % 360
        if rotate % 90:
            raise ValueError("旋转角必须是 90 的整数倍")
        group_motion, member_motion = {}, {}
        for group in out.layout_groups:
            if ids.isdisjoint(group.device_ids):
                continue
            anchor = out.device(group.device_ids[0]).layout
            pivot = anchor.x, anchor.y
            shift = delta
            if single:
                if bool(op.get('mirror', picked.mirror)) != picked.mirror:
                    raise ValueError("请先解除相对布局锁定，再单独镜像")
                pos = RigidMove(pivot, rot=rotate).point((picked.x, picked.y))
                shift = tuple(snap(op[a]) - v if a in op else 0. for a, v in zip(('x', 'y'), pos))
            move = RigidMove(pivot, shift, rotate)
            member_motion.update((did, move) for did in group.device_ids)
            if shift != ZERO or rotate:
                group_motion[group.id] = move
            ids.update(group.device_ids)
        rigid = {wid: group_motion[gid] for wid, gid in self.group_wires.items() if gid in group_motion}
        # All layouts reach their final positions before routing any wire.
        destinations = defaultdict(set)
        for d in out.devices:
            old = self.pins[d.id]
            if d.id in ids:
                if d.locked:
                    raise ValueError(f"{d.name} 已锁定")
                lay = d.layout
                if d.id in member_motion:
                    d.layout = member_motion[d.id].layout(lay)
                elif single:
                    for axis in ('x', 'y'):
                        if axis in op:
                            setattr(lay, axis, snap(op[axis]))
                    lay.rot = int(op.get('rot', lay.rot)) % 360
                    lay.mirror = bool(op.get('mirror', lay.mirror))
                else:
                    lay.x, lay.y = _plus((lay.x, lay.y), delta)
                    lay.rot = (lay.rot + rotate) % 360
                new = d.pin_positions()
            else:
                new = old
            for pin, pos in old.items():
                destinations[point_key(*pos)].add(point_key(*new[pin]))
        if not op.get('force'):
            self._check_spacing(out, ids, op)
        # A directly touching pin pair can separate. Leave its junction at the fixed pin
        # and represent the former zero-length connection by an explicit stretch wire.
        targets = {p: p if p in ends else min(ends) for p, ends in destinations.items()}
        for wid, move in rigid.items():
            w = self.wires[wid]
            contacts = {point_key(*w.points[i]) for i in (0, -1)}
            for a, b in pairwise(w.points):
                contacts.update(self.contacts[wid, (*a, *b)])
            for p in contacts:
                q = point_key(*move.point(p))
                destinations[p].add(q)
                targets[p] = q
        shifts = {}
        for w in self.wires.values():
            a, b = point_key(*w.points[0]), point_key(*w.points[-1])
            da, db = _delta(a, targets.get(a, a)), _delta(b, targets.get(b, b))
            shifts[w.id] = ZERO if w.id in rigid else delta if w.id in selected else da if da == db else ZERO
        for (wid, _), contacts in self.contacts.items():
            if shifts[wid] != ZERO:
                for p in contacts:
                    targets.setdefault(p, _plus(p, shifts[wid]))
        for p, wires in self.ends.items():
            for wid in sorted(wires):
                if shifts[wid] != ZERO:
                    # At a stationary host the branch end is pinned at the old T.
                    if not any(host != wid and shifts[host] == ZERO and on_segment(*p, *seg)
                               for host, seg in self.index.at(*p)):
                        targets.setdefault(p, _plus(p, shifts[wid]))
                    else:
                        targets.setdefault(p, p)
                    break
        self._slide_branches(targets, shifts, shorten, rigid)
        obs = obstacles(out)
        entering = [(rect, did) for rect, did in obs if did in ids]
        touched = self._route_wires(out, targets, shifts, obs, entering, shorten, rigid)
        for p, ends in destinations.items():
            for q in sorted(ends - {targets[p]}):
                wid = 'wire_' + uuid5(NAMESPACE_URL, f'pin-contact/{p}/{q}/{targets[p]}').hex
                out.wires.append(Wire(id=wid, points=_route(targets[p], [], q, obs, [])))
        for b in out.bundles:
            shift = delta if b.id in bundles else ZERO
            a, z = point_key(*b.points[0]), point_key(*b.points[-1])
            start, end = targets.get(a, _plus(a, shift)), targets.get(z, _plus(z, shift))
            if shift != ZERO or a != start or z != end or not path_clear(b.points, entering, 0):
                b.points = _route(start, [_plus(p, shift) for p in b.points[1:-1]], end, obs, [])
        if shorten and touched:
            trim_overlaps(out, touched)
        if not op.get('force'):
            self._check_line_clearance(out, entering, op)
        self._place_annotations(out, targets, shifts, labels, delta, rigid)
        if group_motion:
            remember_node_names(out, self.view)
        view = build_view(out)
        if _partition(view, self.wires) != self.partition:
            if shorten:
                return self._plan(op, shorten=False)
            raise MoveBlocked("这个位置会改变网络连接，请换一个网格位置")
        net_for_wire = {w: n.id for n in view.nets for w in n.wire_ids}
        for probe in out.probes:
            wid = probe.target.get('wire_id')
            if wid in net_for_wire:
                probe.target['net_id'] = net_for_wire[wid]
        return view

    def _slide_branches(self, targets, shifts, shorten, rigid):
        # Reuse the same stationary rail rather than dragging a branch to its
        # old tee. The segment leaving the pin chooses the projection axis.
        for w in self.wires.values():
            if w.id in rigid or shifts[w.id] != ZERO or (not shorten and len(w.points) != 2):
                continue
            a, b = point_key(*w.points[0]), point_key(*w.points[-1])
            for pin, stub, joint in ((a, w.points[1], b), (b, w.points[-2], a)):
                moved = targets.get(pin, pin)
                if (pin not in self.pin_keys or moved == pin or joint in targets
                        or (len(w.points) > 2 and len(self.ends[joint]) != 1)):
                    continue
                hosts = [(wid, seg) for wid, seg in self.index.at(*joint)
                         if wid != w.id and wid not in rigid and shifts[wid] == ZERO and on_segment(*joint, *seg)]
                if len(hosts) != 1:
                    continue
                _, (x1, y1, x2, y2) = hosts[0]
                if pin[0] == stub[0] and y1 == y2:
                    dest = moved[0], joint[1]
                elif pin[1] == stub[1] and x1 == x2:
                    dest = joint[0], moved[1]
                else:
                    continue
                if joint in ((x1, y1), (x2, y2)) or on_segment(*dest, x1, y1, x2, y2):
                    targets[joint] = dest

    def _route_wires(self, out, targets, shifts, obs, entering, shorten, rigid):
        changed = []
        fixed_segments = []
        for w in out.wires:
            if w.id in rigid:
                w.points = rigid[w.id].path(w.points)
                if not path_clear(w.points, obs, 0):
                    raise MoveBlocked("布局组的内部走线会压到器件")
                fixed_segments.extend((a, b, w.id) for a, b in pairwise(w.points))
                continue
            shift = shifts[w.id]
            # Split only at electrical contacts. A crossing in the middle of two
            # segments is deliberately absent from this list.
            anchors = []
            for a, b in pairwise(w.points):
                seg = (*a, *b)
                start = point_key(*a)
                anchors.append((start, not anchors or start in self.contacts[w.id, seg]))
                for q in sorted(self.contacts[w.id, seg], key=lambda p: dist(p, a)):
                    if q != start and q != point_key(*b):
                        anchors.append((q, True))
            anchors.append((point_key(*w.points[-1]), True))
            if (shift != ZERO or not path_clear(w.points, entering, 0)
                    or any(contact and targets.get(p, p) != p for p, contact in anchors)):
                changed.append((w, anchors, shift))
            else:
                fixed_segments.extend((a, b, w.id) for a, b in pairwise(w.points))
        for w, anchors, shift in sorted(changed, key=lambda item: item[0].id):
            other = [s for s in fixed_segments if self.net_of.get(s[2]) != self.net_of.get(w.id)]
            path = []
            bends = []
            for p, contact in anchors:
                target = targets.get(p, _plus(p, shift)) if contact else _plus(p, shift)
                if not path:
                    path.append(list(target))
                elif contact:
                    if len(anchors) == 2 and shift != ZERO:
                        # Move the span, not both corners past their fixed pin stubs.
                        a = anchors[0][0]
                        if a[1] == p[1] and shift[1]:
                            bends = [(path[0][0], a[1]+shift[1]), (target[0], p[1]+shift[1])]
                        elif a[0] == p[0] and shift[0]:
                            bends = [(a[0]+shift[0], path[0][1]), (p[0]+shift[0], target[1])]
                    try:
                        span = _route(tuple(path[-1]), bends, target, obs, fixed_segments,
                                      shorten=shorten and shift == ZERO)
                    except MoveBlocked:
                        span = _route(tuple(path[-1]), bends, target, obs, other,
                                      shorten=shorten and shift == ZERO)
                    path.extend(span[1:])
                    bends = []
                else:
                    bends.append(target)
            w.points = simplify_points(path)
            if len(w.points) < 2:
                raise MoveBlocked("移动会将导线压成一个点，请换一个位置")
            fixed_segments.extend((a, b, w.id) for a, b in pairwise(w.points))
        return {w.id for w, _, _ in changed}

    def _place_annotations(self, out, targets, shifts, labels, delta, rigid):
        moved_wires = {w.id: w for w in out.wires if w.id in self.wires and w.points != self.wires[w.id].points}
        for lb in out.labels:
            if lb.anchor_device_id:
                lb.x, lb.y = lb.resolved_xy(out)
                continue
            p = lb.x, lb.y
            desired = _plus(p, delta) if lb.id in labels else targets.get(point_key(*p), p)
            for wid, seg in self.index.at(*p):
                if wid in moved_wires and on_segment(*p, *seg):
                    desired = (rigid[wid].point(p) if wid in rigid else
                               _project(_plus(p, shifts[wid]) if desired == p else desired, moved_wires[wid].points))
                    break
            lb.x, lb.y = desired
        for probe in out.probes:
            t = probe.target
            wid = t.get('wire_id')
            if wid in moved_wires and 'x' in t and 'y' in t:
                p = t['x'], t['y']
                t['x'], t['y'] = (rigid[wid].point(p) if wid in rigid else
                                  _project(_plus(p, shifts[wid]), moved_wires[wid].points))
            elif t.get('device_id') in self.pins and t.get('pin') in self.pins[t['device_id']]:
                t['x'], t['y'] = out.device(t['device_id']).pin_positions()[t['pin']]

    def _check_spacing(self, out, ids, op):
        moving = [d for d in out.devices if d.id in ids]
        fixed = [(d, placement_rect(d)) for d in out.devices if d.id not in ids and d.id not in op.get('ignore_devices', ())]
        for d in moving:
            placement = placement_rect(d)
            for other, rect in fixed:
                if rect_overlap(placement, rect):
                    def area(box):
                        return max(0, min(box[2], rect[2])-max(box[0], rect[0])) * max(0, min(box[3], rect[3])-max(box[1], rect[1]))
                    if area(placement) >= area(placement_rect(self.doc.device(d.id))) - 1:
                        raise MoveBlocked(f"{d.name} 与 {other.name} 间距不足（至少 {DEVICE_GAP:g} px）")

    def _check_line_clearance(self, out, entering, op):
        for lines, ignored in ((out.wires, op.get('ignore_wires', ())), (out.bundles, op.get('ignore_bundles', ()))):
            for line in lines:
                if line.id not in ignored and not path_clear(line.points, entering, 0):
                    raise MoveBlocked(f"器件的本体会压到 {line.id}")
