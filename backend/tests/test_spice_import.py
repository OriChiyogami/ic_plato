"""Tests for hierarchical .subckt preservation, parallel MOS merging, and decluttered import."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.library import Library, LibraryRegistry
from app.spice_import import build_ops, flatten


class SpiceImportTests(unittest.TestCase):
    def _make_registry(self, tmp: Path) -> tuple[LibraryRegistry, Library]:
        lib_path = tmp / "cells.lib"
        lib_path.write_text(
            "\n".join([
                ".subckt inv a y vdd vss",
                "MP1 y a vdd vdd pch w=2u l=30n",
                "MN1 y a vss vss nch w=1u l=30n",
                ".ends inv",
                "",
                ".subckt top in out clk vdd vss",
                "X1 in n1 vdd vss inv",
                "X2 n1 out vdd vss inv",
                "MN_A out clk vss vss nch w=1u l=30n",
                "MN_B out clk vss vss nch w=1u l=30n",
                ".ends top",
            ]),
            encoding="utf-8",
        )
        lib = Library(
            id="lib_test_cells",
            name="test_cells",
            path=str(lib_path),
            kind="subckt",
            nature="user_model",
            subckts=[
                {"name": "inv", "ports": ["a", "y", "vdd", "vss"]},
                {"name": "top", "ports": ["in", "out", "clk", "vdd", "vss"]},
            ],
        )
        reg = LibraryRegistry(tmp)
        reg.libs[lib.id] = lib

        model_lib = Library(
            id="lib_test_models",
            name="test_models",
            path=str(lib_path),
            kind="model",
            nature="user_model",
            models=[
                {"name": "nch", "type": "nmos"},
                {"name": "pch", "type": "pmos"},
            ],
        )
        reg.libs[model_lib.id] = model_lib
        return reg, lib

    def test_preserve_subckt_as_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, lib = self._make_registry(Path(td))
            flat = flatten(reg, lib, "top", flatten_subckts=False, merge_parallel=True)
            blocks = [d for d in flat.devices if d.type == "BLOCK"]
            mos = [d for d in flat.devices if d.type == "NMOS"]
            self.assertEqual(len(blocks), 2)
            self.assertEqual(len(mos), 1)
            self.assertEqual(mos[0].params.get("m"), "2")
            self.assertIn(".subckt inv", blocks[0].block["subckt"])

            ops, _ = build_ops(flat, reg, lib, hide_bulk_wires=True, label_global_nets=True)
            add_blocks = [op for op in ops if op["op"] == "add_block"]
            self.assertEqual(len(add_blocks), 2)
            # clk should be labeled locally rather than creating a horizontal trunk at TRACK_Y0=300
            clk_labels = [op for op in ops if op["op"] == "add_label" and op["text"] == "clk"]
            self.assertGreaterEqual(len(clk_labels), 1)

    def test_flatten_and_merge_parallel_mos(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, lib = self._make_registry(Path(td))
            flat = flatten(reg, lib, "top", flatten_subckts=True, merge_parallel=True)
            self.assertEqual(len([d for d in flat.devices if d.type == "BLOCK"]), 0)
            merged_nmos = [d for d in flat.devices if d.name == "MN_A"]
            self.assertEqual(len(merged_nmos), 1)
            self.assertEqual(merged_nmos[0].params.get("m"), "2")


if __name__ == "__main__":
    unittest.main()
