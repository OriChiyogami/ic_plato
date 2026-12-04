import unittest
from hashlib import sha256
from itertools import combinations
from types import SimpleNamespace

from app.connectivity import build_view
from app.editor_analog import _groups
from app.editor_arrange import _bridge_routes, _choose_routes, _passive_routes, _routes, _supply_routes
from app.keepout import obstacles, path_clear, placement_rect, rect_overlap
from app.model import CircuitDoc, Device, DeviceArray, Label, Layout, Probe, Wire
from app.netlist import build_deck
from app.ops import apply_ops
from app.signal_names import signal_role
from app.symbols import transform_point


MODELS = {"pch28": {"type": "pmos"}, "nch28": {"type": "nmos"}}


def resistor(name, x, y=0, **fields):
    return Device(id=name, name=name, type="R", params={"r": "1k"},
                  layout=Layout(x=x, y=y), **fields)


def partition(view):
    return {n.spice_name: sorted((p.device_id, p.pin) for p in n.pins) for n in view.nets}


def label_pins(doc, dev, pins):
    for pin, text in pins.items():
        x, y = dev.pin_positions()[pin]
        doc.labels.append(Label(id=f"{dev.id}-{pin}", text=text, x=x, y=y, anchor_device_id=dev.id, anchor_pin=pin))


def mos_doc(rows):
    doc = CircuitDoc()
    for i, (name, kind, nodes) in enumerate(rows):
        d = Device(id=name, name=name, type=kind, layout=Layout(x=i*200, y=i%3*200, rot=90))
        doc.devices.append(d)
        label_pins(doc, d, dict(zip("DGSB", nodes.split())))
    return doc


class ArrangementTests(unittest.TestCase):
    def arrange(self, doc, **scope):
        registry = SimpleNamespace(find_model=lambda name: (None, MODELS[name]) if name in MODELS else None)
        return apply_ops(doc, [{"op": "arrange_sheet", **scope}], registry).doc

    def test_local_arrangement_keeps_external_tee_and_same_named_islands(self):
        doc = CircuitDoc(devices=[resistor("L", 80), resistor("R", 260),
                                  resistor("XA", 0, 300), resistor("XB", 360, 300),
                                  resistor("XC", 720, 300), resistor("XD", 980, 300)])
        doc.wires = [
            Wire(id="trunk", points=[[0, 270], [0, 180], [360, 180], [360, 270]]),
            Wire(id="local-l", points=[[80, 30], [80, 180]]),
            Wire(id="local-r", points=[[260, 30], [260, 180]]),
            Wire(id="other-island", points=[[720, 270], [720, 220], [980, 220], [980, 270]]),
            Wire(id="artwork", points=[[450, 460], [570, 460]]),
        ]
        doc.labels = [Label(id="external-tee", text="SIG", x=170, y=180),
                      Label(id="external-island", text="SIG", x=820, y=220)]
        doc.probes = [Probe(id="scope", target={"wire_id": "trunk", "x": 170, "y": 180}),
                      Probe(id="remote", kind="current", target={"device_id": "XD", "pin": "1"})]
        before = build_view(doc)
        out = self.arrange(doc, device_ids=["L", "R"])
        after = build_view(out)
        self.assertNotEqual([d.layout for d in doc.devices[:2]], [d.layout for d in out.devices[:2]])
        self.assertEqual(doc.devices[2:], out.devices[2:])
        for wid in ("trunk", "other-island", "artwork"):
            self.assertEqual(out.wire(wid), doc.wire(wid))
        self.assertEqual(out.labels[:2], doc.labels)
        self.assertEqual({k: out.probes[0].target[k] for k in doc.probes[0].target}, doc.probes[0].target)
        self.assertEqual(out.probes[1], doc.probes[1])
        self.assertEqual(partition(after), partition(before))
        self.assert_drawn(after, "L:2", "R:2", "XA:1", "XB:1")
        self.assert_drawn(after, "XC:1", "XD:1")
        self.assertNotEqual(after.pin_island["XA:1"], after.pin_island["XC:1"])

    def test_global_arrangement_packs_lock_as_one_unit(self):
        doc = CircuitDoc(devices=[resistor("A", 0), resistor("B", 160), resistor("fixed", -240, -320, locked=True)],
                         wires=[Wire(id="bridge", points=[[0, -30], [0, -60], [160, -60], [160, -30]])])
        doc = apply_ops(doc, [{"op": "lock_layout", "device_ids": ["A", "B"]}], None).doc
        label_pins(doc, doc.device("A"), {"2": "SIGNAL"})
        label_pins(doc, doc.device("fixed"), {"1": "SIGNAL"})
        out = self.arrange(doc)
        a, b = out.device("A").layout, out.device("B").layout
        self.assertNotEqual(a, doc.device("A").layout)
        self.assertEqual(out.device("fixed"), doc.device("fixed"))
        self.assertEqual((a.rot, b.rot), (90, 90))
        at = lambda p: transform_point(*p, a.x, a.y, a.rot, False)
        self.assertEqual((b.x, b.y), at((160, 0)))
        self.assertEqual(out.wire("bridge").points, [list(at(p)) for p in doc.wire("bridge").points])
        view = self.check_cmos_layout(doc, out)
        self.assert_drawn(view, "A:1", "B:1")
        self.assertEqual(out.layout_groups, doc.layout_groups)

    def test_local_inverter_uses_real_wires_even_when_supply_leaves_selection(self):
        doc = mos_doc([("P", "PMOS", "out in vdd vdd"), ("N", "NMOS", "out in vss vss")])
        ext = resistor("external", 500, 810)
        doc.devices.append(ext)
        label_pins(doc, ext, {"1": "vdd", "2": "out"})
        out = self.arrange(doc, device_ids=["P", "N"])
        view = self.check_cmos_layout(doc, out)
        self.assertEqual(out.device("external"), ext)
        self.assertLess(out.device("P").layout.y, out.device("N").layout.y)
        self.assert_drawn(view, "P:D", "N:D")
        self.assert_drawn(view, "P:G", "N:G")

    def test_local_tee_on_rebuilt_trunk_preserves_exterior_branch_and_probe_net(self):
        doc = self.arrange(mos_doc([("P", "PMOS", "out in vdd vdd"), ("N", "NMOS", "out in vss vss")]))
        x, y = doc.device("P").pin_positions()["D"]
        trunk = next(w for w in doc.wires if w.points[0] == [x, y])
        doc.devices.append(resistor("R3", x+390, y+70))
        branch = Wire(id="external", points=[[x, y+40], [x+390, y+40]])
        doc.wires.append(branch)
        doc.probes.append(Probe(id="scope", target={"wire_id": trunk.id, "x": x, "y": y+20}))
        doc.labels.append(Label(id="boundary", text="out", x=x+320, y=y+40))
        out = self.arrange(doc, device_ids=["P", "N"])
        view = self.check_cmos_layout(doc, out)
        self.assertEqual(out.wire(branch.id), branch)
        self.assertEqual(out.label("boundary"), doc.label("boundary"))
        self.assertEqual(len({w.id for w in out.wires}), len(out.wires))
        self.assert_drawn(view, "P:D", "N:D")
        target = out.probes[0].target
        measured = view.pin_net[f"{target['device_id']}:{target['pin']}"]
        self.assertEqual(measured, view.pin_net["R3:1"])

    def test_parallel_driver_banks_join_all_drains_without_joining_independent_gates(self):
        rows = [(f"{side}{pol}{i}", kind, f"drv{side} g{side}{pol}{i} {rail} {rail}")
                for side in "pn" for pol, kind, rail in (("p", "PMOS", "vdd"), ("n", "NMOS", "vss"))
                for i in range(4)]
        doc = mos_doc(rows)
        ids = [d.id for d in doc.devices[:8]]
        out = self.arrange(doc, device_ids=ids)
        view = self.check_cmos_layout(doc, out)
        self.assertEqual(doc.devices[8:], out.devices[8:])
        self.assert_drawn(view, *(f"{did}:D" for did in ids))
        self.assertEqual(len({view.pin_island[f"{did}:G"] for did in ids}), 8)
        self.assertLess(out.device("pp0").layout.y, out.device("pn0").layout.y)
        full = self.arrange(doc)
        placed = self.check_cmos_layout(doc, full)
        self.assert_drawn(placed, *(f"{d.id}:D" for d in doc.devices[8:]))
        self.assertEqual(self.arrange(full), full)

    def test_local_arrangement_does_not_unpack_or_move_partial_locked_group(self):
        doc = CircuitDoc(devices=[resistor("A", 0), resistor("B", 160), resistor("C", 160)])
        doc = apply_ops(doc, [{"op": "lock_layout", "device_ids": ["A", "B"]}], None).doc
        out = self.arrange(doc, device_ids=["B", "C"])
        self.assertEqual(out.devices[:2], doc.devices[:2])
        self.assertNotEqual(out.device("C").layout, doc.device("C").layout)

    def check_cmos_layout(self, before, after):
        view = build_view(after)
        self.assertEqual(partition(build_view(before)), partition(view))
        self.assertTrue(all(not rect_overlap(placement_rect(a), placement_rect(b))
                            for a, b in combinations(after.devices, 2)))
        self.assertFalse(any(d.code in {"wire_dangling_end", "wire_crosses_pin"} for d in view.diagnostics))
        blocked = obstacles(after)
        self.assertTrue(all(path_clear(w.points, blocked, 0) for w in after.wires))
        return view

    def assert_drawn(self, view, *pins):
        self.assertEqual(len({view.pin_island[p] for p in pins}), 1, pins)

    def test_cross_coupled_inverters_share_rails_and_draw_reciprocal_feedback(self):
        doc = mos_doc([("PL", "PMOS", "QA QB H H"), ("PR", "PMOS", "H QA QB H"),
                       ("NL", "NMOS", "L QB QA L"), ("NR", "NMOS", "QB QA L L")])
        out = self.arrange(doc)
        view = self.check_cmos_layout(doc, out)
        for kind in "PN":
            a, b = (out.device(kind + side).layout for side in "LR")
            self.assertEqual(a.y, b.y)
            self.assertNotEqual(a.x, b.x)
        self.assertLess(out.device("PL").layout.y, out.device("NL").layout.y)
        self.assert_drawn(view, "PL:S", "PR:D", "PL:B", "PR:B")
        self.assert_drawn(view, "NL:D", "NR:S", "NL:B", "NR:B")
        self.assert_drawn(view, "PL:D", "NL:S", "PR:G", "NR:G")
        self.assert_drawn(view, "PR:S", "NR:D", "PL:G", "NL:G")
        self.assertEqual(self.arrange(out), out)

    def test_same_polarity_cross_coupled_pair_puts_gates_inside(self):
        for kind in ("NMOS", "PMOS"):
            with self.subTest(kind=kind):
                doc = mos_doc([("M1", kind, "Q QB COMMON BODY"), ("M2", kind, "COMMON Q QB BODY")])
                out = self.arrange(doc)
                view = self.check_cmos_layout(doc, out)
                a, b = sorted(out.devices, key=lambda d: d.layout.x)
                self.assertEqual(a.layout.y, b.layout.y)
                self.assertLess(a.layout.x, a.pin_positions()["G"][0])
                self.assertGreater(b.layout.x, b.pin_positions()["G"][0])
                self.assert_drawn(view, "M1:S", "M2:D")
                self.assert_drawn(view, "M1:D", "M2:G")
                self.assert_drawn(view, "M2:S", "M1:G")

    def five_transistor_doc(self, kind):
        other = "PMOS" if kind == "NMOS" else "NMOS"
        return mos_doc([("M2", kind, "DIFF INP A IN_BULK"), ("M9", kind, "B INN DIFF IN_BULK"),
                        ("M3", other, "RLOAD A A RLOAD"), ("M1", other, "B A RLOAD RLOAD"),
                        ("M5", kind, "RTAIL BIAS DIFF RTAIL")])

    def test_five_transistor_mirror_differential_layout_in_both_polarities(self):
        for kind in ("NMOS", "PMOS"):
            with self.subTest(kind=kind):
                doc = self.five_transistor_doc(kind)
                out = self.arrange(doc)
                view = self.check_cmos_layout(doc, out)
                a, b, ref, load, tail = (out.device(name) for name in ("M2", "M9", "M3", "M1", "M5"))
                self.assertEqual(a.layout.y, b.layout.y)
                self.assertEqual(ref.layout.y, load.layout.y)
                self.assertEqual(a.pin_positions()["S"][0], ref.pin_positions()["S"][0])
                self.assertEqual(b.pin_positions()["D"][0], load.pin_positions()["D"][0])
                self.assertLess(a.layout.x, b.layout.x)
                self.assertAlmostEqual(tail.pin_positions()["S"][0], (a.layout.x + b.layout.x)/2)
                rows = (ref, a, tail) if kind == "NMOS" else (tail, a, ref)
                self.assertTrue(rows[0].layout.y < rows[1].layout.y < rows[2].layout.y)
                self.assert_drawn(view, "M2:D", "M9:S", "M5:S")
                self.assert_drawn(view, "M2:S", "M3:S", "M3:G", "M1:G")
                self.assert_drawn(view, "M9:D", "M1:D")
                self.assert_drawn(view, "M3:D", "M1:S", "M3:B", "M1:B")
                self.assertNotEqual(view.pin_island["M2:B"], view.pin_island["M2:D"])
                self.assertEqual(self.arrange(out), out)

    def test_five_transistor_template_does_not_claim_an_incomplete_mirror_or_a_fixed_member(self):
        doc = self.five_transistor_doc("NMOS")
        kinds = {d.id: d.type for d in doc.devices}
        view = build_view(doc)
        roles = {n.id: signal_role(n.name) for n in view.nets}
        self.assertEqual(len(list(_groups(view, kinds, kinds.keys(), roles))), 1)
        self.assertFalse(list(_groups(view, kinds, kinds.keys() - {"M5"}, roles)))
        next(label for label in doc.labels if label.id == "M1-G").text = "OTHER_BIAS"
        view = build_view(doc)
        roles = {n.id: signal_role(n.name) for n in view.nets}
        self.assertFalse(list(_groups(view, kinds, kinds.keys(), roles)))

    def test_paired_passives_align_with_mos_and_join_existing_local_rail(self):
        for kind in ("R", "C", "L"):
            with self.subTest(kind=kind):
                doc = self.five_transistor_doc("NMOS")
                for i, (name, branch) in enumerate((("ZA", "A"), ("ZB", "B"))):
                    dev = Device(id=name, name=name, type=kind, layout=Layout(x=1000, y=i*120, rot=90))
                    doc.devices.append(dev)
                    label_pins(doc, dev, {"1" if i else "2": "RLOAD", "2" if i else "1": branch})
                out = self.arrange(doc)
                view = self.check_cmos_layout(doc, out)
                a, b = (out.device(name).layout for name in ("ZA", "ZB"))
                center = out.device("M5").pin_positions()["S"][0]
                self.assertEqual(a.y, b.y)
                self.assertEqual(a.x + b.x, 2*center)
                self.assert_drawn(view, "ZA:1", "M2:S", "M3:G")
                self.assert_drawn(view, "ZB:2", "M9:D")
                self.assert_drawn(view, "ZA:2", "ZB:1", "M3:D", "M1:S")
                self.assertEqual(self.arrange(out), out)

    def test_single_passive_is_moved_out_of_scatter_and_connects_to_both_local_nets(self):
        doc = self.five_transistor_doc("NMOS")
        cap = Device(id="C1", name="C1", type="C", layout=Layout(x=1500, y=850, rot=90))
        doc.devices.append(cap)
        label_pins(doc, cap, {"1": "B", "2": "RLOAD"})
        out = self.arrange(doc)
        view = self.check_cmos_layout(doc, out)
        self.assert_drawn(view, "C1:1", "M9:D")
        self.assert_drawn(view, "C1:2", "M1:S")

    def test_parallel_ballast_branches_share_output_trunk(self):
        doc = mos_doc([(f"{kind}{i}", typ, f"feed{i} {gate}{i} tap{i} {rail}")
                       for i in range(4) for kind, typ, gate, rail in
                       (("P", "PMOS", "CKB", "VDD"), ("N", "NMOS", "CK", "VSS"))])
        for i in range(4):
            r = resistor(f"R{i}", 1000, i*100)
            doc.devices.append(r)
            label_pins(doc, r, {"1": f"tap{i}", "2": "OUT"} if i % 2 == 0 else
                       {"2": f"tap{i}", "1": "OUT"})
        out = self.arrange(doc)
        view = self.check_cmos_layout(doc, out)
        self.assert_drawn(view, *(f"R{i}:{2-i%2}" for i in range(4)))
        for i in range(4):
            self.assert_drawn(view, f"R{i}:{1+i%2}", f"P{i}:S", f"N{i}:S")
        self.assertEqual(len({out.device(f"R{i}").layout.y for i in range(4)}), 1)
        self.assertEqual(self.arrange(out), out)

    def test_series_resistor_bridges_both_signal_tracks(self):
        doc = mos_doc([(f"{s}{i}", kind, f"{b} CK{i}{bar} {a} {rail}")
                       for i, (a, b) in enumerate((("fa", "fb"), ("nrz_r", "a"), ("pam4_r", "a")))
                       for s, kind, bar, rail in (("P", "PMOS", "B", "VDD"), ("N", "NMOS", "", "VSS"))])
        for i, (name, a, b) in enumerate((('RFO', 'fb', 'OUT'), ('RNRZ', 'nrz_r', 'OUT'),
                                         ('RMAIN', 'a', 'OUT'), ('RPAM4', 'pam4_r', 'OUT'), ('RFI', 'a', 'fa'))):
            r = resistor(name, -600, 800+i*80)
            doc.devices.append(r)
            label_pins(doc, r, {"1": a, "2": b})
        out = self.arrange(doc)
        view = self.check_cmos_layout(doc, out)
        self.assert_drawn(view, "RFI:1", "RMAIN:1", "P1:D", "N1:D")
        self.assert_drawn(view, "RFI:2", "P0:S", "N0:S")

    def test_capacitor_ground_uses_supply_pin_not_nearer_mode_pin(self):
        cap = Device(id="C1", name="C1", type="C", layout=Layout(x=140, y=0))
        block = Device(id="X1", name="X1", type="BLOCK", layout=Layout(x=0, y=0), block_pins=[
            {"name": pin, "x": 60, "y": y, "side": "right"} for pin, y in (("NRZ", 30), ("VSS", 80))])
        doc = CircuitDoc(devices=[cap, block])
        label_pins(doc, cap, {"2": "VSS"})
        label_pins(doc, block, {"NRZ": "VSS", "VSS": "VSS"})
        before = build_view(doc)
        _passive_routes(doc, before, {cap.id}, set())
        after = build_view(doc)
        self.assertEqual(partition(before), partition(after))
        self.assert_drawn(after, "C1:2", "X1:VSS")
        self.assertNotEqual(after.pin_island["C1:2"], after.pin_island["X1:NRZ"])

        doc.wires.clear()
        doc.labels = [lb for lb in doc.labels if lb.anchor_pin != "VSS"]
        before = build_view(doc)
        _passive_routes(doc, before, {cap.id}, set())
        self.assertFalse(doc.wires, "An ordinary pin tied to ground is not a rail landing")

    def test_passive_avoids_an_accidental_tee_at_an_unconnected_crossing(self):
        def port(name, x, y, pin_y, pin="P"):
            return Device(id=name, name=name, type="BLOCK", layout=Layout(x=x, y=y),
                          block_pins=[{"name": pin, "x": 0, "y": pin_y,
                                       "side": "top" if pin_y < 0 else "bottom"}])

        cap = Device(id="C1", name="C1", type="C", layout=Layout(x=50, y=-170))
        devices = [cap, port("H1", 0, 40, -40, "VDD"), port("H2", 100, 40, -40, "VDD"),
                   port("X1", 50, -90, 40), port("X2", 50, 100, -40)]
        # Keep the crossing itself fixture-only: both wires are independent, with no joint at (50, 0).
        doc = CircuitDoc(devices=devices, wires=[Wire(id="rail", points=[[0, 0], [100, 0]]),
                                                Wire(id="cross", points=[[50, -50], [50, 60]])])
        for dev, pin, name in ((cap, "2", "VDD"), (devices[1], "VDD", "VDD"), (devices[3], "P", "OTHER")):
            label_pins(doc, dev, {pin: name})
        before = build_view(doc)
        _passive_routes(doc, before, {"C1"}, set())
        view = build_view(doc)
        self.assertEqual(partition(before), partition(view))
        self.assert_drawn(view, "C1:2", "H1:VDD", "H2:VDD")
        self.assertNotIn([50, 0], view.junctions)

    def test_nand_nor_follow_branch_topology_with_unnamed_rails(self):
        gates = [
            (["Y A H H", "H B Y H"], ["Y A M L", "L B M L"], "P", "N"),
            (["H A M H", "Y B M H"], ["Y A L L", "L B Y L"], "N", "P"),
        ]
        for p, n, parallel, series in gates:
            with self.subTest(parallel=parallel):
                doc = mos_doc([(kind + str(i), typ, nodes) for kind, typ, group in
                               (("P", "PMOS", p), ("N", "NMOS", n)) for i, nodes in enumerate(group)])
                out = self.arrange(doc)
                view = self.check_cmos_layout(doc, out)
                a, b = (out.device(parallel + str(i)).layout for i in range(2))
                c, d = (out.device(series + str(i)).layout for i in range(2))
                self.assertEqual(a.y, b.y)
                self.assertNotEqual(a.x, b.x)
                self.assertEqual(c.x, d.x)
                self.assertNotEqual(c.y, d.y)
                for name in ("Y", "M", "H" if parallel == "P" else "L"):
                    net = next(net for net in view.nets if net.name == name)
                    pins = [f"{p.device_id}:{p.pin}" for p in net.pins if p.pin in "DS"]
                    self.assert_drawn(view, *pins)
                # Reversed D/S order in the netlist must change the pose, not the pins.
                if series == "N":
                    pins, top, bottom = out.device("N1").pin_positions(), "S", "D"
                else:
                    pins, top, bottom = out.device("P0").pin_positions(), "D", "S"
                self.assertLess(pins[top][1], pins[bottom][1])

    def test_aoi22_draws_parallel_rows_in_series_and_two_pull_down_columns(self):
        doc = mos_doc([
            ("N0A", "NMOS", "Y A N0 VSS"), ("N0B", "NMOS", "N0 EN_A VSS VSS"),
            ("P00", "PMOS", "P A VDD VDD"), ("P01", "PMOS", "P EN_A VDD VDD"),
            ("N1A", "NMOS", "Y B N1 VSS"), ("N1B", "NMOS", "N1 EN_B VSS VSS"),
            ("P10", "PMOS", "Y B P VDD"), ("P11", "PMOS", "Y EN_B P VDD"),
        ])
        out = self.arrange(doc)
        view = self.check_cmos_layout(doc, out)
        poses = {d.id: d.layout for d in out.devices}
        self.assertEqual(poses["P00"].y, poses["P01"].y)
        self.assertEqual(poses["P10"].y, poses["P11"].y)
        self.assertLess(poses["P00"].y, poses["P10"].y)
        self.assertLess(poses["P10"].y, poses["N0A"].y)
        self.assertEqual(poses["N0A"].x, poses["N0B"].x)
        self.assertEqual(poses["N1A"].x, poses["N1B"].x)
        self.assertNotEqual(poses["N0A"].x, poses["N1A"].x)
        self.assert_drawn(view, "P00:D", "P01:D", "P10:S", "P11:S")
        self.assert_drawn(view, "P10:D", "P11:D", "N0A:D", "N1A:D")

    def xor_doc(self):
        doc = mos_doc([
            ("N0A", "NMOS", "Y A N0 VSS"), ("N0B", "NMOS", "N0 B VSS VSS"),
            ("N1A", "NMOS", "Y NA N1 VSS"), ("N1B", "NMOS", "N1 NB VSS VSS"),
            ("P0A", "PMOS", "Y A P0 VDD"), ("P0B", "PMOS", "P0 NB VDD VDD"),
            ("P1A", "PMOS", "Y NA P1 VDD"), ("P1B", "PMOS", "P1 B VDD VDD"),
        ])
        for i, (name, source, target) in enumerate((("XA", "A", "NA"), ("XB", "B", "NB"))):
            d = Device(id=name, name=name, type="BLOCK", block_name="inv", layout=Layout(x=-240, y=i*160),
                       block_pins=[{"name": p, "x": x, "y": y, "side": side} for p, x, y, side in (
                           ("Z", 50, -20, "right"), ("F", -50, 0, "left"),
                           ("H", 50, 0, "right"), ("L", 50, 20, "right"))],
                       block_subckt=".subckt inv Z F H L\nM1 Z F H H pch28\nM2 Z F L L nch28\n.ends inv")
            doc.devices.append(d)
            for pin, text in zip(("Z", "F", "H", "L"), (target, source, "VDD", "VSS")):
                x, y = d.pin_positions()[pin]
                doc.labels.append(Label(id=f"{name}-{pin}", text=text, x=x, y=y,
                                        anchor_device_id=name, anchor_pin=pin))
        return doc

    def test_xor_aligns_two_tristate_columns_and_connects_local_gates(self):
        doc = self.xor_doc()
        out = self.arrange(doc)
        view = self.check_cmos_layout(doc, out)
        for i in range(2):
            devices = [out.device(f"{kind}{i}{index}") for kind, index in (("P", "B"), ("P", "A"), ("N", "A"), ("N", "B"))]
            self.assertEqual(len({d.layout.x for d in devices}), 1)
            self.assertEqual([d.layout.y for d in devices], sorted(d.layout.y for d in devices))
            self.assert_drawn(view, f"P{i}A:G", f"N{i}A:G")
        self.assertNotEqual(out.device("P0A").layout.x, out.device("P1A").layout.x)
        self.assertEqual(out.device("XA").layout, doc.device("XA").layout)
        self.assert_drawn(view, "P0B:S", "P0B:B", "P1B:S", "P1B:B")
        self.assert_drawn(view, "N0B:S", "N0B:B", "N1B:S", "N1B:B")
        self.assert_drawn(view, "P0A:B", "P0B:B")
        self.assert_drawn(view, "N0A:B", "N0B:B")
        self.assert_drawn(view, "P0A:D", "P1A:D", "N0A:D", "N1A:D")
        self.assertEqual(self.arrange(out), out)

    def test_unverified_complement_does_not_trigger_shared_rails(self):
        doc = self.xor_doc()
        for name in ("XA", "XB"):
            doc.device(name).block_subckt = ".subckt inv Z F H L\nR1 F Z 1k\n.ends inv"
        view = self.check_cmos_layout(doc, self.arrange(doc))
        self.assertNotEqual(view.pin_island["P0B:S"], view.pin_island["P1B:S"])

    def test_tristate_inverter_follows_enable_inverter_and_keeps_local_body_tie(self):
        doc = mos_doc([
            ("P_DATA", "PMOS", "Y A MID_P MID_P"), ("P_ENABLE", "PMOS", "MID_P ENB VDD VDD"),
            ("N_DATA", "NMOS", "Y A MID_N BIAS"), ("N_ENABLE", "NMOS", "MID_N EN VSS VSS"),
            ("PI", "PMOS", "ENB EN VDD VDD"), ("NI", "NMOS", "ENB EN VSS VSS"),
        ])
        out = self.arrange(doc)
        view = self.check_cmos_layout(doc, out)
        column = [out.device(name).layout for name in ("P_ENABLE", "P_DATA", "N_DATA", "N_ENABLE")]
        self.assertEqual(len({layout.x for layout in column}), 1)
        self.assertEqual([layout.y for layout in column], sorted({layout.y for layout in column}))
        self.assert_drawn(view, "P_DATA:S", "P_DATA:B", "P_ENABLE:D")
        self.assert_drawn(view, "P_DATA:D", "N_DATA:D")
        self.assert_drawn(view, "P_DATA:G", "N_DATA:G")
        self.assertNotEqual(view.pin_island["N_DATA:B"], view.pin_island["N_ENABLE:B"])

    def test_dc_supply_identifies_arbitrary_rails_even_when_bulk_is_biased(self):
        doc = mos_doc([("P1", "PMOS", "Y A H BP"), ("P2", "PMOS", "Y B H BP"),
                       ("N1", "NMOS", "Y A M BN"), ("N2", "NMOS", "M B L BN")])
        supply = Device(id="V1", name="V1", type="V", source_expr="DC 1.0", layout=Layout(x=-300))
        doc.devices.append(supply)
        for pin, text in (("p", "H"), ("n", "L")):
            x, y = supply.pin_positions()[pin]
            doc.labels.append(Label(id=f"source-{pin}", text=text, x=x, y=y,
                                    anchor_device_id=supply.id, anchor_pin=pin))
        view = self.check_cmos_layout(doc, self.arrange(doc))
        self.assert_drawn(view, "P1:S", "P2:S")
        self.assert_drawn(view, "N1:S", "N2:D")
        self.assertNotEqual(view.pin_island["P1:B"], view.pin_island["P1:S"])

    def test_gate_net_uses_labels_when_route_crosses_three_tracks(self):
        a = Device(id="A", name="A", type="NMOS", layout=Layout(mirror=True))
        b = Device(id="B", name="B", type="PMOS", layout=Layout(x=250))
        wires = [Wire(id=str(x), points=[[x, -80], [x, 80]]) for x in (80, 120, 160)]
        pairs = [("G", ("A", "G"), ("B", "G"), 1)]
        self.assertTrue(_routes(CircuitDoc(devices=[a, b], wires=wires[:2]), pairs, set()))
        self.assertFalse(_routes(CircuitDoc(devices=[a, b], wires=wires), pairs, set()))

    def test_arranges_overlapping_locked_import_without_changing_deck(self):
        text = "arrange RC\nR1 in out 1k\nR2 out 0 1k\nR3 in 0 1k\n.ic v(out)=0.4\n.end\n"
        doc = CircuitDoc(raw_spice=text, raw_spice_sha256=sha256(text.encode()).hexdigest(),
                         spice_import={"complete": True}, devices=[
                             resistor("R1", 0, spice_nodes={"1": "in", "2": "out"}, locked=True),
                             resistor("R2", 0, spice_nodes={"1": "out", "2": "0"}, locked=True),
                             resistor("R3", 0, spice_nodes={"1": "in", "2": "0"}, locked=True)])
        before = doc.canonical_json()
        arranged = self.arrange(doc)
        self.assertEqual(doc.canonical_json(), before)
        self.assertEqual(partition(build_view(doc)), partition(build_view(arranged)))
        self.assertEqual(arranged.electrical_hash(), doc.electrical_hash())
        self.assertEqual(build_deck(arranged, None).text, text)
        self.assertTrue(arranged.wires)
        self.assertTrue(all(d.locked for d in arranged.devices))
        self.assertTrue(all(not rect_overlap(placement_rect(a), placement_rect(b))
                            for a, b in combinations(arranged.devices, 2)))
        with self.assertRaisesRegex(ValueError, "raw_spice_locked"):
            apply_ops(arranged, [{"op": "delete_wire", "wire_id": arranged.wires[0].id}], None)

    def test_shape_aware_layout_routes_local_signal_and_supply_but_labels_clock_and_bus(self):
        doc = CircuitDoc(devices=[resistor("R1", 0), resistor("R2", 10), resistor("R3", 10, 10),
            Device(id="X1", name="X1", type="BLOCK", layout=Layout(x=0, y=0, mirror=True), block_name="buf",
                   block_subckt=".subckt buf IN OUT VDD EN\n.ends buf",
                   block_pins=[{"name": name, "side": side, "x": x, "y": y} for name, side, x, y in (
                       ("IN", "left", -80, -80), ("OUT", "right", 80, -40),
                       ("VDD", "left", -80, 35), ("EN", "left", -80, 70))],
                   block_shapes=[{"k": "rect", "x": -60, "y": -100, "w": 120, "h": 200}])])
        signals = {"R1": {"1": "LOCAL", "2": "VDD"}, "R2": {"1": "LOCAL", "2": "CLK_SYS"},
                   "R3": {"1": "DATA[0]", "2": "CLK_SYS"}, "X1": {"VDD": "VDD", "IN": "DATA[0]"}}
        for d in doc.devices:
            for pin, text in signals[d.id].items():
                x, y = d.pin_positions()[pin]
                doc.labels.append(Label(id=f"{d.id}-{pin}", x=x, y=y, text=text,
                                        anchor_device_id=d.id, anchor_pin=pin))
        before = build_view(doc)
        after = self.arrange(doc)
        view = build_view(after)
        self.assertEqual(partition(before), partition(view))
        self.assertTrue(all(not rect_overlap(placement_rect(a), placement_rect(b))
                            for a, b in combinations(after.devices, 2)))
        wired = {n.name for n in view.nets if n.wire_ids}
        self.assertEqual(wired, {"LOCAL", "VDD"})
        self.assertEqual(after.device("X1").layout, doc.device("X1").layout)
        self.assertNotEqual(after.device("R1").layout, doc.device("R1").layout)
        self.assertEqual(self.arrange(doc).canonical_json(), after.canonical_json())

    def test_local_routes_are_selected_together_not_first_come_first_served(self):
        paths = [
            (40, "cross", "a", "b", [[0, 0], [40, 0]]),
            (60, "left", "c", "d", [[10, -30], [10, 30]]),
            (60, "right", "e", "f", [[30, -30], [30, 30]]),
        ]
        self.assertEqual(set(_choose_routes(paths)), {1, 2})

    def test_spreads_overlapping_regular_array_without_changing_member_order(self):
        members = [resistor(f"R{i}", 0, i*40, array_id="arr", array_index=i) for i in range(3)]
        doc = CircuitDoc(devices=members, arrays=[DeviceArray(id="arr", name="group", base_device_id="R0",
                         device_ids=[d.id for d in members])])
        arranged = self.arrange(doc)
        arr = arranged.arrays[0]
        self.assertEqual(arr.device_ids, [d.id for d in members])
        self.assertEqual(arr.rule.pitch_x, 0)
        self.assertGreater(arr.rule.pitch_y, 40)
        self.assertTrue(all(not rect_overlap(placement_rect(a), placement_rect(b))
                            for a, b in combinations(arranged.devices, 2)))
        self.assertEqual(partition(build_view(doc)), partition(build_view(arranged)))

    def test_expanding_an_array_does_not_move_a_clean_standalone_block(self):
        def block(name, y, **fields):
            return Device(id=name, name=name, type="BLOCK", layout=Layout(x=0, y=y),
                          block_shapes=[{"k": "rect", "x": -30, "y": -30, "w": 60, "h": 60}], **fields)

        members = [block(f"X{i}", 40*i, array_id="a", array_index=i) for i in range(3)]
        anchor = block("XFixed", 160)
        doc = CircuitDoc(devices=members + [anchor], arrays=[DeviceArray(
            id="a", name="blocks", base_device_id="X0", device_ids=[d.id for d in members])])
        out = self.arrange(doc)
        self.assertEqual(out.device(anchor.id).layout, anchor.layout)
        self.assertGreater(out.arrays[0].rule.pitch_y, 40)
        self.assertTrue(all(not rect_overlap(placement_rect(a), placement_rect(b))
                            for a, b in combinations(out.devices, 2)))

    def test_keeps_anonymous_nodes_and_wire_probe(self):
        doc = CircuitDoc(devices=[resistor("R1", 0, 120), resistor("R2", 160, 120)],
                         wires=[Wire(id="bridge", points=[[0, 90], [160, 90]])])
        old = build_view(doc)
        net = next(n for n in old.nets if n.wire_ids)
        doc.probes = [Probe(id="pr", label="sense", target={"net_id": net.id, "wire_id": "bridge", "x": 80, "y": 90})]
        out = self.arrange(doc)
        view = build_view(out)
        self.assertEqual(partition(old), partition(view))
        self.assertEqual(next(n for n in view.nets if n.id == out.probes[0].target["net_id"]).spice_name, net.spice_name)
        self.assertFalse(any(d.code == "wire_dangling_end" for d in view.diagnostics))

    def test_transfer_gate_routes_both_sides_even_with_crossed_source_drain_numbers(self):
        doc = mos_doc([("M7", "NMOS", "IN CK OUT VSS"), ("M2", "PMOS", "OUT CKB IN VDD")])
        out = self.arrange(doc)
        a, b = out.device("M2"), out.device("M7")
        p, n = a.pin_positions(), b.pin_positions()
        self.assertEqual(a.layout.x, b.layout.x)
        self.assertLess(p["G"][1], a.layout.y)
        self.assertLess(a.layout.y, b.layout.y)
        self.assertLess(b.layout.y, n["G"][1])
        self.assertEqual(p["S"][0], n["D"][0])
        self.assertEqual(p["D"][0], n["S"][0])
        self.assertLess(p["S"][0], a.layout.x)
        view = build_view(out)
        self.assertEqual(partition(view), partition(build_view(doc)))
        self.assertEqual({net.name for net in view.nets if net.wire_ids}, {"IN", "OUT"})
        self.assertEqual(view.pin_island["M2:S"], view.pin_island["M7:D"])
        self.assertEqual(view.pin_island["M2:D"], view.pin_island["M7:S"])

    def test_repeated_inverters_align_supply_ports_and_route_adjacent_stages(self):
        doc = mos_doc([("M9", "NMOS", "VSS IN N1 VSS"), ("M2", "PMOS", "OUT N1 VDD VDD"),
                       ("M8", "NMOS", "OUT N1 VSS VSS"), ("M4", "PMOS", "N1 IN VDD VDD")])
        out = self.arrange(doc)
        p1, n1, p2, n2 = [out.device(m).pin_positions() for m in ("M4", "M9", "M2", "M8")]
        self.assertEqual(p1["S"][1], p2["S"][1])
        self.assertEqual(n1["D"][1], n2["S"][1])
        self.assertLess(p1["S"][1], p1["D"][1])
        self.assertLess(n1["S"][1], n1["D"][1])
        self.assertLess(p1["D"][0], p2["G"][0])
        view = build_view(out)
        self.assertEqual(partition(view), partition(build_view(doc)))
        self.assertEqual(view.pin_island["M4:D"], view.pin_island["M2:G"])
        self.assertEqual(view.pin_island["M9:D"], view.pin_island["M9:B"])
        self.assertFalse(any(d.code in {"wire_dangling_end", "wire_crosses_pin"} for d in view.diagnostics))

    def test_inverter_rows_draw_local_supply_trunks_without_input_tied_to_ground(self):
        rows = [(f"{kind}{domain}{i}", typ, f"N{domain}{i} A{domain}{i} {rail}{domain} {rail}{domain}")
                for domain in (1, 2) for i in range(2)
                for kind, typ, rail in (("P", "PMOS", "VDD"), ("N", "NMOS", "VSS"))]
        doc = mos_doc(rows + [("PT", "PMOS", "NT VSS1 VDD1 VDD1"), ("NN", "NMOS", "NT VSS1 VSS2 VSS2")])
        selected = [d.id for d in doc.devices[:-2]]
        out = self.arrange(doc, device_ids=selected)
        view = self.check_cmos_layout(doc, out)
        self.assertEqual(out.devices[-2:], doc.devices[-2:])
        for domain in (1, 2):
            p = [out.device(f"P{domain}{i}") for i in range(2)]
            n = [out.device(f"N{domain}{i}") for i in range(2)]
            for row, sign in ((p, -1), (n, 1)):
                self.assert_drawn(view, *(f"{d.id}:{pin}" for d in row for pin in "SB"))
                island = view.pin_island[f"{row[0].id}:S"]
                y = [d.pin_positions()["S"][1] for d in row]
                self.assertTrue(any(a[1] == b[1] and a[0] != b[0] and all(sign*(a[1]-j) > 0 for j in y)
                                    for w in out.wires if view.wire_island[w.id] == island
                                    for a, b in zip(w.points, w.points[1:])))
        self.assertNotEqual(view.pin_island["PT:G"], view.pin_island["N10:S"])

    def test_feedback_stack_keeps_its_channel_tap_in_local_arrangement(self):
        # The outer gates read Q, and the switched tap returns to the inverter input X.
        doc = mos_doc([("PO", "PMOS", "Q X HIGH HIGH"), ("NO", "NMOS", "LOW X Q LOW"),
                       ("P1", "PMOS", "SENSE Q HIGH HIGH"), ("P2", "PMOS", "FB CK SENSE HIGH"),
                       ("N1", "NMOS", "LOW Q FB LOW"), ("N2", "NMOS", "X CKB FB LOW")])
        ids = ["P1", "P2", "N1", "N2"]
        out = self.arrange(doc, device_ids=ids)
        view = self.check_cmos_layout(doc, out)
        self.assertEqual(out.devices[:2], doc.devices[:2])
        p1, p2, n1, n2 = (out.device(did) for did in ids)
        self.assertEqual(p1.layout.x, p2.layout.x)
        self.assertEqual(p2.layout.x, n1.layout.x)
        self.assertTrue(p1.layout.y < p2.layout.y < n1.layout.y)
        self.assertEqual(n2.pin_positions()["D"][1], n2.pin_positions()["S"][1])
        self.assert_drawn(view, "P1:D", "P2:S")
        self.assert_drawn(view, "P2:D", "N1:S", "N2:S")
        self.assert_drawn(view, "P1:G", "N1:G")
        self.assert_drawn(view, "P1:S", "P1:B")
        self.assertNotEqual(view.pin_island["N2:B"], view.pin_island["N2:S"])
        self.assertNotEqual(view.pin_island["N2:D"], view.pin_island["PO:G"])
        self.assertEqual(self.arrange(out, device_ids=ids), out)

        locked = apply_ops(doc, [{"op": "lock_layout", "device_ids": ids[:2]}], None).doc
        fixed = self.arrange(locked, device_ids=ids)
        self.check_cmos_layout(locked, fixed)
        self.assertEqual(fixed.devices[2:4], locked.devices[2:4])

    def test_whole_sheet_closes_each_latch_loop_without_using_net_names(self):
        rows = []
        for prefix in ("A", "B"):
            for name, kind, nodes in (("PI", "PMOS", "x ck d hi"), ("NI", "NMOS", "d kb x lo"),
                                      ("PO", "PMOS", "q x hi hi"), ("NO", "NMOS", "lo x q lo"),
                                      ("P1", "PMOS", "mid q hi hi"), ("P2", "PMOS", "fb ck mid hi"),
                                      ("N1", "NMOS", "lo q fb lo"), ("N2", "NMOS", "x kb fb lo")):
                rows.append((prefix + name, kind, " ".join(prefix + v for v in nodes.split())))
        old = mos_doc(rows)
        out = self.arrange(old)
        view = self.check_cmos_layout(old, out)
        for prefix in ("A", "B"):
            legs = [out.device(prefix + k).layout for k in ("P1", "P2", "N1")]
            self.assertTrue(legs[0].x == legs[1].x == legs[2].x and legs[0].y < legs[1].y < legs[2].y)
            for pins in (("PO:D", "NO:S", "P1:G", "N1:G"), ("PI:D", "NI:S", "N2:D", "PO:G", "NO:G"),
                         ("P2:D", "N1:S", "N2:S")):
                self.assert_drawn(view, *(prefix + p for p in pins))
        self.assertEqual(self.arrange(out), out)

    def test_supply_trunk_yields_to_an_existing_signal_route(self):
        doc = CircuitDoc(devices=[resistor("R1", 0), resistor("R2", 200)])
        signal = Wire(id="signal", points=[[100, -180], [100, -80]])
        trunk = Wire(id="trunk", points=[[0, -140], [200, -140]])
        drops = [Wire(id=f"drop{x}", points=[[x, -30], [x, -140]]) for x in (0, 200)]
        doc.wires = [signal]
        _supply_routes(doc, [(trunk, drops)])
        self.assertEqual(doc.wires, [signal])
        doc.wires = []
        _supply_routes(doc, [(trunk, drops)])
        self.assert_drawn(build_view(doc), "R1:1", "R2:1")

    def test_next_round_can_branch_from_the_bridge_it_just_drew(self):
        doc = CircuitDoc(devices=[resistor("A", 0, -30), resistor("B", 200, -30), resistor("C", 100, 260)])
        doc.wires = [Wire(id="left", points=[[0, 0], [0, 80]]),
                     Wire(id="right", points=[[200, 0], [200, 80]])]
        for d, pin in zip(doc.devices, "221"):
            label_pins(doc, d, {pin: "sense"})
        before = build_view(doc)
        movable = {d.id for d in doc.devices}
        # Locally the two existing branches are protected, even though they share a label.
        _bridge_routes(doc, before, {"C"}, set(), local=True)
        self.assertEqual(len(doc.wires), 2)
        _bridge_routes(doc, before, movable, set(), rounds=1)
        self.assertEqual(len(doc.wires), 3)
        midway = doc.model_copy(deep=True)
        _bridge_routes(doc, before, movable, set())
        after = build_view(doc)
        self.assert_drawn(after, "A:2", "B:2", "C:1")
        self.assertEqual(len(doc.wires), 4)
        self.assertEqual(partition(after), partition(before))
        _bridge_routes(doc, before, movable, set())
        self.assertEqual(len(doc.wires), 4)
        # A fresh run does the same two rounds in one operation.
        midway.wires = midway.wires[:2]
        _bridge_routes(midway, before, movable, set())
        self.assertEqual(midway.wires, doc.wires)

    def test_aligned_pin_track_yields_to_obstacles_clocks_and_distant_pins(self):
        for text, dx, wall, expect in (("bias", 300, False, True), ("bias", 300, True, False),
                                       ("clk", 300, False, False), ("bias", 500, False, False)):
            with self.subTest(text=text, dx=dx, wall=wall):
                doc = CircuitDoc(devices=[resistor("A", 0), resistor("B", dx)])
                for d in doc.devices:
                    label_pins(doc, d, {"1": text})
                if wall:
                    doc.wires.append(Wire(id="wall", points=[[150, -90], [150, -20]]))
                before = build_view(doc)
                _bridge_routes(doc, before, {"A", "B"}, set())
                after = build_view(doc)
                self.assertEqual(after.pin_island["A:1"] == after.pin_island["B:1"], expect)
                self.assertEqual(partition(before), partition(after))

    def test_legible_blocks_stay_put_with_their_original_wire(self):
        def block(name, x, rot=0):
            return Device(id=name, name=name, type="BLOCK", layout=Layout(x=x, y=0, rot=rot, mirror=True),
                          block_pins=[{"name": "A", "x": -50, "y": 0, "side": "left"}],
                          block_shapes=[{"k": "rect", "x": -25, "y": -20, "w": 50, "h": 40}])

        a, b, c = block("X1", 0), block("X2", 350, 180), block("X3", 0, 90)
        doc = CircuitDoc(devices=[a, b, c], wires=[Wire(id="ab", points=[
            list(a.pin_positions()["A"]), list(b.pin_positions()["A"]),
        ])])
        out = self.arrange(doc)
        self.assertEqual(out.device("X1").layout, a.layout)
        self.assertEqual(out.device("X2").layout, b.layout)
        self.assertNotEqual(out.device("X3").layout, c.layout)
        self.assertEqual(out.device("X3").layout.rot, c.layout.rot)
        self.assertEqual(out.device("X3").layout.mirror, c.layout.mirror)
        self.assertEqual(out.wires, doc.wires)
        self.assertEqual(partition(build_view(out)), partition(build_view(doc)))
        self.assertTrue(all(not rect_overlap(placement_rect(x), placement_rect(y))
                            for x, y in combinations(out.devices, 2)))
        self.assertEqual(self.arrange(out), out)

    def test_does_not_guess_which_conflicting_net_to_split(self):
        doc = CircuitDoc(devices=[resistor("R1", 0), resistor("R2", 0)], labels=[
            Label(id="a", text="A", x=0, y=-30, anchor_device_id="R1", anchor_pin="1"),
            Label(id="b", text="B", x=0, y=-30, anchor_device_id="R2", anchor_pin="1")])
        with self.assertRaisesRegex(ValueError, "命名冲突"):
            self.arrange(doc)
