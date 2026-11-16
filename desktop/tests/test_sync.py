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

        self.assertEqual(self.window.proj_combo.currentData(), imported["project"]["id"])
        self.assertIn("new (v1)", self.window.windowTitle())
        self.assertIsNone(self.window.result)
        self.assertIsNone(self.window.run_id)
        self.assertEqual(self.window.wave_sel, set())

    def test_api_edit_refreshes_displayed_version(self):
        self.api.create_project(self.api.NewProject(name="editable"))
        self.window = self.MainWindow()
        self.api.circuit_apply(self.api.ApplyBody(
            base_version=0, ops=[{"op": "add_device", "type": "R", "name": "R1",
                                  "params": {"r": "1k"}}],
        ))
        self.window._watch_reviews()

        self.assertIn("editable (v1)", self.window.windowTitle())
        self.assertEqual(self.window.ver_label.text().strip(), "v1")
        self.assertEqual(self.window.canvas.doc.devices[0].name, "R1")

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
