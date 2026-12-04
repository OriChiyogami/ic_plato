import unittest

from app.bus import plan_bus
from app.connectivity import build_view
from app.model import Bundle, CircuitDoc, Device, DeviceArray, Label, Layout, Wire
from app.netlist import device_line
from app.ops import OpError, apply_ops


def circuit():
    resistors = [Device(id=f"r{i}", name=f"R{i}", type="R", array_index=i,
                        layout=Layout(x=i * 120), params={"r": "1k"}) for i in range(4)]
    block = Device(id="block", name="X1", type="BLOCK", layout=Layout(x=600),
                   block_name="cell", block_subckt=".subckt cell D3 D2 D1 D0\n.ends cell",
                   block_pins=[{"name": f"D[{i}]", "x": -60, "y": i * 20} for i in range(4)])
    arr = DeviceArray(id="arr", name="Data lanes", device_ids=["r2", "r3", "r0", "r1"])
    return CircuitDoc(devices=[*resistors, block], arrays=[arr])


def operation():
    return {"op": "connect_bus", "bus": "DATA[3:0]",
            "from": {"array_id": "arr", "indices": "3:0", "pin": "1"},
            "to": {"device_id": "block", "pins": "D[0:3]"}}


class BusTests(unittest.TestCase):
    def test_graphic_bundles_do_not_produce_electrical_diagnostics(self):
        doc = circuit()
        baseline = build_view(doc)
        doc.bundles = [Bundle(id="a", name="A", members=["A[0]", "A[1]"], points=[[0, -30], [0, -100]]),
                       Bundle(id="b", name="B", members=["B[0]"], points=[[0, -30], [120, -30]])]
        view = build_view(doc)
        self.assertEqual(view.nets, baseline.nets)
        self.assertEqual(view.diagnostics, baseline.diagnostics)

    def test_range_label_diagnoses_a_scalar_net_instead_of_claiming_a_short(self):
        doc = circuit()
        doc.labels = [Label(id="range", text="DATA[3:0]", x=0, y=-30)]
        view = build_view(doc)
        self.assertIn("range_label_scalar", {d.code for d in view.diagnostics})
        self.assertNotIn("bundle_to_single", {d.code for d in view.diagnostics})

    def test_descending_range_uses_stored_indices_and_generates_scalar_netlist(self):
        doc, op = circuit(), operation()
        rows, planned = plan_bus(doc, op)
        self.assertEqual(rows[0], ("DATA[3]", ["R3.1", "X1.D[0]"]))
        self.assertEqual(rows[-1], ("DATA[0]", ["R0.1", "X1.D[3]"]))
        self.assertEqual(len(planned), 8)
        applied = apply_ops(doc, [op], None)
        self.assertEqual(applied.classes, {"topology"})
        self.assertEqual(len(doc.labels), 0)
        self.assertFalse(applied.doc.bundles or applied.doc.wires)
        view = build_view(applied.doc)
        expected = {f"DATA[{i}]": {(f"r{i}", "1"), ("block", f"D[{3-i}]")} for i in range(4)}
        self.assertEqual({n.name: {(p.device_id, p.pin) for p in n.pins}
                          for n in view.nets if n.name.startswith("DATA")}, expected)
        spice = device_line(applied.doc.devices[-1], view)
        self.assertEqual(spice.split()[1:5], ["DATA_3", "DATA_2", "DATA_1", "DATA_0"])
        self.assertEqual(plan_bus(applied.doc, op)[1], [])

    def test_join_existing_named_bus_and_anchored_labels_follow_movement(self):
        doc, op = circuit(), operation()
        op["to"] = None
        doc = apply_ops(doc, [op], None).doc
        self.assertEqual(len(doc.labels), 4)
        op["from"] = {"device_id": "block", "pins": ["D[0]", "D[1]", "D[2]", "D[3]"]}
        doc = apply_ops(doc, [op], None).doc
        moved = apply_ops(doc, [{"op": "move_device", "device_id": "r0", "y": 90}], None).doc
        label = next(l for l in moved.labels if l.anchor_device_id == "r0")
        self.assertEqual(label.resolved_xy(moved), (0, 60))
        view = build_view(moved)
        self.assertEqual(view.pin_net["r0:1"], view.pin_net["block:D[3]"])

    def test_atomic_rejection_for_width_mismatch_or_missing_lane(self):
        for indices, message in (("2:0", "位宽"), ("4:1", "缺少成员"), ("0:256", "256")):
            doc, op = circuit(), operation()
            op["from"]["indices"] = indices
            before = doc.canonical_json()
            with self.assertRaisesRegex(OpError, message):
                apply_ops(doc, [op], None)
            self.assertEqual(doc.canonical_json(), before)

    def test_reject_shorted_lanes_and_conflicting_names(self):
        doc, op = circuit(), operation()
        doc.wires = [Wire(id="w", points=[[0, -30], [120, -30]])]
        with self.assertRaisesRegex(OpError, "共用同一网络"):
            apply_ops(doc, [op], None)
        doc.wires.clear()
        doc.labels = [Label(id="label", text="DATA_3", x=0, y=-30)]
        with self.assertRaisesRegex(OpError, "已有网名"):
            apply_ops(doc, [op], None)
