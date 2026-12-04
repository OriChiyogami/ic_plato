from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.connectivity import build_view
from app.netlist import build_deck
from app.ops import OpError, apply_ops
from app.sim import _write_deck
from app.spice_deck import DeckImportError, parse_deck


class FakeRegistry:
    libs = {}

    @staticmethod
    def find_model(name: str):
        if name.lower() == "nch28":
            return SimpleNamespace(id="lib_predictive28"), {"type": "nmos"}
        return None


class SpiceDeckTests(unittest.TestCase):
    def parse_text(self, text: str):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "input.cir"
            source.write_bytes(text.encode("utf-8"))
            result = parse_deck(source, "test_import", FakeRegistry())
            return result

    def test_write_deck_preserves_crlf_bytes(self):
        deck = "title\r\nV1 a 0 1\r\n.end\r\n"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "input.cir"
            _write_deck(target, deck)
            written = target.read_bytes()
        self.assertEqual(written, deck.encode("utf-8"))
        self.assertEqual(written.count(b"\r\n"), 3)

    def test_preserves_sources_control_hierarchy_and_mutual_coupling(self):
        deck = """TX test deck
VDD vdd 0 DC 1.2
VCLK clk 0 SIN(0.5 0.4 14G 2p 3 90)
VDATA data 0 PWL(0 0 1n 1
+ 2n 0 3n 1)
VRESET rst 0 PULSE(0 1 2n 10p 10p 1n 4n)
.subckt cell a b
R1 a mid 1k
L1 mid b 2n
L2 b 0 3n
K1 L1 L2 0.178
.ends
XU1 data out cell
XU2 clk out cell
.model nch28 nmos (level=1)
.options reltol=1e-5
.ic v(out)=0
.control
set wr_singlescale
save v(out)
tran 1p 4n 0
meas tran vmax MAX v(out)
wrdata sim.dat v(out)
.endc
.end
"""
        parsed = self.parse_text(deck)
        self.assertEqual(parsed.doc.raw_spice, deck)
        self.assertEqual(parsed.doc.raw_spice_sha256,
                         hashlib.sha256(deck.encode("utf-8")).hexdigest())
        self.assertEqual(parsed.x_instances, 2)
        self.assertEqual(parsed.mutual_couplings, 2)
        self.assertEqual(sum(d.type == "K" for d in parsed.doc.devices), 2)
        self.assertEqual(parsed.doc.sim.measures, ["meas tran vmax MAX v(out)"])
        self.assertEqual([v["expr"] for v in build_deck(parsed.doc, FakeRegistry()).vectors], ["v(out)"])
        for name, expression in {
            "VCLK": "SIN(0.5 0.4 14G 2p 3 90)",
            "VDATA": "PWL(0 0 1n 1 2n 0 3n 1)",
            "VRESET": "PULSE(0 1 2n 10p 10p 1n 4n)",
        }.items():
            device = next(d for d in parsed.doc.devices if d.name == name)
            self.assertEqual(device.source_expr, expression)
        bundle = build_deck(parsed.doc, FakeRegistry())
        self.assertTrue(bundle.valid, bundle.errors)
        self.assertEqual(bundle.text, deck)

    def test_raw_deck_carries_wrdata_vectors_to_simulation_bundle(self):
        deck = """test
VDD vdd 0 1.0
.model nch28 nmos (level=1)
MN out in 0 0 nch28 W=1u L=30n
.control
tran 1p 2n
wrdata sim.dat v(out) i(vdd) @mn[vds] @mn[id]
.endc
.end
"""
        parsed = self.parse_text(deck)
        vectors = build_deck(parsed.doc, FakeRegistry()).vectors
        self.assertEqual(
            [(v["expr"], v["kind"]) for v in vectors],
            [("v(out)", "voltage"), ("i(vdd)", "current"),
             ("@mn[vds]", "voltage"), ("@mn[id]", "current")],
        )

    def test_modified_raw_deck_fails_integrity_validation(self):
        parsed = self.parse_text("deck\nV1 in 0 DC 1\n.end\n")
        parsed.doc.raw_spice += "* changed\\n"
        bundle = build_deck(parsed.doc, FakeRegistry())
        self.assertFalse(bundle.valid)
        self.assertIn("原始 SPICE 网表完整性校验失败", bundle.errors)

    def test_utf8_bom_source_bytes_and_raw_deck_hash_are_distinct_and_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "input.cir"
            data = b"\\xef\\xbb\\xbfBOM title\\nV1 in 0 DC 1\\n.end\\n"
            source.write_bytes(data)
            parsed = parse_deck(source, "bom_import", FakeRegistry())
        self.assertEqual(parsed.source_sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(parsed.doc.raw_spice.encode("utf-8"), data)
        self.assertEqual(parsed.doc.raw_spice_sha256,
                         hashlib.sha256(parsed.doc.raw_spice.encode("utf-8")).hexdigest())
        self.assertTrue(build_deck(parsed.doc, FakeRegistry()).valid)

    def test_unsupported_control_command_reports_source_line(self):
        deck = "test\n.control\nunknowncmd foo\n.endc\n.end\n"
        with self.assertRaises(DeckImportError) as caught:
            self.parse_text(deck)
        diagnostic = caught.exception.diagnostics[0]
        self.assertEqual(diagnostic["line"], 3)
        self.assertEqual(diagnostic["statement"], "unknowncmd foo")
        self.assertIn(".control 命令", diagnostic["message"])

    def test_duplicate_expanded_device_name_is_not_silently_renamed(self):
        deck = """test
.subckt cell a b
R1 a b 1k
R1 b 0 2k
.ends
XU1 in out cell
.end
"""
        with self.assertRaises(DeckImportError) as caught:
            self.parse_text(deck)
        diagnostic = caught.exception.diagnostics[0]
        self.assertEqual(diagnostic["line"], 4)
        self.assertIn("器件名 'R1__XU1' 重复", diagnostic["message"])

    def test_imported_deck_rejects_all_followup_ops(self):
        imported = self.parse_text("test\nV1 in 0 PWL(0 0 1n 1)\n.end\n").doc
        with self.assertRaises(OpError) as caught:
            apply_ops(imported, [{"op": "import_raw_spice", "doc": imported.model_dump(mode="json")}], FakeRegistry())
        self.assertEqual(caught.exception.op, "raw_spice_locked")

    def test_device_array_syncs_parameters_and_keeps_electrical_devices(self):
        from app.model import CircuitDoc, Device, Layout

        doc = CircuitDoc(name="array_test", devices=[
            Device(id="dev_a", type="R", name="R1", params={"r": "1k"}, layout=Layout(x=0)),
            Device(id="dev_b", type="R", name="R2", params={"r": "1k"}, layout=Layout(x=100)),
        ])
        created = apply_ops(doc, [{"op": "create_array", "name": "res_bank",
                                   "device_ids": ["dev_a", "dev_b"], "collapsed": True}], FakeRegistry())
        aid = created.doc.arrays[0].id
        self.assertTrue(created.doc.arrays[0].collapsed)
        self.assertEqual(len(created.doc.devices), 2)
        updated = apply_ops(created.doc, [{"op": "update_device", "device_id": "dev_a",
                                           "params": {"r": "2k"}}], FakeRegistry())
        self.assertEqual([d.params["r"] for d in updated.doc.devices], ["2k", "2k"])
        batch = apply_ops(updated.doc, [{"op": "set_param_batch", "items":[
            {"device": "R2", "params": {"r": "3k"}}]}], FakeRegistry())
        self.assertEqual([d.params["r"] for d in batch.doc.devices], ["3k", "3k"])
        expanded = apply_ops(batch.doc, [{"op": "toggle_array", "array_id": aid,
                                          "collapsed": False}], FakeRegistry())
        self.assertFalse(expanded.doc.arrays[0].collapsed)
        ungrouped = apply_ops(expanded.doc, [{"op": "delete_array", "array_id": aid}], FakeRegistry())
        self.assertEqual(ungrouped.doc.arrays, [])
        self.assertEqual(len(ungrouped.doc.devices), 2)

    def test_array_requires_same_type_parameters_and_model(self):
        from app.model import CircuitDoc, Device, ModelRef

        doc = CircuitDoc(name="array_test", devices=[
            Device(id="dev_a", type="NMOS", name="M1", params={"w": "1u", "l": "30n"},
                   model=ModelRef(library_id="lib_a", model="nch_a")),
            Device(id="dev_b", type="NMOS", name="M2", params={"w": "1u", "l": "30n"},
                   model=ModelRef(library_id="lib_b", model="nch_b")),
        ])
        with self.assertRaises(OpError):
            apply_ops(doc, [{"op": "create_array", "name": "invalid",
                             "device_ids": ["dev_a", "dev_b"]}], FakeRegistry())

    def test_plain_device_electrical_hash_uses_stable_payload(self):
        from app.model import CircuitDoc, Device

        doc = CircuitDoc(name="hash_test", devices=[
            Device(id="dev_a", type="R", name="R1", params={"r": "1k"}),
        ])
        expected = {
            "devices": [{"id": "dev_a", "type": "R", "name": "R1",
                         "params": {"r": "1k"}, "model": None}],
            "wires": [], "labels": [], "raw_spice_sha256": "", "spice_import": None,
        }
        digest = hashlib.sha256(
            __import__("json").dumps(expected, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        self.assertEqual(doc.electrical_hash(), digest)

    def test_array_metadata_does_not_change_electrical_hash(self):
        from app.model import CircuitDoc, Device

        doc = CircuitDoc(name="array_test", devices=[
            Device(id="dev_a", type="R", name="R1", params={"r": "1k"}),
            Device(id="dev_b", type="R", name="R2", params={"r": "1k"}),
        ])
        before = doc.electrical_hash()
        grouped = apply_ops(doc, [{"op": "create_array", "name": "resistors",
                                   "device_ids": ["dev_a", "dev_b"], "collapsed": True}], FakeRegistry())
        toggled = apply_ops(grouped.doc, [{"op": "toggle_array", "array_id": grouped.doc.arrays[0].id,
                                           "collapsed": False}], FakeRegistry())
        self.assertEqual(before, grouped.doc.electrical_hash())
        self.assertEqual(before, toggled.doc.electrical_hash())

    def test_array_model_update_syncs_to_members(self):
        from app.model import CircuitDoc, Device, ModelRef

        doc = CircuitDoc(name="array_test", devices=[
            Device(id="dev_a", type="NMOS", name="M1", params={"w": "1u", "l": "30n"},
                   model=ModelRef(library_id="lib_predictive28", model="nch28")),
            Device(id="dev_b", type="NMOS", name="M2", params={"w": "1u", "l": "30n"},
                   model=ModelRef(library_id="lib_predictive28", model="nch28")),
        ])
        grouped = apply_ops(doc, [{"op": "create_array", "name": "nmos_pair",
                                   "device_ids": ["dev_a", "dev_b"]}], FakeRegistry())
        registry = SimpleNamespace(
            libs={"lib_predictive28": SimpleNamespace(name="predictive28", models=[{"name": "nch28"}])},
            entry=lambda _library_id, _model: None,
        )
        changed = apply_ops(grouped.doc, [{"op": "update_device", "device_id": "dev_a",
                                           "model": {"library_id": "lib_predictive28", "model": "nch28"}}], registry)
        self.assertIsNone(changed.doc.devices[0].model.entry_id)
        self.assertEqual(changed.doc.devices[1].model.model, "nch28")
        self.assertIsNone(changed.doc.devices[1].model.entry_id)

    def test_rule_array_generates_expr_parameters_and_rejects_member_override(self):
        from app.model import CircuitDoc, Device, Layout, ModelRef

        doc = CircuitDoc(name="array", devices=[
            Device(id="m0", type="NMOS", name="M1", params={"w": "1u", "l": "30n"},
                   model=ModelRef(library_id="lib_predictive28", model="nch28"),
                   layout=Layout(x=0, y=0)),
        ])
        registry = SimpleNamespace(
            libs={"lib_predictive28": SimpleNamespace(name="predictive28",
                                                      models=[{"name": "nch28"}])},
            entry=lambda _library_id, _model: None,
        )
        created = apply_ops(doc, [{
            "op": "create_array", "device_id": "m0", "count": 4, "pitch_x": 100,
            "param_exprs": {"w": "(1+i)*1u"},
        }], registry)
        values = [(d.name, d.params["w"], d.layout.x) for d in created.doc.devices]
        self.assertEqual(values, [("M1", "1u", 0.0), ("M1_1", "2u", 100.0),
                                  ("M1_2", "3u", 200.0), ("M1_3", "4u", 300.0)])
        with self.assertRaises(OpError) as caught:
            apply_ops(created.doc, [{
                "op": "update_device", "device_id": created.doc.devices[1].id,
                "params": {"w": "9u"},
            }], registry)
        self.assertIn("阵列表达式", caught.exception.message)

        grown = apply_ops(created.doc, [{
            "op": "update_array", "array_id": created.doc.arrays[0].id,
            "rule": {"count": 5, "param_exprs": {"w": "(2+i)*1u"}},
        }], registry)
        self.assertEqual([d.params["w"] for d in grown.doc.devices],
                         ["2u", "3u", "4u", "5u", "6u"])

    def test_bundle_splitter_keeps_members_as_independent_nets(self):
        from app.model import CircuitDoc

        ops = [{
            "op": "add_device", "type": "BUSTAP", "name": name,
            "params": {"bundle": "Q", "members": "Q[0], Q[1], Q[2]"},
            "layout": {"x": x, "y": 200},
        } for name, x in (("BN1", 0), ("BN2", 400))]
        doc = apply_ops(CircuitDoc(name="bundle"), ops, FakeRegistry()).doc
        view = build_view(doc)
        named = {n.name: sorted(p.device_name for p in n.pins)
                 for n in view.nets if n.name.startswith("Q[")}
        self.assertEqual(named, {"Q[0]": ["BN1", "BN2"],
                                 "Q[1]": ["BN1", "BN2"],
                                 "Q[2]": ["BN1", "BN2"]})
        self.assertFalse(any(d.level == "error" for d in view.diagnostics))

    def test_probes_drive_netlist_vectors(self):
        from app.model import CircuitDoc, Device, Layout, Probe

        doc = CircuitDoc(name="probe", devices=[
            Device(id="r1", type="R", name="R1", params={"r": "1k"}, layout=Layout(x=0, y=0)),
            Device(id="r2", type="R", name="R2", params={"r": "2k"}, layout=Layout(x=0, y=100)),
        ], wires=[], probes=[
            Probe(id="pv", kind="voltage", label="V(out)", target={"kind": "net", "net_id": ""}),
            Probe(id="pi", kind="current", label="I(R1)", target={
                "kind": "device", "device_id": "r1", "pin": "1"}),
        ])
        doc.wires.append(__import__("app.model", fromlist=["Wire"]).Wire(
            id="w1", points=[[0, 30], [0, 70]]))
        view = build_view(doc)
        net = next(n for n in view.nets if any(p.device_id == "r1" for p in n.pins))
        doc.probes[0].target["net_id"] = net.id
        deck = build_deck(doc, FakeRegistry())
        exprs = [v["expr"] for v in deck.vectors if not v.get("metric")]
        self.assertIn("v(" + net.spice_name + ")", exprs)
        self.assertIn("@r1[i]", exprs)
        self.assertNotIn("v(" + net.spice_name + ")", [
            v["expr"] for v in deck.vectors if v["expr"].startswith("v(") and
            v["expr"] != "v(" + net.spice_name + ")"])

    def test_custom_vectors_replace_default_netlist_vectors(self):
        from app.model import CircuitDoc, Device, Layout, SimSettings

        doc = CircuitDoc(name="vec", devices=[
            Device(id="r1", type="R", name="R1", params={"r": "1k"}, layout=Layout(x=0, y=0)),
        ])
        st = SimSettings(analysis="tran", extra_vectors=[
            {"expr": "v(out)", "label": "VOUT", "kind": "voltage"},
            {"expr": "@r1[i]", "label": "IR1", "kind": "current"},
        ])
        deck = build_deck(doc, FakeRegistry(), st)
        self.assertEqual([v["expr"] for v in deck.vectors], ["v(out)", "@r1[i]"])
        self.assertEqual([v["label"] for v in deck.vectors], ["VOUT", "IR1"])

    def test_array_offsets_and_detach_keep_final_value(self):
        from app.model import CircuitDoc, Device, Layout

        doc = CircuitDoc(name="array", devices=[
            Device(id="m0", type="NMOS", name="M1", params={"w": "1u", "l": "30n"},
                   layout=Layout(x=0, y=0)),
        ])
        doc = apply_ops(doc, [{
            "op": "create_array", "device_id": "m0", "count": 3,
            "param_exprs": {"w": "(1+i)*1u"},
        }], FakeRegistry()).doc
        doc = apply_ops(doc, [{
            "op": "update_device", "device_id": doc.devices[1].id,
            "array_offsets": {"w": "0.5u"},
        }], FakeRegistry()).doc
        self.assertEqual(doc.devices[1].params["w"], "2.5u")
        doc = apply_ops(doc, [{
            "op": "detach_array_member", "device_id": doc.devices[1].id,
            "renumber": False,
        }], FakeRegistry()).doc
        self.assertIsNone(doc.devices[1].array_index)
        self.assertEqual(doc.devices[1].params["w"], "2.5u")
        self.assertEqual(len(doc.arrays[0].device_ids), 2)

    def test_extended_analyses_lines(self):
        from app.model import SimSettings

        self.assertEqual(SimSettings(analysis="dc", dc_source="V1", dc_start="0",
                                     dc_stop="1.2", dc_step="0.01").analyses(),
                         ["dc V1 0 1.2 0.01"])
        self.assertEqual(SimSettings(analysis="noise", noise_output="v(out)",
                                     noise_input="V1", noise_points=1).analyses(),
                         ["noise v(out) V1 1"])
        self.assertEqual(SimSettings(analysis="xf", xf_output="v(out)",
                                     xf_input="V1").analyses(),
                         ["tf v(out) V1"])
        self.assertEqual(SimSettings(analysis="op", extra_analyses=["tran 1p 2n"]).analyses(),
                         ["op", "tran 1p 2n"])

    def test_project_writes_sim_setup_netlist_and_csv(self):
        from app.model import CircuitDoc, Device
        from app.sim import SimManager
        from app.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            proj = store.create("artifacts")
            proj.doc = CircuitDoc(name="artifacts", devices=[
                Device(id="r1", type="R", name="R1", params={"r": "1k"})])
            proj.save_doc()
            proj.write_netlist("test deck\n.end\n")
            self.assertTrue((proj.path / "netlist.cir").exists())
            self.assertTrue((proj.path / "sim.json").exists())
            result = {"mode": "real", "scale": [0, 1],
                      "series": [{"expr": "v(out)", "values": [0.0, 1.0]}]}
            csv_path = proj.write_result_csv("run_test", result)
            loaded = SimManager(store, FakeRegistry()).load_csv(csv_path)
            self.assertEqual(loaded["scale"], [0.0, 1.0])
            self.assertEqual(loaded["series"][0]["values"], [0.0, 1.0])

    def test_label_anchored_to_pin_follows_device(self):
        from app.model import CircuitDoc, Device, Layout

        doc = CircuitDoc(name="label", devices=[
            Device(id="r1", type="R", name="R1", params={"r": "1k"},
                   layout=Layout(x=0, y=0))])
        labeled = apply_ops(doc, [{
            "op": "add_label", "text": "OUT", "device_id": "r1", "pin": "2",
        }], FakeRegistry()).doc
        moved = apply_ops(labeled, [{
            "op": "move_device", "device_id": "r1", "x": 200, "y": 100,
        }], FakeRegistry()).doc
        pin = moved.device("r1").pin_positions()["2"]
        self.assertEqual(moved.labels[0].resolved_xy(moved), pin)
        self.assertEqual(moved.labels[0].anchor_pin, "2")

    def test_keepout_excludes_pins_and_routes_around_body(self):
        from app.keepout import inside_keepout, keepout_rect, obstacles, route_points, path_clear
        from app.model import CircuitDoc, Device, Layout

        gnd = Device(id="g", type="GND", name="G1", params={}, layout=Layout(x=0, y=0))
        res = Device(id="r", type="R", name="R1", params={"r": "1k"},
                     layout=Layout(x=150, y=0))
        self.assertFalse(inside_keepout(gnd, 0, 0))
        self.assertTrue(inside_keepout(gnd, 0, 18))
        doc = CircuitDoc(name="k", devices=[res])
        obs = obstacles(doc)
        self.assertEqual(keepout_rect(res), (143.0, -20.0, 157.0, 20.0))
        path = route_points([[0, 0], [300, 0]], obs, clearance=8)
        self.assertTrue(path_clear(path, obs, 4))
        self.assertNotIn([150.0, 0.0], path)

    def test_two_different_labels_on_one_net_are_an_error(self):
        from app.model import CircuitDoc, Device, Layout, Wire, Label
        from app.connectivity import build_view

        dev = Device(id="r", type="R", name="R1", params={"r": "1k"},
                     layout=Layout(x=0, y=0))
        doc = CircuitDoc(name="l", devices=[dev],
                         wires=[Wire(id="w", points=[[0, -30], [0, 30]])],
                         labels=[Label(id="l1", text="Q[7]", x=0, y=0),
                                 Label(id="l2", text="Q[8]", x=0, y=10)])
        view = build_view(doc)
        self.assertTrue(any(d.code == "conflicting_labels" and d.level == "error"
                            for d in view.diagnostics))

    def test_grouped_tap_width_mismatch_is_error(self):
        from app.model import CircuitDoc, Device, Layout, Wire
        from app.connectivity import build_view

        a = Device(id="a", type="BUSTAP", name="A",
                   params={"bundle": "Q", "left_groups": "Q[1:3]",
                           "right_groups": "Q[1:3]", "members": "Q[1], Q[2], Q[3]"},
                   layout=Layout(x=0, y=0))
        b = Device(id="b", type="BUSTAP", name="B",
                   params={"bundle": "P", "left_groups": "P[1:5]",
                           "right_groups": "P[1:5]", "members": ", ".join(f"P[{i}]" for i in range(1, 6))},
                   layout=Layout(x=200, y=0))
        # group pins: A.R0 (50,-12), B.L0 (-150,-24)
        view = build_view(CircuitDoc(name="g", devices=[a, b],
                                     wires=[Wire(id="w", points=[[50, -10], [150, -10]])]))
        self.assertTrue(any(d.code == "bundle_width_mismatch" and d.level == "error"
                            for d in view.diagnostics))

    def test_moving_device_detours_wire_around_other_keepout(self):
        from app.model import CircuitDoc, Device, Layout, Wire

        doc = CircuitDoc(name="route", devices=[
            Device(id="r1", type="R", name="R1", params={"r": "1k"}, layout=Layout(x=0, y=0)),
            Device(id="r2", type="R", name="R2", params={"r": "1k"}, layout=Layout(x=300, y=0)),
            Device(id="r3", type="R", name="R3", params={"r": "1k"}, layout=Layout(x=150, y=30)),
        ], wires=[Wire(id="w", points=[[0, 30], [300, 30], [300, -30]])])
        moved = apply_ops(doc, [{"op": "move_device", "device_id": "r2",
                                 "x": 300, "y": 60}], FakeRegistry()).doc
        pts = moved.wires[0].points
        self.assertEqual(pts[-1], [300.0, 30.0])
        self.assertTrue(any(abs(p[1] - 0.0) < 1e-6 for p in pts[:-1]),
                        "导线应绕到 R3 下方，而不是穿过 R3")

    def test_bustap_count_change_expands_members_and_mismatch_is_error(self):
        from app.connectivity import build_view
        from app.model import CircuitDoc, Device, Layout, Wire

        b1 = Device(id="b1", type="BUSTAP", name="B1",
                    params={"bundle": "Q", "members": "Q[0], Q[1], Q[2], Q[3]"},
                    layout=Layout(x=0, y=0))
        doc = CircuitDoc(name="b", devices=[b1])
        doc = apply_ops(doc, [{"op": "update_device", "device_id": "b1",
                               "params": {"count": "10"}}], FakeRegistry()).doc
        self.assertEqual(len(doc.device("b1").bundle_members), 10)
        b2 = Device(id="b2", type="BUSTAP", name="B2",
                    params={"bundle": "P", "members": ", ".join(f"P[{i}]" for i in range(4))},
                    layout=Layout(x=200, y=0))
        view = build_view(CircuitDoc(name="b", devices=[doc.device("b1"), b2],
                                     wires=[Wire(id="w", points=[[50, 0], [250, 0]])]))
        self.assertTrue(any(d.code == "bundle_width_mismatch" and d.level == "error"
                            for d in view.diagnostics))

    def test_paste_selection_clones_devices_and_wires(self):
        from app.model import CircuitDoc, Device, Layout, Wire

        dev = Device(id="r1", type="R", name="R1", params={"r": "1k"},
                     layout=Layout(x=0, y=0))
        wire = Wire(id="w1", points=[[0, -30], [0, 30]])
        doc = CircuitDoc(name="c", devices=[dev], wires=[wire])
        doc = apply_ops(doc, [{
            "op": "paste_selection", "dx": 100, "dy": 50,
            "devices": [dev.model_dump(mode="json")],
            "wires": [wire.model_dump(mode="json")],
        }], FakeRegistry()).doc
        self.assertEqual(doc.devices[-1].name, "R1_copy")
        self.assertEqual(doc.devices[-1].layout.x, 100.0)
        self.assertEqual(doc.wires[-1].points[0], [100.0, 20.0])

    def test_moving_ground_leaves_one_grid_gap_disconnected(self):
        from app.model import CircuitDoc, Device, Layout, Wire

        doc = CircuitDoc(name="gnd", devices=[
            Device(id="g", type="GND", name="GND2", params={}, layout=Layout(x=200, y=220)),
        ], wires=[Wire(id="w", points=[[0, 50], [200, 50], [200, 210]])])
        moved = apply_ops(doc, [{"op": "move_device", "device_id": "g",
                                 "x": 240, "y": 260}], FakeRegistry()).doc
        # The original endpoint is one full grid short of ground. Moving the
        # symbol must not quietly turn this floating wire into SPICE node 0.
        self.assertEqual(moved.wires[0].points, doc.wires[0].points)

    def test_moving_mos_slides_t_junctions_and_keeps_branches_straight(self):
        from app.model import CircuitDoc, Device, Layout

        doc = CircuitDoc(name="move", devices=[
            Device(id="mp", type="PMOS", name="MP", params={"w": "2u", "l": "30n"},
                   layout=Layout(x=200, y=220)),
        ])
        for pts in ([[0, 50], [400, 50]], [[220, 50], [220, 180]],
                    [[240, 50], [240, 220]], [[220, 260], [220, 350]],
                    [[220, 350], [400, 350]]):
            doc = apply_ops(doc, [{"op": "add_wire", "points": pts}], FakeRegistry()).doc
        moved = apply_ops(doc, [{"op": "move_device", "device_id": "mp",
                                 "x": 180, "y": 260}], FakeRegistry()).doc
        wires = [w.points for w in moved.wires]
        # 顶部/右侧分支保持垂直，T 点随引脚滑到新 x
        self.assertIn([[200.0, 50.0], [200.0, 220.0]], wires)
        self.assertIn([[220.0, 50.0], [220.0, 260.0]], wires)
        # 底部 OUT 水平线共享的端点也一起滑过去，分支仍然垂直
        self.assertIn([[200.0, 300.0], [200.0, 350.0]], wires)
        self.assertIn([[200.0, 350.0], [400.0, 350.0]], wires)

    def test_add_block_can_load_module_from_library_by_id(self):
        from app import modules
        from app.model import CircuitDoc

        with tempfile.TemporaryDirectory() as tmp:
            old_dir = modules.MODULE_DIR
            modules.MODULE_DIR = Path(tmp) / "modules"
            try:
                mod = {
                    "id": "mod_test_driver", "name": "TEST_DRIVER",
                    "pins": [{"name": "DIN", "x": -60, "y": 0, "side": "left"},
                             {"name": "DOUT", "x": 60, "y": 0, "side": "right"}],
                    "shapes": [], "subckt": ".subckt TEST_DRIVER DIN DOUT\nR1 DIN DOUT 1k\n.ends",
                    "dependencies": [], "libs": [],
                }
                modules.save_module(mod)
                applied = apply_ops(CircuitDoc(name="top"), [{
                    "op": "add_block", "module_id": "mod_test_driver",
                    "name": "X1", "layout": {"x": 100, "y": 0},
                }], FakeRegistry())
                block = applied.doc.device_by_name("X1")
                self.assertIsNotNone(block)
                self.assertEqual(block.type, "BLOCK")
                self.assertEqual(block.block_module, "mod_test_driver")
                self.assertEqual([p["name"] for p in block.block_pins], ["DIN", "DOUT"])
            finally:
                modules.MODULE_DIR = old_dir

    def test_nested_module_packaging_and_netlist_definition_order(self):
        from app.model import CircuitDoc, Device
        from app.modules import package

        child = Device(
            id="child", type="BLOCK", name="Xchild", block_name="child",
            block_pins=[{"name": "a", "x": -60, "y": 0, "side": "left"},
                        {"name": "b", "x": 60, "y": 0, "side": "right"}],
            block_subckt=".subckt child a b\\nR1 a b 1k\\n.ends child",
        )
        doc = CircuitDoc(name="nested", devices=[child])
        view = __import__("app.connectivity", fromlist=["build_view"]).build_view(doc)
        module = package(doc, "parent", ["child"], [net.id for net in view.nets])
        self.assertEqual(len(module["dependencies"]), 1)
        self.assertIn("Xchild", module["subckt"])

        parent = Device(
            id="parent", type="BLOCK", name="Xparent", block_name=module["name"],
            block_pins=module["pins"], block_shapes=module["shapes"],
            block_subckt=module["subckt"], block_dependencies=module["dependencies"],
        )
        deck = build_deck(CircuitDoc(name="top", devices=[parent]), FakeRegistry())
        self.assertTrue(deck.valid, deck.errors)
        self.assertLess(deck.text.index(".subckt child"), deck.text.index(".subckt parent"))
        self.assertEqual(deck.text.count(".subckt child"), 1)
        self.assertEqual(deck.text.count(".subckt parent"), 1)


if __name__ == "__main__":
    unittest.main()
