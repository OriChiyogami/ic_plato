from __future__ import annotations

import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class DesktopSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env = patch.dict(os.environ, {
            "ICPLATO_HOME": cls.tmp.name,
            "ICPLATO_NO_HTTP": "1",
            "QT_QPA_PLATFORM": "offscreen",
        })
        cls.env.start()
        for module_name in ("app.main", "desktop.core", "desktop.app"):
            sys.modules.pop(module_name, None)
        from PySide6.QtWidgets import QApplication
        from desktop.app import MainWindow
        from app import main

        cls.qt = QApplication.instance() or QApplication([])
        cls.MainWindow = MainWindow
        cls.api = main

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def tearDown(self):
        window = getattr(self, "window", None)
        if window is not None:
            window.close()
            window.deleteLater()
            self.qt.processEvents()

    def import_deck(self, name, net):
        path = Path(self.tmp.name) / f"{name}.cir"
        path.write_text(f"{name}\nV1 {net} 0 1\n.end\n", encoding="utf-8")
        return self.api.import_netlist(self.api.ImportNetlistBody(
            path=str(path), project_name=name, base_version=0,
        ))

    def test_import_at_same_version_refreshes_project_canvas_and_selection(self):
        self.import_deck("old", "old_net")
        self.window = self.MainWindow()
        before = self.window.ws.view()
        self.window.result = {"electrical_hash": "old"}
        self.window.run_id = "old_run"
        self.window.wave_sel = {"v(old_net)"}

        imported = self.import_deck("new", "new_net")
        self.assertEqual(self.window.ws.version, 1)
        after = self.window.ws.view()
        self.assertIsNot(after, before)
        self.assertIn("new_net", {n.name for n in after.nets})
        self.window._watch_reviews()

        self.assertEqual(self.window.ws.project.id, imported["project"]["id"])
        self.assertEqual(self.window.project_button.text(), "new")
        self.assertIn("new", self.window.windowTitle())
        self.assertIsNone(self.window.result)
        self.assertIsNone(self.window.run_id)
        self.assertEqual(self.window.wave_sel, set())

    def test_legacy_double_click_and_shift_e_open_the_same_source(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from app.model import Device

        child = self.api.store.create("Navigation legacy source")
        parent = self.api.store.create("Navigation parent")
        dev = Device(id="navigation_block", name="X1", type="BLOCK", block_name="old_cell",
                     block_module="navigation_legacy", block_subckt=".subckt old_cell A\n.ends",
                     block_pins=[{"name": "A", "x": -50, "y": 0, "side": "left"}],
                     block_shapes=[{"k": "rect", "x": -30, "y": -25, "w": 60, "h": 50}])
        parent.doc.devices.append(dev)
        module = {"id": dev.block_module, "name": dev.block_name, "pins": dev.block_pins,
                  "source": {"project": child.name}}
        self.window = self.MainWindow()
        self.window.show()
        self.window.activateWindow()
        QTest.qWait(200)
        canvas = self.window.canvas
        with patch("app.modules.list_modules", return_value=[module]), patch.object(self.window, "_remember_recent"):
            QTest.mouseDClick(canvas, Qt.LeftButton, pos=canvas.to_screen(0, 0).toPoint())
            self.assertEqual(self.window.ws.project.id, child.id)
            self.window._return_to_parent()
            self.assertEqual(self.window.ws.project.id, parent.id)
            self.assertEqual(canvas.selected_by_kind("device"), {dev.id})
            QTest.keyClick(canvas, Qt.Key_E, Qt.ShiftModifier)
            self.assertEqual(self.window.ws.project.id, child.id)
        self.assertFalse((child.path / "netlist.cir").exists())

    def test_project_picker_expands_filters_and_opens_circuits(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from desktop.project_manager import ProjectManagerDialog

        c = self.api.store.catalog
        group = c.create_project("Project tree check")["id"]
        p = self.api.store.create("TXM Search Half Width Open Target", group_id=group)
        recent = self.api.store.create("TXM Search Recent", group_id=group)
        archived = self.api.store.create("TXM Search Archived", group_id=group)
        c.update_circuit(archived.id, archived=True)
        self.window = self.MainWindow()
        dlg = ProjectManagerDialog(self.window.ws, [recent.id, archived.id], None, None, self.window)
        item = dlg.tree.topLevelItem(0)
        self.assertEqual(item.data(0, Qt.UserRole), group)
        self.assertEqual(item.childCount(), 2)
        self.assertFalse(item.isExpanded())
        dlg._open()
        self.assertTrue(item.isExpanded())
        dlg._open()
        self.assertFalse(item.isExpanded())
        dlg.tabs.setCurrentIndex(1)
        self.assertEqual(dlg.tree.topLevelItemCount(), 1)
        self.assertEqual(dlg.tree.topLevelItem(0).childCount(), 1)
        self.assertEqual(dlg._selected_id(), recent.id)
        dlg.tabs.setCurrentIndex(2)
        self.assertEqual(dlg._selected_id(), archived.id)
        dlg.tabs.setCurrentIndex(0)
        dlg.search.setText("width search")
        self.assertEqual(dlg.tree.topLevelItemCount(), 1)
        self.assertEqual(dlg.tree.topLevelItem(0).childCount(), 1)
        self.assertTrue(dlg.tree.topLevelItem(0).isExpanded())
        QTest.keyClick(dlg.search, Qt.Key_Return)
        self.assertEqual(dlg.chosen, p.id)

    def test_bus_dialog_and_ai_dry_run_use_the_same_mapping(self):
        from desktop.bus_ui import BusDialog
        from app.model import CircuitDoc, Device, DeviceArray, Layout

        p = self.api.store.create("Preview two lanes")
        p.doc = CircuitDoc(devices=[Device(id=f"r{i}", name=f"R{i}", type="R", array_index=i,
                                           layout=Layout(x=120 * i), params={"r": "1k"}) for i in range(2)],
                           arrays=[DeviceArray(id="empty", name="Other array"),
                                   DeviceArray(id="ar", name="Lanes", device_ids=["r0", "r1"])])
        self.window = self.MainWindow()
        dlg = BusDialog(p.doc, ("array_id", "ar"), self.window)
        self.assertEqual(dlg.source.target.currentData(), ("array_id", "ar"))
        self.assertTrue(dlg.submit.isEnabled(), dlg.state.text())
        self.assertEqual(dlg.preview.topLevelItem(0).text(0), "DATA[1]")
        self.assertEqual(dlg.preview.topLevelItem(0).text(1), "R1.1")
        result = self.api.circuit_apply(self.api.ApplyBody(project_id=p.id, base_version=p.version,
                                                           dry_run=True, ops=[dlg.payload()]))
        self.assertEqual(result["summary"], ["DATA[1] · R1.1", "DATA[0] · R0.1"])
        self.assertEqual(p.doc.labels, [])
        dlg.bus.setText("DATA[7:0]")
        dlg._preview()
        self.assertFalse(dlg.submit.isEnabled())
        self.assertIn("位宽", dlg.state.text())

    def test_api_edit_refreshes_displayed_version(self):
        self.api.create_project(self.api.NewProject(name="editable"))
        self.window = self.MainWindow()
        self.api.circuit_apply(self.api.ApplyBody(
            base_version=0, ops=[{"op": "add_device", "type": "R", "name": "R1",
                                  "params": {"r": "1k"}}],
        ))
        self.window._watch_reviews()

        self.assertIn("editable", self.window.windowTitle())
        self.assertEqual(self.window.ver_label.text().strip(), "v1")
        self.assertEqual(self.window.canvas.doc.devices[0].name, "R1")

    def test_run_control_and_editor_stay_visible_at_laptop_width(self):
        from desktop.app import apply_theme
        apply_theme(self.qt)
        self.api.store.create("laptop-layout-" + "long-project-name-" * 4)
        self.window = self.MainWindow()
        self.window.resize(1280, 800)
        self.window.show()
        self.qt.processEvents()
        self.assertEqual(self.window.width(), 1280)
        self.assertTrue(self.window.run_btn.isVisible())
        self.assertGreaterEqual(self.window.canvas.width(), 640)

    def circuit_for_drag(self, name):
        from app.model import CircuitDoc, Device, Label, Layout, Wire
        project = self.api.store.create(name)
        doc = CircuitDoc(name=name, devices=[
            Device(id=id_, name=id_, type="R", layout=Layout(x=x, y=0), params={"r": "1k"})
            for id_, x in (("R1", 0), ("R2", 160))], wires=[
                Wire(id="w", points=[[0, -30], [0, -60], [160, -60], [160, -30]])],
            labels=[Label(id="out", text="OUT", x=70, y=-60)])
        self.api.store.commit(doc, author="human", summary="fixture", ops=[], project=project)
        self.window = self.MainWindow()
        self.window.resize(1400, 820)
        self.window.show()
        from PySide6.QtTest import QTest
        QTest.qWait(380)  # Let the initial fit run before fixing the gesture coordinates.
        canvas = self.window.canvas
        canvas._auto_fit = False
        canvas.k, canvas.ox, canvas.oy = 1., 140., 120.
        self.qt.processEvents()
        return project, canvas

    def test_mouse_group_preview_drop_undo_redo_and_reopen(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from app.store import Store
        project, canvas = self.circuit_for_drag("mouse-group")
        # Drag a real selection rectangle from the blank margin.
        start, end = [canvas.to_screen(*p).toPoint() for p in ((-35, -90), (230, 55))]
        QTest.mousePress(canvas, Qt.LeftButton, pos=start)
        QTest.mouseMove(canvas, end)
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=end)
        self.assertTrue({"R1", "R2", "w"} <= canvas.multi_selection)
        original = project.doc.canonical_json()
        before = project.version
        start, end = [canvas.to_screen(*p).toPoint() for p in ((0, 0), (40, 30))]
        QTest.mousePress(canvas, Qt.LeftButton, pos=start)
        QTest.mouseMove(canvas, end)
        self.assertEqual(project.version, before)
        self.assertEqual(project.doc.canonical_json(), original)
        self.assertEqual(canvas.doc.wires[0].points, [[40, 0], [40, -30], [200, -30], [200, 0]])
        preview = canvas.doc.canonical_json()
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=end)
        self.qt.processEvents()
        self.assertEqual(project.doc.canonical_json(), preview)
        self.assertEqual(project.version, before + 1)
        self.assertEqual([op['op'] for op in project.history[-1].ops], ['move_selection'])
        self.window.act_undo.trigger()
        self.assertEqual(project.doc.canonical_json(), original)
        self.window.act_redo.trigger()
        self.assertEqual(project.doc.canonical_json(), preview)
        self.assertEqual(Store(project.path.parent).open(project.id).doc.canonical_json(), preview)

    def test_select_double_click_wire_does_not_split_or_commit(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        project, canvas = self.circuit_for_drag("double-click-wire")
        original, version = project.doc.canonical_json(), project.version
        QTest.mouseDClick(canvas, Qt.LeftButton, pos=canvas.to_screen(95, -60).toPoint())
        self.qt.processEvents()
        self.assertEqual(canvas.selection, {"kind": "wire", "id": "w"})
        self.assertEqual(len(canvas._highlight_net().pins), 2)
        self.assertEqual(project.version, version)
        self.assertEqual(project.doc.canonical_json(), original)

    def test_selected_net_draws_edge_counts_even_without_a_visible_pin(self):
        from unittest.mock import Mock
        from app.connectivity import build_view
        from app.model import CircuitDoc, Device, Layout, Label
        from desktop.pin_labels import PinText
        from PySide6.QtCore import QRectF

        _, canvas = self.circuit_for_drag("remote-net")
        doc = CircuitDoc()
        for i, (x, y) in enumerate([(100, 100), (1600, 160), (1700, 180), (-1000, 200)]):
            doc.devices.append(Device(id=f"r{i}", name=f"R{i}", type="R", layout=Layout(x=x, y=y)))
            doc.labels.append(Label(id=f"l{i}", text="OUT", x=x, y=y - 30,
                                    anchor_device_id=f"r{i}", anchor_pin="1"))
        view = build_view(doc)
        canvas.set_override(doc, view)
        canvas.k, canvas.ox, canvas.oy = 1., 0., 0.
        canvas.set_highlight_net(view.pin_net["r0:1"])
        for ox, count in ((0., {"+1", "+2"}), (-300., {"+2"})):
            canvas.ox = ox
            painter = Mock()
            painter.fontMetrics().horizontalAdvance.return_value = 14
            canvas._draw_net_highlight(painter, PinText(QRectF(canvas.rect())))
            self.assertEqual({call.args[-1] for call in painter.drawText.call_args_list}, count)
            self.assertEqual(painter.drawPolygon.call_count, 2)
            self.assertEqual(painter.drawLine.call_count, 2)
            self.assertEqual(painter.drawEllipse.call_count, int(ox == 0.))

    def test_cleanup_menu_applies_once_and_undo_restores_wiring(self):
        from app.model import Wire
        from PySide6.QtGui import QAction

        project, _ = self.circuit_for_drag("cleanup-wiring")
        fixture = project.doc.model_copy(deep=True)
        fixture.wires += [Wire(id="free", points=[[400, 100], [450, 100]]),
                          Wire(id="tail", points=[[40, -60], [40, -100]])]
        self.api.store.commit(fixture, project=project, author="human", summary="fixture", ops=[])
        self.window.ws.invalidate()
        self.window.reload_all()
        version = project.version
        next(a for a in self.window.findChildren(QAction) if a.text() == "清理导线").trigger()
        self.qt.processEvents()
        self.assertEqual(project.version, version + 1)
        self.assertEqual([w.id for w in project.doc.wires], ["w"])
        self.window._undo()
        self.assertEqual(project.doc, fixture)

    def test_mirrored_rotated_port_text_and_anchored_net_labels_do_not_overlap(self):
        from itertools import combinations
        from app.model import CircuitDoc, Device, Label, Layout
        from desktop.pin_labels import PinText
        project, canvas = self.circuit_for_drag("port-text")
        doc = CircuitDoc(name=project.name, devices=[Device(
            id="mod", name="X1", type="BLOCK", layout=Layout(x=140, y=80, rot=90, mirror=True),
            block_name="test", block_subckt=".subckt test vdd clk rst\n.ends test",
            block_pins=[{"name": name, "x": -50, "y": y, "side": "left"}
                        for name, y in (("vdd", -34), ("clk", 0), ("rst", 34))],
            block_shapes=[{"k": "rect", "x": -38, "y": -50, "w": 76, "h": 100}])])
        for pin, xy in doc.devices[0].pin_positions().items():
            doc.labels.append(Label(id=pin, text=f"{pin.upper()}_SYS", x=xy[0], y=xy[1],
                                    anchor_device_id="mod", anchor_pin=pin))
        from app.connectivity import build_view
        canvas.set_override(doc, build_view(doc))
        canvas.k, canvas.ox, canvas.oy = 1.55, 80., 75.
        canvas.label_threshold = 0.62
        placed = []
        place = PinText.place

        def capture(self, *args, **kwargs):
            found = place(self, *args, **kwargs)
            if found:
                placed.append((kwargs.get("port", False), found[1]))
            return found

        with patch.object(PinText, "place", capture):
            canvas.grab()
        self.assertEqual(sum(port for port, _ in placed), 3)
        self.assertEqual(sum(not port for port, _ in placed), 3)
        self.assertTrue(all(not a.intersects(b) for (_, a), (_, b) in combinations(placed, 2)))
        self.assertEqual({lid for _, _, lid in canvas._net_text}, {"vdd", "clk", "rst"})

    def test_drag_assist_uses_the_same_nearby_position_at_release(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        project, c = self.circuit_for_drag("assisted-drag")
        start, end = [c.to_screen(*p).toPoint() for p in ((0, 0), (130, 0))]
        QTest.mousePress(c, Qt.LeftButton, pos=start)
        QTest.mouseMove(c, end)
        self.assertFalse(c._drag.error)
        layout = c.doc.device("R1").layout
        self.assertNotEqual((layout.x, layout.y), (130, 0))
        self.assertNotEqual((layout.x, layout.y), (0, 0))
        preview = c.doc.canonical_json()
        QTest.mouseRelease(c, Qt.LeftButton, pos=end)
        self.assertEqual(project.doc.canonical_json(), preview)

    def test_wire_keepout_preview_matches_exact_off_grid_commit(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from app.model import Device, Layout
        project, c = self.circuit_for_drag("route-preview")
        doc = project.doc.model_copy(deep=True)
        doc.wires.clear()
        doc.labels.clear()
        doc.devices = [
            Device(id="a", name="X1", type="BLOCK", layout=Layout(x=0, y=0),
                   block_pins=[{"name": "A", "side": "right", "x": 43, "y": 3}]),
            Device(id="b", name="X2", type="BLOCK", layout=Layout(x=240, y=0),
                   block_pins=[{"name": "B", "side": "left", "x": -43, "y": 3}]),
            Device(id="r", name="R1", type="R", params={"r": "1k"}, layout=Layout(x=120, y=0))]
        self.api.store.commit(doc, project=project, author="human", summary="fixture", ops=[])
        self.window.ws.invalidate()
        self.window.reload_all()
        c.set_tool({"kind": "wire"})
        a, b = (c.to_screen(*p).toPoint() for p in ((43, 3), (197, 3)))
        QTest.mouseClick(c, Qt.LeftButton, pos=a)
        QTest.mouseMove(c, b)
        preview = c._preview_wire_points()
        self.assertGreater(len(preview), 2)
        self.assertEqual(preview[0], [43, 3])
        self.assertEqual(preview[-1], [197, 3])
        QTest.mouseClick(c, Qt.LeftButton, pos=b)
        self.assertEqual(project.doc.wires[0].points, preview)

    def test_arrange_preview_commits_once_and_one_undo_restores_source(self):
        from desktop.arrange_ui import ArrangeDialog
        from PySide6.QtWidgets import QDialog
        project, _ = self.circuit_for_drag("arrange-preview")
        version, original = project.version, project.doc.canonical_json()
        preview = []

        def accept(dialog):
            dialog._job.result(timeout=4)
            dialog._finished()
            self.assertTrue(dialog.apply_button.isEnabled())
            self.assertTrue(dialog.preview.read_only)
            self.assertEqual(project.doc.canonical_json(), original)
            self.assertEqual(project.version, version)
            preview.append(dialog.preview.doc.canonical_json())
            dialog.accept()
            return QDialog.Accepted

        with patch.object(ArrangeDialog, "exec", accept):
            self.window._arrange_sheet()
        self.assertEqual(project.doc.canonical_json(), preview[0])
        self.assertEqual(project.version, version + 1)
        self.window._undo()
        self.assertEqual(project.doc.canonical_json(), original)

    def test_local_preview_keeps_selection_and_commits_exact_scope(self):
        from app.model import Device, Layout
        from desktop.arrange_ui import ArrangeDialog
        from PySide6.QtWidgets import QDialog
        project, canvas = self.circuit_for_drag("local-layout")
        doc = project.doc.model_copy(deep=True)
        doc.devices.append(Device(id="R3", name="R3", type="R", layout=Layout(x=1600), params={"r": "1k"}))
        self.api.store.commit(doc, author="human", summary="outside fixture", ops=[], project=project)
        version = project.version
        selected = {"R1", "R2"}
        canvas.select_many(selected | {"w"})

        def accept(dialog):
            dialog._job.result(timeout=5)
            dialog._finished()
            self.assertEqual(dialog.preview.fit_device_ids, selected)
            self.assertTrue(dialog.apply_button.isEnabled())
            self.assertEqual(project.version, version)
            self.assertEqual(dialog.preview.doc.device("R3"), doc.device("R3"))
            dialog.accept()
            return QDialog.Accepted

        with patch.object(ArrangeDialog, "exec", accept):
            self.window.act_arrange_selection.trigger()
        self.assertEqual(project.version, version + 1)
        self.assertEqual(project.history[-1].ops, [{"op": "arrange_sheet", "device_ids": sorted(selected)}])
        self.assertEqual(canvas.selected_by_kind("device"), selected)
        self.window._undo()
        self.assertEqual(project.doc, doc)

    def test_persistent_layout_lock_uses_the_same_mouse_and_rotation_paths(self):
        from app.connectivity import build_view
        from app.store import Store
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        project, canvas = self.circuit_for_drag("locked-layout")
        canvas.select_many({"R1", "R2"})
        self.window.act_lock_layout.trigger()
        self.qt.processEvents()
        self.assertEqual(len(project.doc.layout_groups), 1)
        self.assertEqual(Store(project.path.parent).open(project.id).doc.layout_groups, project.doc.layout_groups)
        version = project.version
        a, b = [canvas.to_screen(*p).toPoint() for p in ((160, 0), (180, 30))]
        canvas.set_selection(None)
        QTest.mousePress(canvas, Qt.LeftButton, pos=a)
        QTest.mouseMove(canvas, b)
        self.assertEqual(project.version, version)
        self.assertEqual(canvas.doc.device("R1").layout.x, 20)
        preview = canvas.doc.model_copy(deep=True)
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=b)
        self.qt.processEvents()
        self.assertEqual(project.doc, preview)
        self.assertEqual(project.version, version + 1)
        canvas.select_many({"R1", "R2"})
        self.window._rotate_selection()
        self.qt.processEvents()
        self.assertEqual([(d.layout.x, d.layout.y, d.layout.rot) for d in project.doc.devices],
                         [(20, 30, 90), (20, 190, 90)])
        view = build_view(project.doc)
        self.assertEqual(view.pin_island["R1:1"], view.pin_island["R2:1"])
        self.window.act_unlock_layout.trigger()
        self.assertFalse(project.doc.layout_groups)
        self.window._undo()
        self.assertEqual(len(project.doc.layout_groups), 1)

    def test_escape_tool_switch_invalid_drop_and_release_without_move_event(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        project, c = self.circuit_for_drag("cancel-gesture")
        start = c.to_screen(0, 0).toPoint()
        for key in (Qt.Key_Escape, Qt.Key_R):
            end = c.to_screen(30, 20).toPoint()
            QTest.mousePress(c, Qt.LeftButton, pos=start)
            QTest.mouseMove(c, end)
            QTest.keyClick(c, key)
            QTest.mouseRelease(c, Qt.LeftButton, pos=end)
            self.assertEqual(project.version, 1)
            self.assertIsNone(c._drag)
            self.window.tool_actions["select"].trigger()
        end = c.to_screen(160, 0).toPoint()
        QTest.mousePress(c, Qt.LeftButton, pos=start)
        QTest.mouseRelease(c, Qt.LeftButton, pos=end)
        self.assertEqual(project.version, 1)
        self.assertTrue(self.window.statusBar().currentMessage())
        end = c.to_screen(80, 30).toPoint()
        QTest.mousePress(c, Qt.LeftButton, pos=start)
        QTest.mouseRelease(c, Qt.LeftButton, pos=end)
        self.assertEqual(project.doc.device("R1").layout.x, 80)
        self.assertEqual(project.version, 2)

    def test_ai_preview_is_scoped_read_only_and_matches_commit(self):
        from fastapi.testclient import TestClient
        client = TestClient(self.api.app)
        project, c = self.circuit_for_drag("remote-move")
        other = self.api.store.create("remote-active")
        version = project.version
        scope = {"project_id": project.id, "base_version": version}
        geometry = {"device_id": "R1", "x": 80, "y": 20}
        original = project.doc.canonical_json()
        disk = project.circuit_file.read_bytes()
        preview = client.post("/api/circuit/preview-move", json={**scope, **geometry})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(project.circuit_file.read_bytes(), disk)
        self.assertEqual(project.version, version)
        applied = client.post("/api/circuit/apply", json={**scope, "ops": [{"op": "move_device", **geometry}]})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["payload"]["view"], preview.json())
        self.assertEqual(client.post("/api/circuit/preview-move", json={**scope, **geometry}).status_code, 409)
        self.assertEqual(client.post("/api/circuit/undo", json={**scope, "base_version": version+1}).status_code, 200)
        self.assertEqual(project.doc.canonical_json(), original)
        self.assertEqual(other.version, 0)
        self.assertIs(self.api.store.active, other)

    def test_external_edit_between_press_and_release_does_not_commit_gesture(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        project, c = self.circuit_for_drag("stale-drag")
        QTest.mousePress(c, Qt.LeftButton, pos=c.to_screen(0, 0).toPoint())
        end = c.to_screen(40, 30).toPoint()
        QTest.mouseMove(c, end)
        self.api.circuit_apply(self.api.ApplyBody(project_id=project.id, base_version=1,
            ops=[{"op": "update_device", "device_id": "R1", "params": {"r": "2k"}}]))
        QTest.mouseRelease(c, Qt.LeftButton, pos=end)
        self.assertEqual(project.version, 2)
        self.assertEqual(project.doc.device("R1").layout.x, 0)
        self.assertEqual(project.doc.device("R1").params["r"], "2k")

    def test_scoped_project_reads_and_review_leave_active_project_untouched(self):
        from fastapi.testclient import TestClient
        client = TestClient(self.api.app)
        target = self.api.store.create("review-target")
        other = self.api.store.create("review-other")
        scope = {"project_id": target.id}
        response = client.post("/api/circuit/apply", json={**scope, "base_version": 0, "author": "ai",
            "ops": [{"op": "add_device", "type": "R", "name": "Rscoped", "params": {"r": "1k"}}]})
        self.assertEqual(response.json()["status"], "pending_review")
        rid = response.json()["review_id"]
        self.assertEqual(client.get("/api/reviews", params=scope).json()["reviews"][0]["id"], rid)
        result = client.post(f"/api/reviews/{rid}", json={**scope, "approve": True}).json()
        self.assertEqual(result["payload"]["project"]["id"], target.id)
        self.assertEqual(client.get("/api/project", params=scope).json()["project"]["version"], 1)
        diff = client.get("/api/circuit/diff", params={**scope, "from_version": 0, "to_version": 1})
        self.assertEqual(diff.json()["devices"]["added"][0]["name"], "Rscoped")
        self.assertIn("Rscoped", client.get("/api/netlist", params=scope).json()["body"])
        client.put("/api/policy", json={**scope, "param": "review"}).raise_for_status()
        self.assertEqual(client.get("/api/policy", params=scope).json()["policy"]["param"], "review")
        self.assertEqual(other.policy["param"], "auto")
        self.assertIs(self.api.store.active, other)
        self.assertEqual(other.version, 0)

    def test_choose_saved_run_opens_selected_id(self):
        self.api.create_project(self.api.NewProject(name="results"))
        self.window = self.MainWindow()
        for run_id, finished in (("run_done", True), ("run_failed", False)):
            path = self.window.ws.project.runs_dir / run_id
            path.mkdir(parents=True)
            (path / "snapshot.json").write_text(json.dumps({
                "created": "2026-11-16T12:00:00+08:00", "analysis": "tran",
                "doc_version": 0, "electrical_hash": self.window.ws.doc.electrical_hash(),
            }), encoding="utf-8")
            if finished:
                (path / "result.json").write_text("{}", encoding="utf-8")

        def choose(_parent, _title, _prompt, items, _current, _editable):
            self.assertEqual(len(items), 2)
            self.assertTrue(any("失败" in label for label in items))
            return next(label for label in items if "run_done" in label), True

        with patch("PySide6.QtWidgets.QInputDialog.getItem", side_effect=choose), \
                patch.object(self.window, "_open_run") as opened:
            self.window._choose_run()
            opened.assert_called_once_with("run_done")


if __name__ == "__main__":
    unittest.main()
