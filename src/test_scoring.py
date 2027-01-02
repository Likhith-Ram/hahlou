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
    detect_regime,
    estimate_highband_ratio,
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

    def test_estimate_highband_ratio_wideband_narrowband_and_edge_cases(self) -> None:
        t = np.linspace(0, 1.0, SAMPLE_RATE, endpoint=False, dtype=np.float32)
        wideband = (0.3 * np.sin(2 * np.pi * 1000.0 * t) + 0.1 * np.sin(2 * np.pi * 6000.0 * t)).astype(np.float32)
        narrowband_tone = (0.3 * np.sin(2 * np.pi * 1000.0 * t)).astype(np.float32)
        highband_only = (0.2 * np.sin(2 * np.pi * 6000.0 * t)).astype(np.float32)
        silence = np.zeros(SAMPLE_RATE, dtype=np.float32)

        self.assertGreater(estimate_highband_ratio(wideband, sr=SAMPLE_RATE), 0.05)
        self.assertLess(estimate_highband_ratio(narrowband_tone, sr=SAMPLE_RATE), 0.002)
        self.assertEqual(estimate_highband_ratio(wideband, sr=8000), 0.0)

        # Silence / zero core power must not masquerade as narrowband (0.0).
        self.assertEqual(estimate_highband_ratio(silence, sr=SAMPLE_RATE), 1.0)
        self.assertEqual(
            estimate_highband_ratio(np.full(SAMPLE_RATE, 1e-10, dtype=np.float32), sr=SAMPLE_RATE),
            1.0,
        )
        # Pure 6 kHz tone has float32 leakage above 1e-12 in core band, so ratio is huge (never narrowband).
        self.assertGreater(estimate_highband_ratio(highband_only, sr=SAMPLE_RATE), 1.0)
        self.assertEqual(estimate_highband_ratio(np.zeros(128, dtype=np.float32), sr=SAMPLE_RATE), 1.0)

        non_finite = wideband.copy()
        non_finite[0] = np.nan
        self.assertEqual(estimate_highband_ratio(non_finite, sr=SAMPLE_RATE), 1.0)

        # Long (> 4 s) wideband signal exercises the centered 4 s slicing branch.
        t_long = np.linspace(0, 5.0, SAMPLE_RATE * 5, endpoint=False, dtype=np.float32)
        long_wb = (0.3 * np.sin(2 * np.pi * 800.0 * t_long) + 0.1 * np.sin(2 * np.pi * 5500.0 * t_long)).astype(np.float32)
        self.assertGreater(estimate_highband_ratio(long_wb, sr=SAMPLE_RATE), 0.05)

    def test_detect_regime_classification_and_boundaries(self) -> None:
        # SNR threshold takes priority over highband ratio.
        self.assertEqual(detect_regime(snr_db=10.0, highband_ratio=0.0), "noisy_lt18db")
        self.assertEqual(detect_regime(snr_db=17.99, highband_ratio=0.5), "noisy_lt18db")
        # Boundary at snr_db == 18.0 and highband_ratio == 0.002.
        self.assertEqual(detect_regime(snr_db=18.0, highband_ratio=0.0019), "narrowband_8k")
        self.assertEqual(detect_regime(snr_db=18.0, highband_ratio=0.002), "wideband_clean")
        self.assertEqual(detect_regime(snr_db=30.0, highband_ratio=1.0), "wideband_clean")

    def test_platt_calibrator_regime_override_fallback_and_legacy_load(self) -> None:
        import json

        cal_global = PlattCalibrator(scale=0.5, bias=1.0)
        base_p = cal_global.apply(0.2)
        self.assertAlmostEqual(cal_global.apply(0.2, regime="wideband_clean"), base_p, places=7)
        self.assertAlmostEqual(cal_global.apply(0.2, regime="narrowband_8k"), base_p, places=7)

        cal_reg = PlattCalibrator(
            scale=0.5,
            bias=1.0,
            regimes={
                "narrowband_8k": {"scale": 1.0, "bias": 4.0},
                "corrupt": {"scale": float("nan"), "bias": 2.0},
                "incomplete": {"scale": 1.0},  # missing bias must not mix with global bias
                "bad_str": {"scale": "oops", "bias": 2.0},  # type: ignore[dict-item]
            },
        )
        # Known finite regime overrides global parameters.
        self.assertAlmostEqual(cal_reg.apply(0.2, regime="narrowband_8k"), sigmoid(1.0 * logit(0.2) + 4.0), places=7)
        # None, unknown, non-finite, incomplete, and non-numeric regime entries fall back to global parameters.
        self.assertAlmostEqual(cal_reg.apply(0.2, regime=None), base_p, places=7)
        self.assertAlmostEqual(cal_reg.apply(0.2, regime="noisy_lt18db"), base_p, places=7)
        self.assertAlmostEqual(cal_reg.apply(0.2, regime="corrupt"), base_p, places=7)
        self.assertAlmostEqual(cal_reg.apply(0.2, regime="incomplete"), base_p, places=7)
        self.assertAlmostEqual(cal_reg.apply(0.2, regime="bad_str"), base_p, places=7)

        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = Path(tmp) / "legacy.json"
            legacy_path.write_text(json.dumps({"scale": 0.25, "bias": 2.5}), encoding="utf-8")
            legacy = PlattCalibrator.load(legacy_path)
            self.assertIsNotNone(legacy)
            assert legacy is not None
            self.assertEqual(legacy.regimes, {})
            self.assertAlmostEqual(legacy.apply(0.1, regime="narrowband_8k"), legacy.apply(0.1), places=7)

            mixed_path = Path(tmp) / "mixed.json"
            mixed_path.write_text(
                json.dumps(
                    {
                        "scale": 0.25,
                        "bias": 2.5,
                        "regimes": {
                            "narrowband_8k": {"scale": 0.6, "bias": 5.0},
                            "bad_inf": {"scale": "inf", "bias": 1.0},
                            "bad_str": {"scale": "not_a_num", "bias": 1.0},
                            "incomplete": {"scale": 0.5},
                        },
                    }
                ),
                encoding="utf-8",
            )
            mixed = PlattCalibrator.load(mixed_path)
            self.assertIsNotNone(mixed)
            assert mixed is not None
            self.assertEqual(list(mixed.regimes.keys()), ["narrowband_8k"])


if __name__ == "__main__":
    unittest.main()
