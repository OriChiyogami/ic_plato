from __future__ import annotations

import unittest

from app.model import CircuitDoc, Device, Layout
from app.ops import apply_ops


class _Reg:
    libs = {}

    def entry(self, *a):
        return None


class WireGeometryTests(unittest.TestCase):
    def setUp(self):
        self.v = Device(id="v", type="V", name="V1",
                        params={"waveform": "dc", "dc": "1"}, layout=Layout(x=0, y=100))
        self.r = Device(id="r", type="R", name="R1",
                        params={"r": "1k"}, layout=Layout(x=100, y=100))
        self.doc = CircuitDoc(name="w", devices=[self.v, self.r])

    def test_api_wire_cannot_terminate_inside_device_body(self):
        with self.assertRaises(ValueError):
            apply_ops(self.doc, [{"op": "add_wire",
                                  "points": [[0, 100], [100, 70]]}], _Reg())

    def test_api_diagonal_wire_is_orthogonalized(self):
        d = apply_ops(CircuitDoc(name="free"), [{"op": "add_wire",
                                                "points": [[0, 0], [100, 100]]}], _Reg()).doc
        pts = d.wires[-1].points
        self.assertEqual(len(pts), 3)
        self.assertTrue(any(abs(a[0] - b[0]) < 1e-9 or abs(a[1] - b[1]) < 1e-9
                            for a, b in zip(pts, pts[1:])))

    def test_devices_need_keepout_gap(self):
        with self.assertRaises(ValueError):
            apply_ops(CircuitDoc(name="gap"),
                      [{"op": "add_device", "type": "V", "name": "V1",
                        "params": {"waveform": "dc", "dc": "1"},
                        "layout": {"x": 0, "y": 0}},
                       {"op": "add_device", "type": "V", "name": "V2",
                        "params": {"waveform": "dc", "dc": "1"},
                        "layout": {"x": 30, "y": 0}}], _Reg())

    def test_array_pitch_cannot_be_shorter_than_device(self):
        d = apply_ops(CircuitDoc(name="arr"),
                      [{"op": "add_device", "type": "R", "name": "R1",
                        "params": {"r": "1k"}, "layout": {"x": 0, "y": 0}}], _Reg()).doc
        with self.assertRaises(ValueError):
            apply_ops(d, [{"op": "create_array", "device_id": d.devices[0].id,
                           "count": 3, "pitch_x": 10, "pitch_y": 0}], _Reg())
