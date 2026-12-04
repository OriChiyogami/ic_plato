from __future__ import annotations

import unittest

from app.connectivity import build_view
from app.model import CircuitDoc, Device, Label, Layout, Probe, Wire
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

    def test_cut_on_an_otherwise_connected_net_reports_both_open_ends(self):
        self.doc.wires = [Wire(id="left", points=[[0, 70], [40, 70]]),
                          Wire(id="right", points=[[100, 70], [50, 70]])]
        self.doc.labels = [Label(id="a", text="OUT", x=0, y=70),
                           Label(id="b", text="OUT", x=100, y=70)]
        view = build_view(self.doc)
        out = next(n for n in view.nets if n.name == "OUT")
        self.assertEqual({p.device_id for p in out.pins}, {"r", "v"})
        self.assertEqual({d.wire_id for d in view.diagnostics if d.code == "wire_dangling_end"},
                         {"left", "right"})

    def test_labels_and_explicit_open_ends_terminate_a_wire(self):
        doc = apply_ops(self.doc, [{"op": "add_wire", "points": [[0, 70], [40, 70]],
                                    "open_ends": [False, True]}], _Reg()).doc
        self.assertFalse(any(d.code == "wire_dangling_end" for d in build_view(doc).diagnostics))
        doc.wires[0].open_ends = None
        doc.labels.append(Label(id="out", text="OUT", x=40, y=70))
        self.assertFalse(any(d.code == "wire_dangling_end" for d in build_view(doc).diagnostics))

    def test_cleanup_removes_shared_tail_and_moves_the_visible_tee(self):
        self.doc.wires = [Wire(id="rail", points=[[0, 70], [100, 70]]),
                          Wire(id="branch", points=[[20, 0], [20, 70], [70, 70]])]
        self.doc.labels = [Label(id="branch_label", text="SIGNAL", x=20, y=0)]
        out = apply_ops(self.doc, [{"op": "clean_wires"}], _Reg()).doc
        self.assertEqual(out.wire("branch").points, [[20, 0], [20, 70]])
        self.assertEqual(build_view(out).junctions, [[20, 70]])

    def test_cleanup_does_not_turn_a_crossing_into_a_contact(self):
        doc = CircuitDoc(wires=[Wire(id="rail", points=[[0, 70], [100, 70]]),
                                Wire(id="branch", points=[[20, 0], [20, 70], [70, 70]]),
                                Wire(id="other", points=[[20, 50], [20, 90]])])
        doc.labels = [Label(id=f"{w.id}-{i}", text="A" if w.id != "other" else "B", x=x, y=y)
                      for w in doc.wires for i, (x, y) in enumerate((w.points[0], w.points[-1]))
                      if (w.id, i) != ("branch", 1)]
        out = apply_ops(doc, [{"op": "clean_wires"}], _Reg()).doc
        self.assertEqual(out.canonical_json(), doc.canonical_json())

    def test_cleanup_does_not_remove_third_wire_contact_at_old_end(self):
        doc = CircuitDoc(wires=[Wire(id="rail", points=[[0, 70], [100, 70]]),
                                Wire(id="branch", points=[[20, 0], [20, 70], [70, 70]]),
                                Wire(id="other", points=[[70, 50], [70, 90]])])
        doc.labels = [Label(id=f"{w.id}-{i}", text="A", x=x, y=y)
                      for w in doc.wires for i, (x, y) in enumerate((w.points[0], w.points[-1]))
                      if (w.id, i) != ("branch", 1)]
        out = apply_ops(doc, [{"op": "clean_wires"}], _Reg()).doc
        self.assertEqual(out.canonical_json(), doc.canonical_json())

    def test_cleanup_rejoins_two_pieces_from_an_old_double_click(self):
        self.doc.wires = [Wire(id="left", points=[[0, 70], [50, 70]]),
                          Wire(id="right", points=[[50, 70], [100, 70]])]
        out = apply_ops(self.doc, [{"op": "clean_wires"}], _Reg()).doc
        self.assertEqual([w.points for w in out.wires], [[[0, 70], [100, 70]]])
        self.assertIn({"v", "r"}, [{p.device_id for p in n.pins} for n in build_view(out).nets])

    def test_cleanup_prunes_tee_overhang_and_a_chain_without_renumbering_nodes(self):
        self.doc.wires = [Wire(id="free", points=[[-50, -50], [-20, -50]]),
                          Wire(id="rail", points=[[-20, 50], [100, 50]]),
                          Wire(id="branch", points=[[50, 50], [50, 10]]),
                          Wire(id="tail", points=[[50, 20], [80, 20]]),
                          Wire(id="v-lead", points=[[0, 70], [0, 50]]),
                          Wire(id="r-lead", points=[[100, 70], [100, 50]]),
                          Wire(id="stub", points=[[100, 130], [140, 130]])]
        before = build_view(self.doc)
        out = apply_ops(self.doc, [{"op": "clean_wires"}], _Reg()).doc
        self.assertEqual({w.id for w in out.wires}, {"rail", "v-lead", "r-lead"})
        self.assertEqual(out.wire("rail").points, [[0, 50], [100, 50]])
        signature = lambda view: {tuple((p.device_id, p.pin) for p in n.pins): n.spice_name
                                  for n in view.nets if n.pins}
        self.assertEqual(signature(before), signature(build_view(out)))
        self.assertEqual(out, apply_ops(out, [{"op": "clean_wires"}], _Reg()).doc)

    def test_cleanup_preserves_intentional_stubs_wire_probes_and_interior_labels(self):
        self.doc.wires = [Wire(id="bridge", points=[[0, 70], [0, 50], [100, 50], [100, 70]]),
                          Wire(id="intent", points=[[25, 50], [25, 10]], open_ends=(False, True)),
                          Wire(id="probed", points=[[50, 50], [50, 0]]),
                          Wire(id="marked", points=[[75, 50], [75, 0]]),
                          Wire(id="loop", points=[[0, -70], [50, -70], [50, -30], [0, -30], [0, -70]])]
        self.doc.labels = [Label(id="signal", text="SIGNAL", x=75, y=20)]
        net = next(n for n in build_view(self.doc).nets if n.name == "SIGNAL")
        self.doc.probes = [Probe(id="probe", label="sense", target={"net_id": net.id, "wire_id": "probed", "x": 50, "y": 10})]
        out = apply_ops(self.doc, [{"op": "clean_wires"}], _Reg()).doc
        self.assertEqual(out.wire("intent"), self.doc.wire("intent"))
        self.assertEqual(out.wire("probed"), self.doc.wire("probed"))
        self.assertEqual(out.wire("marked").points, [[75, 50], [75, 20]])
        self.assertIsNone(out.wire("loop"))
        net = next(n for n in build_view(out).nets if n.name == "SIGNAL")
        self.assertEqual(out.probes[0].target, {"net_id": net.id, "wire_id": "probed", "x": 50, "y": 10})

    def test_cleanup_preserves_legacy_bus_endpoints(self):
        taps = [Device(id=f"tap{i}", name=f"T{i}", type="BUSTAP", layout=Layout(x=i*200, y=0),
                       bundle_name=name, bundle_count=2, bundle_side="right")
                for i, name in enumerate(("A", "B"))]
        wire = Wire(id="bus", points=[list(d.pin_positions()["bus"]) for d in taps])
        doc = CircuitDoc(devices=taps, wires=[wire])
        self.assertEqual(apply_ops(doc, [{"op": "clean_wires"}], _Reg()).doc, doc)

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
