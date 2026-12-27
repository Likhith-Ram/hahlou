"""
src/test_prepare_eval.py — Unit tests for preprocessing, stress transforms, and stratified sampling.
"""

from __future__ import annotations

import unittest

import numpy as np

from src.config import SAMPLE_RATE
from src.prepare_eval import (
    add_white_noise_snr,
    prepend_lead_in,
    preprocess_clip,
    select_stratified_candidates,
    simulate_telephony_8k,
)


class TestPrepareEval(unittest.TestCase):
    def test_preprocess_clip_resamples_trims_and_normalizes_rms(self) -> None:
        # 24 kHz clip: 0.5 s silence + 4.0 s tone + 0.5 s silence
        sr_in = 24_000
        t = np.linspace(0, 4.0, sr_in * 4, endpoint=False, dtype=np.float32)
        tone = 0.05 * np.sin(2 * np.pi * 440.0 * t)
        y = np.concatenate([np.zeros(sr_in // 2, dtype=np.float32), tone, np.zeros(sr_in // 2, dtype=np.float32)])

        out = preprocess_clip(y, orig_sr=sr_in, target_rms=0.1)
        self.assertIsNotNone(out)
        assert out is not None
        self.assertGreaterEqual(len(out), SAMPLE_RATE * 3)
        self.assertLessEqual(len(out), SAMPLE_RATE * 5)
        rms = float(np.sqrt(np.mean(np.square(out))))
        self.assertAlmostEqual(rms, 0.1, places=2)

    def test_preprocess_clip_rejects_short_or_silent(self) -> None:
        short = np.ones(SAMPLE_RATE * 2, dtype=np.float32) * 0.2
        silent = np.zeros(SAMPLE_RATE * 5, dtype=np.float32)
        self.assertIsNone(preprocess_clip(short, SAMPLE_RATE, min_duration_s=3.0))
        self.assertIsNone(preprocess_clip(silent, SAMPLE_RATE, min_duration_s=3.0))

    def test_stress_transforms_preserve_shape_and_bounds(self) -> None:
        rng = np.random.default_rng(7)
        t = np.linspace(0, 3.0, SAMPLE_RATE * 3, endpoint=False, dtype=np.float32)
        y = 0.15 * np.sin(2 * np.pi * 300.0 * t)

        noisy = add_white_noise_snr(y, snr_db=15.0, rng=rng)
        self.assertEqual(noisy.shape, y.shape)
        self.assertLessEqual(float(np.max(np.abs(noisy))), 1.0)
        # Verify actual SNR is close to 15 dB
        noise = noisy - y
        snr_est = 10.0 * np.log10(np.mean(y ** 2) / np.mean(noise ** 2))
        self.assertAlmostEqual(float(snr_est), 15.0, delta=0.5)

        tel = simulate_telephony_8k(y, sr=SAMPLE_RATE)
        self.assertEqual(tel.shape, y.shape)
        self.assertLessEqual(float(np.max(np.abs(tel))), 1.0)

        delayed = prepend_lead_in(y, lead_s=3.5, sr=SAMPLE_RATE, rng=rng)
        self.assertEqual(len(delayed), len(y) + int(SAMPLE_RATE * 3.5))

    def test_select_stratified_candidates_balances_strata(self) -> None:
        items = [{"id": i, "g": "freevc24"} for i in range(20)] + [
            {"id": 100 + i, "g": "xtts_v2"} for i in range(20)
        ]
        chosen = select_stratified_candidates(items, target_count=10, key_fn=lambda x: x["g"], seed=42)
        self.assertEqual(len(chosen), 10)
        counts = {"freevc24": 0, "xtts_v2": 0}
        for c in chosen:
            counts[c["g"]] += 1
        self.assertEqual(counts, {"freevc24": 5, "xtts_v2": 5})


if __name__ == "__main__":
    unittest.main()
