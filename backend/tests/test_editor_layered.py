"""Unit tests for the general-purpose layered MOS fallback placer."""
from __future__ import annotations

import unittest

from app.connectivity import build_view
from app.editor_layered import place_layered_mos
from app.model import CircuitDoc, Device, Label, Layout


def _mos(did: str, name: str, kind: str, x: float = 0, y: float = 0) -> Device:
    return Device(id=did, type=kind, name=name, layout=Layout(x=x, y=y))


def _pin_label(lid: str, text: str, dev: Device, pin: str) -> Label:
    px, py = dev.pin_positions()[pin]
    return Label(id=lid, text=text, x=px, y=py, anchor_device_id=dev.id, anchor_pin=pin)


class EditorLayeredTests(unittest.TestCase):
    def test_cascode_stack_aligns_vertically_with_bulk_tie(self) -> None:
        m_bot = _mos("m1", "M1", "NMOS", 0, 0)
        m_top = _mos("m2", "M2", "NMOS", 200, 0)
        doc = CircuitDoc(
            devices=[m_bot, m_top],
            labels=[
                _pin_label("l1", "MID", m_bot, "D"),
                _pin_label("l2", "IN1", m_bot, "G"),
                _pin_label("l3", "VSS", m_bot, "S"),
                _pin_label("l4", "VSS", m_bot, "B"),
                _pin_label("l5", "OUT", m_top, "D"),
                _pin_label("l6", "VB", m_top, "G"),
                _pin_label("l7", "MID", m_top, "S"),
                _pin_label("l8", "MID", m_top, "B"),
            ],
        )
        view = build_view(doc)
        placed, boxes = place_layered_mos(doc, view, {"m1", "m2"}, [])
        self.assertEqual(placed, {"m1", "m2"})
        self.assertEqual(len(boxes), 1)
        # Same column, M2 (closer to OUT / farther from VSS) placed strictly above M1
        self.assertEqual(m_top.layout.x, m_bot.layout.x)
        self.assertLess(m_top.layout.y, m_bot.layout.y)
        # Should emit 2 bulk ties + 1 stack vertical wire
        self.assertEqual(len(doc.wires), 3)

    def test_diode_connected_and_signal_flow_order(self) -> None:
        m_in = _mos("m1", "M1", "NMOS", 0, 0)
        m_out = _mos("m2", "M2", "NMOS", 200, 0)
        doc = CircuitDoc(
            devices=[m_in, m_out],
            labels=[
                _pin_label("l1", "N1", m_in, "D"),
                _pin_label("l2", "N1", m_in, "G"),
                _pin_label("l3", "VSS", m_in, "S"),
                _pin_label("l4", "VSS", m_in, "B"),
                _pin_label("l5", "OUT", m_out, "D"),
                _pin_label("l6", "N1", m_out, "G"),
                _pin_label("l7", "VSS", m_out, "S"),
                _pin_label("l8", "VSS", m_out, "B"),
            ],
        )
        view = build_view(doc)
        placed, _ = place_layered_mos(doc, view, {"m1", "m2"}, [])
        self.assertEqual(placed, {"m1", "m2"})
        # Stage 2 (M2) is driven by M1's drain (N1) -> placed to the right of M1
        self.assertLess(m_in.layout.x, m_out.layout.x)
        # 2 bulk ties + 1 diode-connected loop on M1
        self.assertEqual(len(doc.wires), 3)


if __name__ == "__main__":
    unittest.main()
