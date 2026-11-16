from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.connectivity import build_view
from app.model import CircuitDoc, Device, Layout, Wire


class JunctionTests(unittest.TestCase):
    def test_explicit_spice_connections_do_not_need_geometric_junctions(self):
        doc = CircuitDoc(devices=[
            Device(id=f"r{i}", type="R", name=f"R{i}", params={"r": "1k"},
                   layout=Layout(x=100 * i, y=0),
                   spice_nodes={"1": "out", "2": "0"})
            for i in range(3)
        ])
        view = build_view(doc)
        self.assertEqual(view.junctions, [])
        self.assertEqual({n.name: len(n.pins) for n in view.nets}, {"out": 3, "0": 3})

    def test_wired_t_junction_is_still_drawn(self):
        doc = CircuitDoc(wires=[
            Wire(id="horizontal", points=[[0, 0], [100, 0]]),
            Wire(id="vertical", points=[[50, 0], [50, 50]]),
        ])
        self.assertEqual(build_view(doc).junctions, [[50, 0]])


if __name__ == "__main__":
    unittest.main()
