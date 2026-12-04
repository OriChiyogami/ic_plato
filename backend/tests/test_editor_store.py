"""File and history invariants that must hold for both UI and AI edits."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from app.model import CircuitDoc, Device, Layout, Wire
from app.store import Store, VersionConflict


class EditorStoreTests(unittest.TestCase):
    def test_reopen_keeps_wire_on_old_mos_symbol_coordinate_unattached(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            project = store.require()
            doc = CircuitDoc(name=project.name, devices=[Device(id="m", type="NMOS", name="M1", layout=Layout())],
                             wires=[Wire(id="open", points=[[0, -40], [0, -80]])])
            store.commit(doc, author="test", summary="intentional gap", ops=[], project=project)
            reopened = Store(Path(tmp)).open(project.id)
            self.assertEqual(reopened.doc.canonical_json(), doc.canonical_json())

    def test_reading_duplicate_legacy_names_writes_no_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for pid in ('proj_a', 'proj_b'):
                path = root / pid
                path.mkdir()
                (path / 'project.json').write_text(json.dumps({'id': pid, 'name': 'old'}))
                (path / 'circuit.json').write_text(CircuitDoc(name='old').model_dump_json())

            def contents():
                return {f.relative_to(root): f.read_bytes() for f in root.rglob('*') if f.is_file()}

            before = contents()
            store = Store(root)
            for p in store.list():
                self.assertEqual(store.project_for(p['id']).active_worktree_id, 'main')
            self.assertEqual(contents(), before)
            store.open('proj_a').save_doc()
            self.assertTrue((root / 'proj_a/worktrees/main.json').exists())
            self.assertFalse((root / 'proj_b/worktrees').exists())

    def test_switch_allocates_a_project_revision_without_overwriting_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            proj = store.require()
            proj.checked_version = 0
            proj.checked_hash = proj.doc.electrical_hash()
            store.create_worktree(proj.id, 'draft')
            store.commit(proj.doc.model_copy(update={'notes': 'main edits'}),
                         author='human', summary='main edit', ops=[], project=proj)
            revisions = proj.path / 'revisions'
            existing = {f: f.read_bytes() for f in revisions.glob('*.json')}
            store.switch_worktree(proj.id, 'draft')
            self.assertEqual(proj.version, 2)
            self.assertEqual(proj.checked_version, 2)
            with self.assertRaises(VersionConflict):
                store.commit(proj.doc, author='ai', summary='stale', ops=[], project=proj, expected_version=0)
            store.commit(proj.doc.model_copy(update={'notes': 'draft edits'}),
                         author='human', summary='draft edit', ops=[], project=proj)
            store.switch_worktree(proj.id, 'main')
            self.assertEqual(proj.version, 4)
            self.assertEqual(proj.doc.notes, 'main edits')
            self.assertNotEqual(proj.checked_version, proj.version)
            self.assertEqual([r.version for r in proj.history], [0, 1, 2, 3, 4])
            self.assertEqual({f: f.read_bytes() for f in existing}, existing)

    def test_two_edits_from_same_version_have_one_winner(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            proj = store.require()
            start = Barrier(2)
            def commit(note):
                doc = proj.doc.model_copy(update={'notes': note})
                start.wait()
                try:
                    store.commit(doc, author='test', summary=note, ops=[], project=proj, expected_version=0)
                    return True
                except VersionConflict:
                    return False
            with ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(pool.map(commit, ('desktop', 'ai')), [True, False])
            self.assertEqual(proj.version, 1)
            self.assertEqual(CircuitDoc.model_validate_json(proj.circuit_file.read_bytes()), proj.doc)
            with self.assertRaises(VersionConflict):
                store.undo(project=proj, expected_version=0)
            self.assertEqual(proj.version, 1)
