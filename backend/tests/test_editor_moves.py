import unittest

from app.connectivity import build_view
from app.keepout import keepout_rect, path_clear
from app.model import Bundle, CircuitDoc, Device, Label, Layout, Probe, Wire
from app.ops import apply_ops


def resistor(name, x, y=0):
    return Device(id=name, name=name, type="R", layout=Layout(x=x, y=y), params={"r": "1k"})


def connected_pair():
    return CircuitDoc(devices=[resistor("R1", 0), resistor("R2", 160)],
                      wires=[Wire(id="bridge", points=[[0, -30], [0, -60], [160, -60], [160, -30]])])


def locked_pair(doc):
    return apply_ops(doc, [{"op": "lock_layout", "device_ids": ["R2", "R1"]}], None).doc


class EditorMoveTests(unittest.TestCase):
    def move(self, doc, **op):
        return apply_ops(doc, [{"op": "move_selection", **op}], None).doc

    def test_locked_group_round_trips_and_drags_from_one_member(self):
        doc = connected_pair()
        locked = locked_pair(doc)
        self.assertEqual(doc.electrical_hash(), locked.electrical_hash())
        self.assertEqual(CircuitDoc.model_validate_json(locked.model_dump_json()), locked)
        moved = self.move(locked, device_ids=["R2"], dx=40, dy=20)
        self.assertEqual([(d.layout.x, d.layout.y) for d in moved.devices], [(40, 20), (200, 20)])
        self.assertEqual(moved.wire("bridge").points, [[40, -10], [40, -40], [200, -40], [200, -10]])
        unlocked = apply_ops(moved, [{"op": "unlock_layout", "device_ids": ["R2"]}], None).doc
        self.assertFalse(unlocked.layout_groups)
        self.assertEqual(self.move(unlocked, device_ids=["R2"], dx=80).device("R1"), unlocked.device("R1"))

    def test_locked_group_rotates_once_around_anchor_and_carries_tee_contacts(self):
        doc = connected_pair()
        doc.devices.append(resistor("R3", 80, -220))
        doc.wires.append(Wire(id="branch", points=[[80, -60], [80, -190]]))
        doc.labels = [Label(id="sense", text="OUT", x=20, y=-60)]
        doc.probes = [Probe(id="meas", target={"wire_id": "bridge", "x": 100, "y": -60})]
        locked = locked_pair(doc)
        for ids in (["R2"], ["R1", "R2"]):
            out = self.move(locked, device_ids=ids, rotate=90)
            self.assertEqual([(d.layout.x, d.layout.y, d.layout.rot) for d in out.devices[:2]],
                             [(0, 0, 90), (0, 160, 90)])
            self.assertEqual(out.devices[2], doc.devices[2])
            self.assertEqual(out.wire("bridge").points, [[30, 0], [60, 0], [60, 160], [30, 160]])
            self.assertIn([60, 80], out.wire("branch").points)
            self.assertEqual(out.label("sense").resolved_xy(out), (60, 20))
            self.assertEqual((out.probes[0].target["x"], out.probes[0].target["y"]), (60, 100))
            view = build_view(out)
            self.assertEqual(len({view.pin_island[p] for p in ("R1:1", "R2:1", "R3:2")}), 1)
            names = lambda d: {p: n.spice_name for n in build_view(d).nets for p in (
                (r.device_id, r.pin) for r in n.pins)}
            self.assertEqual(names(out), names(doc))

    def test_deleting_member_dissolves_two_member_group(self):
        for op in ({"op": "delete_selection", "device_ids": ["R1"]}, {"op": "delete_device", "device_id": "R1"}):
            out = apply_ops(locked_pair(connected_pair()), [op], None).doc
            self.assertFalse(out.layout_groups)

    def test_move_removes_old_detour_between_contacts(self):
        doc = CircuitDoc(devices=[resistor("R1", 0)], wires=[
            Wire(id="tail", points=[[0, -30], [0, -80], [120, -80], [120, -120], [40, -120]]),
            Wire(id="rail", points=[[20, -120], [200, -120]]),
        ])
        moved = self.move(doc, device_ids=["R1"], dx=40, dy=0)
        self.assertEqual(moved.wire("tail").points, [[40, -30], [40, -120]])
        self.assertEqual(moved.wire("rail").points, doc.wire("rail").points)
        self.assertEqual(build_view(moved).junctions, [[40, -120]])

    def test_shortcut_does_not_join_an_unrelated_wire(self):
        doc = CircuitDoc(devices=[resistor("R1", 0)], wires=[
            Wire(id="tail", points=[[0, -30], [0, -100], [120, -100], [120, -160], [40, -160]]),
            Wire(id="loose", points=[[40, -80], [70, -80]]),
        ])
        moved = self.move(doc, device_ids=["R1"], dx=40, dy=0)
        self.assertGreater(len(moved.wire("tail").points), 2)
        self.assertFalse(any(set(n.wire_ids) == {"tail", "loose"} for n in build_view(moved).nets))

    def test_moving_branch_cuts_a_redundant_return_to_the_same_rail(self):
        doc = CircuitDoc(devices=[resistor("R1", 0)], wires=[
            Wire(id="branch", points=[[0, -30], [0, -160], [180, -160], [180, -100]]),
            Wire(id="rail", points=[[20, -100], [220, -100]]),
        ])
        for x in (50, 40, 60, 50):
            doc = apply_ops(doc, [{"op": "move_device", "device_id": "R1", "x": x}], None).doc
            self.assertEqual(doc.wire("branch").points, [[x, -30], [x, -100]])
            self.assertEqual(build_view(doc).junctions, [[x, -100]])

    def test_group_translates_whole_manual_route_once_and_carries_annotations(self):
        doc = connected_pair()
        doc.labels = [Label(id="name", text="OUT", x=30, y=-60)]
        doc.probes = [Probe(id="probe", target={"wire_id": "bridge", "x": 60, "y": -60})]
        doc.bundles = [Bundle(id="bus", points=[[0, 90], [160, 90]])]
        for selected_wires in ([], ["bridge"]):
            moved = self.move(doc, device_ids=["R2", "R1"], wire_ids=selected_wires,
                              label_ids=["name"], bundle_ids=["bus"], dx=80, dy=40)
            self.assertEqual(moved.wires[0].points, [[80, 10], [80, -20], [240, -20], [240, 10]])
            self.assertEqual(moved.labels[0].resolved_xy(moved), (110, -20))
            self.assertEqual(moved.probes[0].target["x"], 140)
            self.assertEqual(moved.probes[0].target["y"], -20)
            self.assertEqual(moved.bundles[0].points, [[80, 130], [240, 130]])
            net = next(n for n in build_view(moved).nets if n.name == "OUT")
            self.assertEqual({p.device_id for p in net.pins}, {"R1", "R2"})
        self.assertEqual(doc.devices[0].layout.x, 0)

    def test_nearby_wire_keeps_its_own_pin(self):
        doc = CircuitDoc(devices=[resistor("R1", 0)],
                         wires=[Wire(id="loose", points=[[10, -30], [10, -100]])])
        moved = apply_ops(doc, [{"op": "move_device", "device_id": "R1", "x": 80}], None).doc
        self.assertEqual(moved.wires[0].points, doc.wires[0].points)

    def test_move_pushes_existing_wire_around_new_keepout(self):
        doc = CircuitDoc(devices=[resistor("R1", 0, 100)],
                         wires=[Wire(id="w", points=[[-100, 0], [100, 0]])])
        out = self.move(doc, device_ids=["R1"], dy=-100, assist=True)
        self.assertEqual(out.devices[0].layout.y, 0)
        self.assertGreater(len(out.wires[0].points), 2)
        self.assertEqual(out.wires[0].points[::len(out.wires[0].points)-1], doc.wires[0].points)
        self.assertTrue(path_clear(out.wires[0].points, [(keepout_rect(out.devices[0]), "R1")], 0))

    def test_property_layout_uses_the_same_move_as_drag(self):
        doc = connected_pair()
        for command in ({"op": "move_device", "x": 60, "rot": 90, "mirror": True},
                        {"op": "update_device", "layout": {"x": 60, "rot": 90, "mirror": True}}):
            out = apply_ops(doc, [{"device_id": "R1", **command}], None).doc
            self.assertEqual(tuple(out.wires[0].points[0]), out.devices[0].pin_positions()["1"])
            self.assertEqual(out.wires[0].points[-1], [160, -30])
            self.assertTrue(all(a[0] == b[0] or a[1] == b[1] for a, b in zip(out.wires[0].points, out.wires[0].points[1:])))

    def test_selected_host_moves_its_unselected_t_branch(self):
        doc = connected_pair()
        doc.wires.append(Wire(id="branch", points=[[80, -60], [80, -130]]))
        moved = self.move(doc, device_ids=["R1", "R2"], wire_ids=["bridge"], dx=20, dy=40)
        self.assertEqual(moved.wires[1].points[0], [100, -20])
        self.assertEqual(moved.wires[1].points[-1], [80, -130])
        self.assertIn([100, -20], build_view(moved).junctions)

    def test_reject_accidental_contact_at_destination_and_locked_group(self):
        doc = connected_pair()
        doc.wires.append(Wire(id="other", points=[[80, -30], [80, -170]]))
        original = doc.canonical_json()
        with self.assertRaises(ValueError):
            self.move(doc, device_ids=["R1"], dx=80, dy=0)
        doc.devices[1].locked = True
        with self.assertRaisesRegex(ValueError, "锁定"):
            self.move(doc, device_ids=["R1", "R2"], dx=20, dy=40)
        doc.devices[1].locked = False
        self.assertEqual(doc.canonical_json(), original)

    def test_touching_pins_get_one_explicit_stretch_wire(self):
        doc = CircuitDoc(devices=[resistor("R1", 0), resistor("R2", 0, 60)])
        one = self.move(doc, device_ids=["R2"], dx=100, dy=0)
        self.assertEqual(len(one.wires), 1)
        self.assertEqual(one.wires[0].points, [[0, 30], [100, 30]])
        again = self.move(doc, device_ids=["R2"], dx=100, dy=0)
        self.assertEqual(again.canonical_json(), one.canonical_json())

    def test_wire_drag_preserves_stationary_tee_and_crossing(self):
        doc = CircuitDoc(wires=[Wire(id="host", points=[[0, 0], [200, 0]]),
                                Wire(id="branch", points=[[80, 0], [80, -120]]),
                                Wire(id="crossing", points=[[0, -70], [200, -70]])])
        out = self.move(doc, wire_ids=["branch"], dx=30, dy=20)
        self.assertEqual(out.wire("branch").points[0], [80, 0])
        self.assertEqual(out.wire("branch").points[-1], [110, -100])
        self.assertEqual(build_view(out).junctions, [[80, 0]])
        self.assertEqual({frozenset(n.wire_ids) for n in build_view(out).nets},
                         {frozenset(["host", "branch"]), frozenset(["crossing"])})

    def test_off_grid_block_pin_survives_drawing_and_moving(self):
        d = Device(id="x", type="BLOCK", name="X1", block_name="cell",
                   block_pins=[{"name": "A", "x": -55, "y": -12, "side": "left"}],
                   block_shapes=[{"k": "rect", "x": -35, "y": -25, "w": 70, "h": 50}])
        doc = apply_ops(CircuitDoc(devices=[d]), [{"op": "add_wire", "points": [[-55, -12], [-100, -12]]}], None).doc
        self.assertEqual(doc.wires[0].points[0], [-55, -12])
        out = self.move(doc, device_ids=["x"], dx=10, dy=40)
        self.assertEqual(out.wires[0].points[0], [-45, 28])
        self.assertEqual(build_view(out).nets[0].pins[0].pin, "A")

    def test_move_is_independent_of_wire_and_selection_order(self):
        doc = connected_pair()
        doc.wires += [Wire(id="tap", points=[[80, -60], [80, -160]]),
                      Wire(id="tail", points=[[80, -160], [20, -160]])]
        a = self.move(doc, device_ids=["R1", "R2"], dx=-30, dy=10)
        doc.wires.reverse()
        b = self.move(doc, device_ids=["R2", "R1"], dx=-30, dy=10)
        self.assertEqual({w.id: w.points for w in a.wires}, {w.id: w.points for w in b.wires})
