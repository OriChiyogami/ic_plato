"""General-purpose layered MOS fallback placer for topologies unmatched by exact motifs.

Algorithm:
1. Vertical orientation & layering via D-S channel BFS from power (top) and ground (bottom).
2. Horizontal ordering via cycle-safe G -> D/S signal-flow ranking, keeping degree-2 D-S stacks
   aligned in the same column for straight vertical wiring.
3. Clean local wiring only:
   - body tie when B shares a net with S or D;
   - diode-connected loop when G shares a net with D or S;
   - direct vertical connection between stacked devices in the same column.
"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from itertools import pairwise
from math import ceil
from uuid import NAMESPACE_URL, uuid5

from .keepout import rect_overlap
from .model import Wire
from .signal_names import signal_role

COL_PITCH = 220
ROW_PITCH = 160
RAIL_ROLES = {"power", "ground"}


def _natural_key(name: str):
    return tuple(int(s) if s.isdigit() else s for s in re.split(r"(\d+)", name.casefold()))


def _make_wire(key, path) -> Wire:
    wid = uuid5(NAMESPACE_URL, repr(("layered", key))).hex
    return Wire(id=f"wire_{wid}", points=[[round(p[0], 3), round(p[1], 3)] for p in path])


def _bfs_distances(adj: dict[str, list[tuple[str, str]]], seeds: set[str]) -> dict[str, int]:
    dist: dict[str, int] = {}
    q: deque[str] = deque()
    for s in sorted(seeds):
        dist[s] = 0
        q.append(s)
    while q:
        cur = q.popleft()
        d = dist[cur]
        for nxt, _ in adj.get(cur, ()):
            if nxt not in dist:
                dist[nxt] = d + 1
                q.append(nxt)
    return dist


def _stack_components(
    mos_ids: set[str],
    pin_net: dict[str, str],
    roles: dict[str, str],
    orient: dict[str, tuple[str, str]],
) -> list[list[str]]:
    """Group movable MOS devices that form strict vertical D-S stacks (bottom -> top, degree <= 2)."""
    net_devs: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for did in sorted(mos_ids):
        top_pin, bot_pin = orient[did]
        top_net, bot_net = pin_net[f"{did}:{top_pin}"], pin_net[f"{did}:{bot_pin}"]
        if top_net == bot_net:
            continue
        if roles.get(top_net) not in RAIL_ROLES:
            net_devs[top_net].append((did, "top"))
        if roles.get(bot_net) not in RAIL_ROLES:
            net_devs[bot_net].append((did, "bot"))

    adj: dict[str, set[str]] = defaultdict(set)
    for entries in net_devs.values():
        if len(entries) == 2:
            (a, end_a), (b, end_b) = entries
            if a != b and end_a != end_b:
                adj[a].add(b)
                adj[b].add(a)

    seen: set[str] = set()
    comps: list[list[str]] = []
    for did in sorted(mos_ids):
        if did in seen:
            continue
        stack = [did]
        comp: list[str] = []
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            comp.append(cur)
            for nxt in sorted(adj.get(cur, ())):
                if nxt not in seen:
                    stack.append(nxt)
        comps.append(comp)
    return comps


def place_layered_mos(doc, view, movable: set[str], barriers: list[tuple[float, float, float, float]],
                      prefer_labels: set[str] | None = None,
                      layout_hint=None) -> tuple[set[str], list[tuple[float, float, float, float]]]:
    """Place remaining unmatched MOS devices using D-S vertical layering and G->D horizontal flow.

    Returns (placed_device_ids, added_barrier_boxes).
    """
    from .layout_hint import parse_layout_hint

    label_roles = prefer_labels or set()
    mos = [d for d in doc.devices if d.id in movable and d.type in ("PMOS", "NMOS")]
    if not mos:
        return set(), []

    hint = parse_layout_hint(layout_hint, doc.devices)
    nets = {n.id: n for n in view.nets}
    roles = {
        nid: (
            hint.net_roles[n.name.strip().casefold()]
            if n.name.strip().casefold() in hint.net_roles
            else ("ground" if n.is_ground else signal_role(n.name))
        )
        for nid, n in nets.items()
    }
    label_nets = {nid for nid, n in nets.items() if n.name.strip().casefold() in hint.prefer_label_nets}
    mirror_right = {b for _, b in hint.symmetry_pairs}
    pin_net = view.pin_net
    dev_by_id = {d.id: d for d in mos}
    mos_ids = set(dev_by_id)

    # 1. Build undirected D-S channel graph over movable MOS devices only.
    ds_adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
    power_nets: set[str] = set()
    ground_nets: set[str] = set()
    for d in mos:
        dn, sn = pin_net[f"{d.id}:D"], pin_net[f"{d.id}:S"]
        for nid in (dn, sn):
            r = roles.get(nid, "signal")
            if r == "power":
                power_nets.add(nid)
            elif r == "ground":
                ground_nets.add(nid)
        if dn != sn:
            ds_adj[dn].append((sn, d.id))
            ds_adj[sn].append((dn, d.id))

    dist_p = _bfs_distances(ds_adj, power_nets) if power_nets else {}
    dist_g = _bfs_distances(ds_adj, ground_nets) if ground_nets else {}
    max_g = max(dist_g.values(), default=1)

    orient: dict[str, tuple[str, str]] = {}
    row_rank: dict[str, int] = {}
    for d in mos:
        dn, sn = pin_net[f"{d.id}:D"], pin_net[f"{d.id}:S"]
        if dn in power_nets and sn not in power_nets:
            top_pin, bot_pin = "D", "S"
        elif sn in power_nets and dn not in power_nets:
            top_pin, bot_pin = "S", "D"
        elif dn in ground_nets and sn not in ground_nets:
            top_pin, bot_pin = "S", "D"
        elif sn in ground_nets and dn not in ground_nets:
            top_pin, bot_pin = "D", "S"
        elif dn in dist_p and sn in dist_p and dist_p[dn] != dist_p[sn]:
            top_pin, bot_pin = ("D", "S") if dist_p[dn] < dist_p[sn] else ("S", "D")
        elif dn in dist_g and sn in dist_g and dist_g[dn] != dist_g[sn]:
            top_pin, bot_pin = ("D", "S") if dist_g[dn] > dist_g[sn] else ("S", "D")
        else:
            top_pin, bot_pin = ("S", "D") if d.type == "PMOS" else ("D", "S")
        orient[d.id] = (top_pin, bot_pin)

        top_net = pin_net[f"{d.id}:{top_pin}"]
        bot_net = pin_net[f"{d.id}:{bot_pin}"]
        if top_net in dist_p:
            row_rank[d.id] = dist_p[top_net]
        elif bot_net in dist_g:
            row_rank[d.id] = max(0, max_g - dist_g[bot_net])
        else:
            row_rank[d.id] = 0 if d.type == "PMOS" else 1

    # 2. Horizontal signal-flow ranking via G -> D/S edges (cycle-safe Bellman-Ford style).
    drivers: dict[str, set[str]] = defaultdict(set)
    for d in mos:
        for p in ("D", "S"):
            nid = pin_net[f"{d.id}:{p}"]
            if roles.get(nid) not in RAIL_ROLES and roles.get(nid) not in label_roles:
                drivers[nid].add(d.id)

    flow_rank: dict[str, int] = {did: 0 for did in mos_ids}
    edges: list[tuple[str, str]] = []
    for d in mos:
        gn = pin_net[f"{d.id}:G"]
        if roles.get(gn) in RAIL_ROLES or roles.get(gn) in label_roles:
            continue
        for src in drivers.get(gn, ()):
            if src != d.id:
                edges.append((src, d.id))

    max_iters = min(len(mos), 12)
    for _ in range(max_iters):
        changed = False
        for src, dst in edges:
            cand = flow_rank[src] + 1
            if cand > flow_rank[dst] and cand <= max_iters:
                flow_rank[dst] = cand
                changed = True
        if not changed:
            break

    # 3. Group strict vertical stacks into columns; order columns by signal flow then name.
    comps = _stack_components(mos_ids, pin_net, roles, orient)
    columns: list[list[str]] = []
    for comp in comps:
        comp_sorted = sorted(comp, key=lambda did: (row_rank[did], dev_by_id[did].type != "PMOS", _natural_key(dev_by_id[did].name)))
        # Ensure unique row slot inside a column; split if two share identical row and aren't linked.
        columns.append(comp_sorted)

    def _col_sort_key(col: list[str]):
        hint_ranks = [hint.flow_order[did] for did in col if did in hint.flow_order]
        return (
            0 if hint_ranks else 1,
            min(hint_ranks) if hint_ranks else 0,
            min(flow_rank[did] for did in col),
            min(row_rank[did] for did in col),
            _natural_key(dev_by_id[col[0]].name),
        )

    columns.sort(key=_col_sort_key)

    # Normalize row indices densely from 0..num_rows-1 while keeping stacks ordered top-to-bottom.
    col_rows: list[list[tuple[str, int]]] = []
    max_rows = 1
    for col in columns:
        assigned: list[tuple[str, int]] = []
        used_rows: set[int] = set()
        for did in col:
            r = row_rank[did]
            while r in used_rows:
                r += 1
            used_rows.add(r)
            assigned.append((did, r))
            max_rows = max(max_rows, r + 1)
        col_rows.append(assigned)

    x0 = ceil(min(d.layout.x for d in mos) / 10) * 10
    y0 = ceil(min(d.layout.y for d in mos) / 10) * 10
    box_w = max(1, len(col_rows)) * COL_PITCH
    box_h = max_rows * ROW_PITCH
    while True:
        box = (x0 - 110, y0 - 100, x0 + box_w, y0 + box_h)
        hits = [r for r in barriers if rect_overlap(box, r)]
        if not hits:
            break
        y0 = ceil((max(r[3] for r in hits) + 100) / 10) * 10

    # 4. Place devices and emit clean local wires only.
    placed_coords: dict[str, tuple[float, float]] = {}
    for ci, assigned in enumerate(col_rows):
        cx = x0 + ci * COL_PITCH
        ordered_in_col: list[tuple[str, dict[str, tuple[float, float]], str, str]] = []
        for did, ri in assigned:
            cy = y0 + ri * ROW_PITCH
            dev = dev_by_id[did]
            top_pin, bot_pin = orient[did]
            dev.layout.x = cx
            dev.layout.y = cy
            dev.layout.rot = 0 if top_pin == "D" else 180
            dev.layout.mirror = top_pin == "S"
            if did in mirror_right:
                dev.layout.mirror = not dev.layout.mirror
            pts = dev.pin_positions()
            placed_coords[did] = (cx, cy)
            ordered_in_col.append((did, pts, top_pin, bot_pin))

            # Local bulk tie (B == S or B == D)
            if not hint.hide_bulk_ties:
                bx, by = pts["B"]
                b_net = pin_net[f"{did}:B"]
                tie_pin = None
                if b_net == pin_net[f"{did}:S"]:
                    tie_pin = "S"
                elif b_net == pin_net[f"{did}:D"]:
                    tie_pin = "D"
                if tie_pin:
                    sx, sy = pts[tie_pin]
                    jog = bx + (-10 if did in mirror_right else 10)
                    doc.wires.append(_make_wire((did, "bulk"), [(sx, sy), (jog, sy), (jog, by), (bx, by)]))

            # Compact diode-connected loop (G == D or G == S, non-rail)
            g_net = pin_net[f"{did}:G"]
            if roles.get(g_net) not in RAIL_ROLES:
                diode_pin = None
                if g_net == pin_net[f"{did}:D"]:
                    diode_pin = "D"
                elif g_net == pin_net[f"{did}:S"]:
                    diode_pin = "S"
                if diode_pin:
                    gx, gy = pts["G"]
                    dx, dy = pts[diode_pin]
                    loop_x = gx - 20
                    doc.wires.append(_make_wire((did, "diode"), [(gx, gy), (loop_x, gy), (loop_x, dy), (dx, dy)]))

        # Direct vertical connection between consecutive stacked devices in the same column
        for (id_a, pts_a, _, bot_a), (id_b, pts_b, top_b, _) in pairwise(ordered_in_col):
            net_a = pin_net[f"{id_a}:{bot_a}"]
            net_b = pin_net[f"{id_b}:{top_b}"]
            if net_a == net_b and roles.get(net_a) not in RAIL_ROLES and roles.get(net_a) not in label_roles:
                pa, pb = pts_a[bot_a], pts_b[top_b]
                if abs(pa[0] - pb[0]) < 1e-6:
                    doc.wires.append(_make_wire((id_a, id_b, "stack"), [pa, pb]))
                else:
                    mid_y = (pa[1] + pb[1]) / 2
                    doc.wires.append(_make_wire((id_a, id_b, "stack"), [pa, (pa[0], mid_y), (pb[0], mid_y), pb]))

    return mos_ids, [box]
