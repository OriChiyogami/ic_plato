from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from app import main
from app.sim import SimManager
from app.spice_deck import parse_deck
from app.store import Project


class SimTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_timeout_matches_executor_and_saved_snapshot(self):
        for requested, expected in (({}, 300.0), ({"timeout_s": 1800}, 1800.0)):
            with self.subTest(requested=requested), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "source.cir"
                source.write_text("timeout test\nV1 a 0 1\nR1 a 0 1k\n.end\n", encoding="utf-8")
                registry = SimpleNamespace(libs={})
                doc = parse_deck(source, "timeout_test", registry).doc
                project = Project("timeout_test", "timeout_test", root, doc)
                store = SimpleNamespace(require=lambda: project)
                manager = SimManager(store, registry)
                execute = AsyncMock()
                with patch.object(main, "store", store), patch.object(main, "sim", manager), \
                        patch.object(manager, "execute", execute):
                    response = await main.ai_simulate(main.RunBody(**requested))
                    await asyncio.sleep(0)
                execute.assert_awaited_once_with(response["run_id"], timeout=expected)
                self.assertEqual(response["snapshot"]["execution_timeout_s"], expected)
                saved = json.loads((Path(response["dir"]) / "snapshot.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["execution_timeout_s"], expected)

    def test_invalid_request_timeouts_are_rejected(self):
        for value in (0, -1, 3601, float("inf"), float("nan"), None):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                main.RunBody(timeout_s=value)


if __name__ == "__main__":
    unittest.main()
