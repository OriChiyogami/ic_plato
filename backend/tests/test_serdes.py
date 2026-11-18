"""验收相关的眼图/信道回归：没有公网数据时自动跳过。"""
from __future__ import annotations

import csv
import json
import unittest
from pathlib import Path

from app import channel, postproc

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "projects/proj_90ab7486/results/run_2ce5e22068_RX_3in_FFE_ON.csv"
SRC = ROOT / "projects/proj_90ab7486/results/run_2ce5e22068.json"
S4P = Path("D:/集创赛复现/01_原始资料/公开信道/IEEE802.3ck_C2M_Channel5_thru_small_pad_3inch.s4p")


class SerdesAcceptanceTests(unittest.TestCase):
    @unittest.skipUnless(CSV.exists(), "缺少验收信道 CSV")
    def test_eye_height_swing_and_prbs_match(self):
        with CSV.open(encoding="utf-8") as f:
            r = csv.reader(f)
            next(r)
            rows = [[float(v) for v in row] for row in r]
        ui = 1 / 28e9
        m = postproc.eye_metrics([x[0] for x in rows], [x[1] for x in rows],
                                 ui=ui, stop=127 * ui, phases=64)
        self.assertAlmostEqual(m["eye_height"], 0.386, delta=0.004)
        self.assertAlmostEqual(m["swing"], 0.745, delta=0.004)
        self.assertEqual(m["matched_bits"], 127)
        self.assertEqual(m["valid_bits"], 127)

    @unittest.skipUnless(SRC.exists() and S4P.exists(), "缺少源 run 或 3in Touchstone")
    def test_matched_sdd21_channel_after_startup(self):
        r = json.loads(SRC.read_text(encoding="utf-8"))
        ser = next(s for s in r["series"] if s["expr"] == "pad_diff")
        s4 = channel.parse_touchstone(S4P)
        out = channel.apply_channel(r["scale"], ser["values"], s4,
                                    in_pair=(1, 3), out_pair=(2, 4))
        ui = 1 / 28e9
        lo = 120 * ui
        pairs = [(t, v) for t, v in zip(out["scale"], out["values"]) if lo <= t <= lo + 127 * ui]
        m = postproc.eye_metrics([p[0] for p in pairs], [p[1] for p in pairs],
                                 ui=ui, phases=64)
        self.assertAlmostEqual(m["eye_height"], 0.386, delta=0.005)
        self.assertAlmostEqual(m["swing"], 0.745, delta=0.005)
        self.assertEqual(m["matched_bits"], 127)
