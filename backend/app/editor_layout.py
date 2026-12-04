"""Rigid layout groups and the physical wiring they carry."""
from collections import defaultdict
from dataclasses import dataclass

from .symbols import transform_point
from .wire_cleanup import _prune_tails
from .connectivity import point_key


@dataclass(frozen=True)
class RigidMove:
    pivot: tuple[float, float]
    delta: tuple[float, float] = (0., 0.)
    rot: int = 0

    def point(self, p):
        x, y = self.pivot
        dx, dy = self.delta
        return transform_point(p[0]-x, p[1]-y, x+dx, y+dy, self.rot, False)

    def layout(self, lay):
        x, y = self.point((lay.x, lay.y))
        return lay.model_copy(update={"x": x, "y": y, "rot": (lay.rot + self.rot) % 360})

    def path(self, points):
        return [list(self.point(p)) for p in points]


def island_members(view):
    pins, wires = defaultdict(list), defaultdict(list)
    for net in view.nets:
        for pin in net.pins:
            pins[view.pin_island[f"{pin.device_id}:{pin.pin}"]].append(pin)
    for wire in view.doc.wires:
        wires[view.wire_island[wire.id]].append(wire)
    return pins, wires


def group_wires(view):
    """Carry full conductors between group pins, including internal trunks with an external tee."""
    doc = view.doc
    if not doc.layout_groups:
        return {}
    groups = {did: g.id for g in doc.layout_groups for did in g.device_ids}
    pins, islands = island_members(view)
    claims = {}
    for island, wires in islands.items():
        by_group = defaultdict(set)
        for pin in pins[island]:
            by_group[groups.get(pin.device_id)].add(point_key(pin.x, pin.y))
        if len(by_group) == 1 and None not in by_group:
            gid = next(iter(by_group))
            claims.update((w.id, gid) for w in wires)
            continue
        for gid, points in by_group.items():
            if gid is None or len(points) < 2:
                continue
            inner = doc.model_copy(update={"wires": [w.model_copy() for w in wires], "labels": []})
            _prune_tails(inner, points, set())
            original = {w.id: w.points for w in wires}
            for w in inner.wires:
                if w.points == original[w.id]:
                    claims[w.id] = None if w.id in claims else gid
    return {wid: gid for wid, gid in claims.items() if gid is not None}


def remember_node_names(doc, before):
    names = {}
    for net in before.nets:
        if net.label_ids or net.is_ground:
            continue
        if net.pins:
            pin = net.pins[0]
            names[f"pin:{pin.device_id}:{pin.pin}"] = net.spice_name
        elif net.wire_ids:
            names[f"wire:{net.wire_ids[0]}"] = net.spice_name
    doc.anonymous_names = names or None
