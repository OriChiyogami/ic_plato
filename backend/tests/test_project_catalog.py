from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.store import Store


class ProjectCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "projects"
        self.store = Store(self.root)
        self.catalog = self.store.catalog

    def children(self, group_id, *, archived=False):
        group = next((g for g in self.catalog.tree(include_archived=archived) if g["id"] == group_id), None)
        return [c["id"] for c in group["circuits"]] if group is not None else []

    def test_old_circuit_stays_readable_and_archive_is_independent_of_revisions(self):
        legacy = self.store.create("old test bench")
        old_files = {p: p.read_bytes() for p in legacy.path.rglob("*") if p.is_file()}
        self.assertIn(legacy.id, self.children("unfiled"))
        self.assertFalse(self.catalog.path.exists())
        group = self.catalog.create_project("SerDes")
        gid = group["id"]
        self.catalog.update_circuit(legacy.id, group_id=gid)
        top = self.store.create("top", group_id=gid)
        self.assertCountEqual(self.children(gid), [legacy.id, top.id])
        self.catalog.update_circuit(legacy.id, archived=True)
        self.catalog.update_project(gid, archived=True)
        self.assertEqual(self.children(gid), [])
        self.assertCountEqual(self.children(gid, archived=True), [legacy.id, top.id])
        self.assertEqual(self.store.project_for(legacy.id).version, legacy.version)
        self.assertEqual(self.store.open_latest().name, "untitled")

        self.store = Store(self.root)
        self.catalog = self.store.catalog
        self.catalog.update_project(gid, archived=False)
        self.assertEqual(self.children(gid), [top.id])
        self.catalog.update_circuit(legacy.id, archived=False)
        self.assertCountEqual(self.children(gid), [legacy.id, top.id])
        self.assertEqual({p: p.read_bytes() for p in old_files}, old_files)

    def test_group_delete_preserves_documents_and_single_delete_updates_the_catalog(self):
        gid = self.catalog.create_project("To be removed")["id"]
        leaf = self.store.create("retained", group_id=gid)
        self.catalog.update_circuit(leaf.id, archived=True)
        history = leaf.history_file.read_bytes()
        self.catalog.delete_project(gid)
        self.assertNotIn(gid, [p["id"] for p in self.catalog.tree(include_archived=True)])
        self.assertNotIn(leaf.id, self.children("unfiled"))
        self.assertIn(leaf.id, self.children("unfiled", archived=True))
        self.assertTrue(leaf.circuit_file.exists())
        self.assertEqual(leaf.history_file.read_bytes(), history)
        self.store.delete(leaf.id)
        self.assertFalse(leaf.path.exists())
        self.assertEqual(self.store.active.name, "untitled")
        self.assertNotIn(leaf.id, self.children("unfiled", archived=True))

    def test_adding_to_archived_project_is_rejected_without_creating_a_document(self):
        gid = self.catalog.create_project("Archived")["id"]
        self.catalog.update_project(gid, archived=True)
        before = self.store.list()
        with self.assertRaises(ValueError):
            self.store.create("draft", group_id=gid)
        self.assertEqual(self.store.list(), before)
        outside = self.root.parent / "outside"
        outside.mkdir()
        (outside / "project.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            self.store.delete("../outside")
        self.assertTrue(outside.is_dir())

    def test_http_catalog_and_legacy_circuit_scope_agree(self):
        from fastapi.testclient import TestClient
        from app import main

        with patch.object(main, "store", self.store):
            client = TestClient(main.app)
            route = "/api/workspace"
            group = client.post(f"{route}/projects", json={"name": "API project"})
            self.assertEqual(group.status_code, 200)
            gid = group.json()["project"]["id"]
            new = client.post("/api/projects", json={"name": "API circuit", "group_id": gid})
            self.assertEqual(new.status_code, 200)
            before = new.json()
            pid = before["project"]["id"]
            self.assertIn(pid, self.children(gid))
            self.assertEqual(client.patch(f"{route}/projects/{gid}", json={"archived": True}).status_code, 200)
            self.assertNotIn(gid, {p["id"] for p in client.get(f"{route}/tree").json()["projects"]})
            tree = client.get(f"{route}/tree", params={"include_archived": True}).json()["projects"]
            self.assertIn(pid, [c["id"] for p in tree if p["id"] == gid for c in p["circuits"]])
            saved = client.get("/api/project", params={"project_id": pid}).json()
            self.assertEqual(saved["project"]["version"], before["project"]["version"])
            self.assertEqual(saved["electrical_hash"], before["electrical_hash"])
            self.assertEqual(client.delete(f"{route}/projects/{gid}").status_code, 200)
            self.assertIn(pid, self.children("unfiled"))
