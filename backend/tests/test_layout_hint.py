"""Unit tests for semantic layout_hint overrides in editor_layered."""
from __future__ import annotations

import unittest

from app.connectivity import build_view
from app.editor_layered import place_layered_mos
from app.layout_hint import parse_layout_hint
from app.model import CircuitDoc, Device, Label, Layout


def _mos(did: str, name: str, kind: str, x: float = 0, y: float = 0) -> Device:
    return Device(id=did, type=kind, name=name, layout=Layout(x=x, y=y))


def _pin_label(lid: str, text: str, dev: Device, pin: str) -> Label:
    px, py = dev.pin_positions()[pin]
    return Label(id=lid, text=text, x=px, y=py, anchor_device_id=dev.id, anchor_pin=pin)


class LayoutHintTests(unittest.TestCase):
    def test_net_roles_and_flow_order(self) -> None:
        m1 = _mos("m1", "M1", "NMOS", 0, 0)
        m2 = _mos("m2", "M2", "NMOS", 200, 0)
        doc = CircuitDoc(
            devices=[m1, m2],
            labels=[
                _pin_label("l1", "RAIL_HI", m1, "D"),
                _pin_label("l2", "IN_A", m1, "G"),
                _pin_label("l3", "RAIL_LO", m1, "S"),
                _pin_label("l4", "RAIL_LO", m1, "B"),
                _pin_label("l5", "RAIL_HI", m2, "D"),
                _pin_label("l6", "IN_B", m2, "G"),
                _pin_label("l7", "RAIL_LO", m2, "S"),
                _pin_label("l8", "RAIL_LO", m2, "B"),
            ],
        )
        hint = parse_layout_hint(
            {
                "net_roles": {"RAIL_HI": "power", "RAIL_LO": "ground"},
                "flow_order": ["M2", "M1"],
                "hide_bulk_ties": True,
            },
            doc.devices,
        )
        view = build_view(doc)
        place_layered_mos(doc, view, {"m1", "m2"}, [], layout_hint=hint)
        # flow_order places M2 to the left of M1
        self.assertLess(m2.layout.x, m1.layout.x)
        # hide_bulk_ties suppresses bulk tie wires
        self.assertEqual(len(doc.wires), 0)

    def test_symmetry_pair_mirrors_right_device(self) -> None:
        m1 = _mos("m1", "M_L", "NMOS", 0, 0)
        m2 = _mos("m2", "M_R", "NMOS", 200, 0)
        doc = CircuitDoc(
            devices=[m1, m2],
            labels=[
                _pin_label("l1", "OUT_P", m1, "D"),
                _pin_label("l2", "IN_P", m1, "G"),
                _pin_label("l3", "TAIL", m1, "S"),
                _pin_label("l4", "VSS", m1, "B"),
                _pin_label("l5", "OUT_N", m2, "D"),
                _pin_label("l6", "IN_N", m2, "G"),
                _pin_label("l7", "TAIL", m2, "S"),
                _pin_label("l8", "VSS", m2, "B"),
            ],
        )
        view = build_view(doc)
        place_layered_mos(
            doc, view, {"m1", "m2"}, [],
            layout_hint={"symmetry_pairs": [["M_L", "M_R"]]},
        )
        self.assertEqual(m1.layout.y, m2.layout.y)
        self.assertLess(m1.layout.x, m2.layout.x)
        self.assertNotEqual(m1.layout.mirror, m2.layout.mirror)


if __name__ == "__main__":
    unittest.main()
