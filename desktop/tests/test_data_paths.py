from __future__ import annotations

import os
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from desktop.display import labels_visible, segment_rect_interval
from desktop.data_paths import resolve_data_root
from tools.make_shortcut import build_lnk


class DataPathTests(unittest.TestCase):
    def test_source_build_uses_project_root(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_data_root(), Path(__file__).resolve().parents[2])

    def test_frozen_shortcut_build_discovers_source_data_root(self):
        repo = Path(__file__).resolve().parents[2]
        exe_dir = repo / "dist_win" / "ic_plato"
        with patch.dict(os.environ, {}, clear=True), patch.object(sys, "frozen", True,
                                                                  create=True):
            self.assertEqual(resolve_data_root(exe_dir), repo)

    def test_explicit_home_override_wins(self):
        custom = Path(__file__).resolve().parent / "custom-home"
        with patch.dict(os.environ, {"ICPLATO_HOME": str(custom)}):
            self.assertEqual(resolve_data_root(), custom.resolve())

    def test_labels_hide_below_scale_threshold(self):
        self.assertFalse(labels_visible(0.61, 0.62))
        self.assertTrue(labels_visible(0.62, 0.62))
        self.assertTrue(labels_visible(1.0, 0.62))

    def test_collapsed_array_clips_member_internal_wires(self):
        inside = (0.0, 0.0, 100.0, 100.0)
        segment = segment_rect_interval([-20, 50], [120, 50], inside)
        self.assertAlmostEqual(segment[0], 20 / 140)
        self.assertAlmostEqual(segment[1], 120 / 140)
        self.assertIsNone(segment_rect_interval([-20, -10], [-10, -20], inside))
        self.assertFalse(labels_visible(0.61, 0.62))
        self.assertTrue(labels_visible(0.62, 0.62))

    def test_shortcut_uses_standard_link_info_without_fragile_idlist(self):
        target = Path("D:/ic_plato/dist_win/ic_plato/ic_plato.exe")
        data = build_lnk(target, target.parent, target, "ic_plato")
        header_size = struct.unpack_from("<I", data, 0)[0]
        flags = struct.unpack_from("<I", data, 20)[0]
        self.assertEqual(header_size, 0x4C)
        self.assertEqual(flags & 0x01, 0)
        self.assertTrue(flags & 0x02)

        link_info_offset = header_size
        (link_info_size, header_size, flags, volume_offset, local_path_offset, _,
         suffix_offset, local_path_unicode_offset, suffix_unicode_offset) = struct.unpack_from(
            "<IIIIIIIII", data, link_info_offset)
        self.assertEqual(header_size, 0x24)
        self.assertEqual(flags & 0x01, 0x01)
        self.assertEqual(link_info_size, len(data[link_info_offset:link_info_offset + link_info_size]))

        def read_cstring(offset: int) -> str:
            start = link_info_offset + offset
            end = data.index(b"\x00", start)
            return data[start:end].decode("mbcs" if os.name == "nt" else "ascii")

        def read_unicode(offset: int) -> str:
            start = link_info_offset + offset
            end = start
            while data[end:end + 2] != b"\x00\x00":
                end += 2
            return data[start:end].decode("utf-16-le")

        self.assertGreater(volume_offset, 0)
        self.assertEqual(read_cstring(local_path_offset), str(target.parent) + "\\")
        self.assertEqual(read_cstring(suffix_offset), target.name)
        self.assertEqual(read_unicode(local_path_unicode_offset), str(target.parent) + "\\")
        self.assertEqual(read_unicode(suffix_unicode_offset), target.name)


if __name__ == "__main__":
    unittest.main()
