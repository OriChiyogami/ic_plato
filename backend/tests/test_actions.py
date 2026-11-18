from __future__ import annotations

import unittest

from app.actions import catalog


class ActionCatalogTests(unittest.TestCase):
    def test_all_actions_are_discoverable_and_unique(self):
        data = catalog()
        ids = [a["id"] for a in data["actions"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(data["count"], 45)
        for a in data["actions"]:
            self.assertTrue(a.get("id"))
            self.assertIn(a.get("permission"), {
                "read", "write", "topology", "ui", "global-admin"})
            self.assertIn("requires", a)
            self.assertIn("example", a)

    def test_global_trust_is_global_admin(self):
        a = next(x for x in catalog()["actions"] if x["id"] == "ai.trust")
        self.assertEqual(a["permission"], "global-admin")
        self.assertTrue(a["path"].endswith("/api/ai/trust"))

    def test_ui_command_is_marked_desktop_only(self):
        a = next(x for x in catalog()["actions"] if x["id"] == "ui.command")
        self.assertEqual(a["transport"], "ui")
        self.assertIn("desktop", a["requires"])
