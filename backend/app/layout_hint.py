"""Lightweight semantic layout hint schema for AI/CLI-driven schematic arrangement.

Supported fields (all optional):
- net_roles: {net_name: role} where role in {power, ground, clock, control, bus, input, output, signal}
- flow_order: [device_name_or_id, ...] preferred left-to-right ordering
- symmetry_pairs: [[dev_a, dev_b], ...] pairs to place side-by-side with opposite horizontal facing
- prefer_label_nets: [net_name, ...] nets to keep as local labels instead of routing across columns
- hide_bulk_ties: bool (if True, omit local B-to-S/D tie wires)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

VALID_ROLES = {"power", "ground", "clock", "control", "bus", "input", "output", "signal"}


@dataclass(frozen=True)
class LayoutHint:
    net_roles: dict[str, str] = field(default_factory=dict)
    flow_order: dict[str, int] = field(default_factory=dict)
    symmetry_pairs: tuple[tuple[str, str], ...] = ()
    prefer_label_nets: frozenset[str] = frozenset()
    hide_bulk_ties: bool = False


def _resolve_device_id(token: str, by_id: dict[str, str], by_name: dict[str, str]) -> str | None:
    if token in by_id:
        return token
    return by_name.get(token.strip().casefold())


def parse_layout_hint(raw: dict[str, Any] | LayoutHint | None, devices: list[Any] | None = None) -> LayoutHint:
    """Normalize an optional raw dict into a validated LayoutHint."""
    if raw is None:
        return LayoutHint()
    if isinstance(raw, LayoutHint):
        return raw
    if not isinstance(raw, dict):
        raise ValueError("layout_hint must be a JSON object")

    by_id = {d.id: d.id for d in (devices or [])}
    by_name = {d.name.strip().casefold(): d.id for d in (devices or [])}

    net_roles: dict[str, str] = {}
    raw_roles = raw.get("net_roles")
    if raw_roles is not None:
        if not isinstance(raw_roles, dict):
            raise ValueError("layout_hint.net_roles must be a dict")
        for net, role in raw_roles.items():
            role_s = str(role).strip().lower()
            if role_s not in VALID_ROLES:
                raise ValueError(f"Unsupported layout_hint net role: {role}")
            net_roles[str(net).strip().casefold()] = role_s

    flow_order: dict[str, int] = {}
    raw_flow = raw.get("flow_order")
    if raw_flow is not None:
        if not isinstance(raw_flow, list):
            raise ValueError("layout_hint.flow_order must be a list")
        for idx, item in enumerate(raw_flow):
            did = _resolve_device_id(str(item), by_id, by_name) if devices is not None else str(item)
            if did:
                flow_order[did] = idx

    pairs: list[tuple[str, str]] = []
    raw_pairs = raw.get("symmetry_pairs")
    if raw_pairs is not None:
        if not isinstance(raw_pairs, list):
            raise ValueError("layout_hint.symmetry_pairs must be a list")
        for pair in raw_pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("Each entry in layout_hint.symmetry_pairs must contain exactly 2 devices")
            a = _resolve_device_id(str(pair[0]), by_id, by_name) if devices is not None else str(pair[0])
            b = _resolve_device_id(str(pair[1]), by_id, by_name) if devices is not None else str(pair[1])
            if a and b and a != b:
                pairs.append((a, b))

    prefer_labels: set[str] = set()
    raw_labels = raw.get("prefer_label_nets")
    if raw_labels is not None:
        if not isinstance(raw_labels, list):
            raise ValueError("layout_hint.prefer_label_nets must be a list")
        prefer_labels = {str(n).strip().casefold() for n in raw_labels if str(n).strip()}

    return LayoutHint(
        net_roles=net_roles,
        flow_order=flow_order,
        symmetry_pairs=tuple(pairs),
        prefer_label_nets=frozenset(prefer_labels),
        hide_bulk_ties=bool(raw.get("hide_bulk_ties", False)),
    )
