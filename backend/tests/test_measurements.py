from __future__ import annotations

import math
import unittest

from app import dac, pam, pll, pnoise


class PamTests(unittest.TestCase):
    def test_pam4_ideal_eyes_and_reference(self):
        baud = 10e9
        ui = 1 / baud
        levels = [-3.0, -1.0, 1.0, 3.0]
        syms = [i % 4 for i in range(120)]
        t, v = [], []
        for k, s in enumerate(syms):
            for j in range(8):
                t.append((k + j / 8) * ui)
                v.append(levels[s])
        m = pam.pam_metrics(t, v, mode="PAM4", baud=baud, levels=levels,
                            reference_symbols=syms, sample_phase_ui=0.5,
                            valid_symbols=120)
        self.assertEqual(m["matched_symbols"], 120)
        self.assertEqual(len(m["eyes"]), 3)
        for e in m["eyes"]:
            self.assertAlmostEqual(e["eye_height"], 2.0, places=6)
        self.assertAlmostEqual(m["rlm"], 1.0, places=6)

    def test_pam3_requires_levels(self):
        with self.assertRaises(ValueError):
            pam.pam_metrics([0, 1], [0, 1], mode="PAM9", baud=1e9)


class DacTests(unittest.TestCase):
    def test_ideal_dac(self):
        codes = list(range(16))
        vals = [c * 0.1 for c in codes]
        m = dac.dac_static_metrics(codes, vals, bits=4, ideal_step=0.1)
        self.assertTrue(m["monotonic"])
        self.assertEqual(m["missing_count"], 0)
        self.assertAlmostEqual(m["dnl_max_lsb"], 0.0)
        self.assertAlmostEqual(m["inl_max_lsb"], 0.0)

    def test_missing_and_dnl(self):
        m = dac.dac_static_metrics([0, 1, 3], [0.0, 0.1, 0.3], bits=3, ideal_step=0.1)
        self.assertEqual(m["missing_codes"], [2, 4, 5, 6, 7])
        # 0->1 是 0 LSB DNL；1->3 跨过缺码，不参与 DNL
        self.assertEqual(len(m["dnl"]), 1)

    def test_impedance(self):
        m = dac.impedance_metrics([0.1, 0.2, 0.3], [0.001, 0.002, 0.003])
        self.assertAlmostEqual(m["mean_resistance"], 100.0)


class PllTests(unittest.TestCase):
    def test_locked_and_unlocked(self):
        t = [i * 1e-9 for i in range(100)]
        ref = 1e9
        locked = pll.transient_metrics(t, [ref] * 100, reference_freq=ref,
                                       hold_s=10e-9)
        self.assertTrue(locked["locked"])
        unlocked = pll.transient_metrics(t, [ref * 1.01] * 100, reference_freq=ref,
                                         hold_s=10e-9)
        self.assertFalse(unlocked["locked"])
        self.assertFalse(unlocked["post_lock_metrics_available"])
        self.assertNotIn("spur_dbc", unlocked)

    def test_tuning(self):
        m = pll.tuning_metrics([0.0, 1.0, 2.0], [1e9, 1.5e9, 2e9])
        self.assertAlmostEqual(m["kvco_hz_per_v"], 5e8)


class PnoiseTests(unittest.TestCase):
    def test_integration_positive(self):
        m = pnoise.pnoise_metrics([1e3, 1e4, 1e5, 1e6],
                                  [-100, -100, -100, -100],
                                  carrier_hz=1e9, fmin=1e3, fmax=1e6,
                                  single_sideband=True)
        self.assertGreater(m["integrated_phase_rms_rad"], 0)
        self.assertGreater(m["integrated_jitter_fs"], 0)

    def test_invalid_band(self):
        with self.assertRaises(ValueError):
            pnoise.pnoise_metrics([1e3, 1e4], [-100, -100],
                                  carrier_hz=1e9, fmin=1e4, fmax=1e3)
