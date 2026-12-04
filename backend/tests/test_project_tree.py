import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.model import Device
from app.project_tree import build_tree, resolve_block
from app.store import Store


class ProjectTreeTests(unittest.TestCase):
    def test_legacy_hint_and_validation_do_not_save_or_change_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp))
            child = store.create("TXM old source")
            child.doc.notes = "unfinished"
            root = store.create("Top")
            root.doc.devices = [Device(id=f"x{i}", name=f"X{i}", type="BLOCK",
                                       block_module="legacy", block_name="old_cell",
                                       block_subckt=".subckt old_cell A\n.ends") for i in range(2)]
            files = {p: p.read_bytes() for p in Path(temp).rglob("*") if p.is_file()}
            modules = [{"id": "legacy", "name": "old_cell", "source": {"project": "TXM old source"}}]
            with patch("app.project_tree.list_modules", return_value=modules):
                tree = build_tree(store, root.id, check=lambda doc: ["missing model"] if doc.notes else [])
            node = tree["root"]
            self.assertEqual(node["status"], "valid")
            linked, = node["children"]
            self.assertEqual(linked["project_id"], child.id)
            self.assertEqual(linked["instances"], ["X0", "X1"])
            self.assertEqual(linked["errors"], ["missing model"])
            self.assertFalse(linked["checked"])
            self.assertIs(store.active, root)
            self.assertEqual(files, {p: p.read_bytes() for p in Path(temp).rglob("*") if p.is_file()})

    def test_reads_recorded_worktree_without_switching_it(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp))
            child = store.create("Cell")
            branch = store.create_worktree(child.id, "packaged")
            root = store.create("Top")
            root.doc.devices.append(Device(id="x", name="X1", type="BLOCK", block_name="cell",
                                           block_source_project_id=child.id, block_source_worktree_id=branch["id"]))
            with patch("app.project_tree.list_modules", return_value=[]):
                tree = build_tree(store, root.id)
            node, = tree["root"]["children"]
            self.assertEqual(node["worktree_name"], "packaged")
            self.assertEqual(child.active_worktree_id, "main")
            self.assertIs(store.active, root)

    def test_ambiguous_legacy_name_is_not_guessed(self):
        d = Device(id="x", type="BLOCK", name="X", block_module="mod", block_subckt=".subckt cell")
        projects = [{"name": "old", "id": "a"}, {"name": "OLD", "id": "b"}]
        modules = [{"id": "mod", "source": {"project": "old"}}]
        self.assertIsNone(resolve_block(d, projects, modules)["project_id"])
        self.assertTrue(resolve_block(d, projects, modules)["has_definition"])
        d.block_source_project_id = "b"
        self.assertEqual(resolve_block(d, projects, modules)["project_id"], "b")
