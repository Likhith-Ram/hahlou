"""
src/test_scoring.py — Unit tests for noise-adaptive log-odds scoring and Platt calibration.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np

from src.config import SAMPLE_RATE
from src.scoring import (
    PlattCalibrator,
    adaptive_denoise,
    estimate_snr_db,
    logit,
    pool_logits,
    score_audio_robust,
    sigmoid,
    spectral_gate,
    speech_core_bandpass,
)


class TestScoringPrimitives(unittest.TestCase):
    def test_logit_sigmoid_roundtrip_and_bounds(self) -> None:
        for p in (0.01, 0.25, 0.5, 0.75, 0.99):
            self.assertAlmostEqual(sigmoid(logit(p)), p, places=5)
        self.assertTrue(np.isfinite(logit(0.0)))
        self.assertTrue(np.isfinite(logit(1.0)))
        self.assertAlmostEqual(sigmoid(logit(float("nan"))), 0.5, places=5)

    def test_pool_logits_prefers_log_odds_over_outlier_probability(self) -> None:
        probs = [0.001, 0.002, 0.003, 0.004, 0.95]
        med = pool_logits(probs, "median_logit")
        mean_p = pool_logits(probs, "mean_prob")
        self.assertLess(med, 0.01)
        self.assertGreater(mean_p, 0.18)

    def test_estimate_snr_separates_clean_speechlike_from_noisy(self) -> None:
        rng = np.random.default_rng(0)
        # Simulated clean speech envelope: silent pauses + active bursts
        clean = np.concatenate(
            [
                np.zeros(SAMPLE_RATE, dtype=np.float32),
                0.2 * np.sin(2 * np.pi * 440.0 * np.linspace(0, 2.0, SAMPLE_RATE * 2, endpoint=False)),
            ]
        ).astype(np.float32)
        noisy = np.clip(clean + rng.normal(0.0, 0.05, size=len(clean)).astype(np.float32), -1.0, 1.0)
        self.assertGreater(estimate_snr_db(clean), 25.0)
        self.assertLess(estimate_snr_db(noisy), 18.0)

    def test_dsp_transforms_preserve_length_and_trigger_on_noisy(self) -> None:
        rng = np.random.default_rng(1)
        y = np.clip(rng.normal(0.0, 0.05, size=SAMPLE_RATE * 2).astype(np.float32), -1.0, 1.0)
        gated = spectral_gate(y)
        bp = speech_core_bandpass(gated)
        self.assertEqual(gated.shape, y.shape)
        self.assertEqual(bp.shape, y.shape)
        self.assertTrue(np.all(np.isfinite(bp)))
        proc, snr, applied = adaptive_denoise(y, snr_threshold_db=18.0, force_mode="auto")
        self.assertTrue(applied)
        self.assertLess(snr, 18.0)
        self.assertEqual(proc.shape, y.shape)

    def test_platt_calibrator_save_load_apply(self) -> None:
        cal = PlattCalibrator(scale=1.2, bias=4.0, scoring_mode="robust_median_logit", metadata={"val_n": 96})
        # Low raw score (0.01 -> logit -4.595) maps up near ~0.18 under +4 bias
        self.assertGreater(cal.apply(0.01), 0.1)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cal.json"
            cal.save(p)
            loaded = PlattCalibrator.load(p)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertAlmostEqual(loaded.scale, 1.2)
            self.assertAlmostEqual(loaded.bias, 4.0)
            self.assertIsNone(PlattCalibrator.load(Path(tmp) / "missing.json"))

    def test_score_audio_robust_skips_silent_lead_in_and_rejects_nan(self) -> None:
        sess = MagicMock()
        inp = MagicMock()
        inp.name = "keras_tensor"
        sess.get_inputs.return_value = [inp]
        sess.run.return_value = np.array([[0.05]], dtype=np.float32)

        t = np.linspace(0, 3.0, SAMPLE_RATE * 3, endpoint=False, dtype=np.float32)
        delayed = np.concatenate([np.zeros(int(SAMPLE_RATE * 3.5), dtype=np.float32), 0.2 * np.sin(2 * np.pi * 440.0 * t)])
        cal = PlattCalibrator(scale=1.0, bias=3.0)
        res = score_audio_robust(sess, delayed, mode="robust_median_logit", calibrator=cal)
        self.assertTrue(res.calibrated)
        self.assertAlmostEqual(res.raw_prob_ai, 0.05, places=4)
        self.assertGreater(res.prob_ai, 0.45)

        bad = delayed.copy()
        bad[10] = np.nan
        with self.assertRaises(ValueError):
            score_audio_robust(sess, bad)


if __name__ == "__main__":
    unittest.main()
