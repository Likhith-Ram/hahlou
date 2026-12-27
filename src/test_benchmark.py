"""
src/test_benchmark.py — Unit tests for Hahlou benchmark metrics and loaders.
"""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import soundfile as sf

from src.benchmark import (
    EvalSample,
    compute_brier_score,
    compute_confusion,
    compute_exact_eer,
    compute_pr_auc,
    compute_roc_auc,
    decode_audio_for_eval,
    load_dataset_from_dir,
    load_dataset_from_manifest,
    score_pcm,
    stratified_bootstrap_ci,
    summarize_evaluation,
    transcode_audio_bytes,
)
from src.config import SAMPLE_RATE


class TestBenchmarkMetrics(unittest.TestCase):
    def test_roc_auc_perfect_and_random_ties(self) -> None:
        y = np.array([0, 0, 1, 1])
        self.assertEqual(compute_roc_auc(y, np.array([0.1, 0.2, 0.8, 0.9])), 1.0)
        self.assertEqual(compute_roc_auc(y, np.array([0.9, 0.8, 0.2, 0.1])), 0.0)
        self.assertEqual(compute_roc_auc(y, np.array([0.5, 0.5, 0.5, 0.5])), 0.5)

    def test_pr_auc_matches_perfect_and_inverted(self) -> None:
        y = np.array([0, 0, 1, 1])
        self.assertEqual(compute_pr_auc(y, np.array([0.1, 0.2, 0.8, 0.9])), 1.0)
        # Inverted scores: positives at ranks 3 and 4 -> precisions 1/3 and 2/4
        self.assertAlmostEqual(
            compute_pr_auc(y, np.array([0.9, 0.8, 0.2, 0.1])),
            (1 / 3 + 2 / 4) / 2,
            places=5,
        )

    def test_exact_eer_handles_extreme_tail_scores(self) -> None:
        # All scores inside [0.00001, 0.0002] — a 1000-point grid misses this.
        y = np.array([0, 0, 1, 1])
        s = np.array([1e-5, 2e-5, 1e-4, 2e-4])
        eer, thr = compute_exact_eer(y, s)
        self.assertEqual(eer, 0.0)
        self.assertGreater(thr, 2e-5)
        self.assertLessEqual(thr, 1e-4)

    def test_exact_eer_requires_both_classes(self) -> None:
        with self.assertRaises(ValueError):
            compute_exact_eer(np.array([0, 0]), np.array([0.1, 0.2]))

    def test_confusion_and_brier(self) -> None:
        y = np.array([0, 0, 1, 1])
        s = np.array([0.1, 0.7, 0.4, 0.9])
        c = compute_confusion(y, s, threshold=0.6)
        self.assertEqual((c["tp"], c["fp"], c["tn"], c["fn"]), (1, 1, 1, 1))
        self.assertAlmostEqual(c["far"], 0.5)
        self.assertAlmostEqual(c["frr"], 0.5)
        self.assertAlmostEqual(c["f1"], 0.5)
        self.assertAlmostEqual(compute_brier_score(np.array([0, 1]), np.array([0.0, 1.0])), 0.0)
        self.assertAlmostEqual(compute_brier_score(np.array([0, 1]), np.array([1.0, 0.0])), 1.0)

    def test_bootstrap_ci_bounds(self) -> None:
        rng = np.random.default_rng(0)
        y = np.concatenate([np.zeros(40), np.ones(40)])
        s = np.clip(
            np.concatenate([rng.normal(0.25, 0.2, 40), rng.normal(0.75, 0.2, 40)]),
            0.0,
            1.0,
        )
        ci = stratified_bootstrap_ci(y, s, compute_roc_auc, n_boot=100, seed=1)
        self.assertIsNotNone(ci)
        assert ci is not None
        self.assertLessEqual(ci[0], compute_roc_auc(y, s))
        self.assertGreaterEqual(ci[1], compute_roc_auc(y, s))


class TestBenchmarkPipelineAndLoaders(unittest.TestCase):
    def _mock_session(self, values: list[float]) -> MagicMock:
        sess = MagicMock()
        inp = MagicMock()
        inp.name = "keras_tensor"
        sess.get_inputs.return_value = [inp]
        sess.run.side_effect = [np.array([[v]], dtype=np.float32) for v in values]
        return sess

    def test_score_pcm_first_3s_vs_multi_window_max(self) -> None:
        # 5-second non-silent clip: 3 windows at hop=1s (0-3, 1-4, 2-5)
        t = np.linspace(0, 5.0, int(SAMPLE_RATE * 5.0), endpoint=False, dtype=np.float32)
        y = 0.2 * np.sin(2 * np.pi * 440.0 * t)
        sample = EvalSample(path=Path("fake.wav"), label=1, language="hi")

        first = score_pcm(self._mock_session([0.12]), y, sample, mode="first_3s")
        self.assertEqual(first.n_windows, 1)
        self.assertAlmostEqual(first.prob_ai, 0.12, places=5)

        sw_max = score_pcm(
            self._mock_session([0.05, 0.20, 0.91]), y, sample, mode="multi_window_max", hop_s=1.0
        )
        self.assertEqual(sw_max.n_windows, 3)
        self.assertAlmostEqual(sw_max.prob_ai, 0.91, places=5)

        sw_mean = score_pcm(
            self._mock_session([0.05, 0.20, 0.95]), y, sample, mode="multi_window_mean", hop_s=1.0
        )
        self.assertAlmostEqual(sw_mean.prob_ai, 0.40, places=5)

    def test_transcode_and_decode_roundtrip(self) -> None:
        t = np.linspace(0, 1.0, SAMPLE_RATE, endpoint=False, dtype=np.float32)
        y = 0.2 * np.sin(2 * np.pi * 440.0 * t)
        for codec in ("flac", "ogg_vorbis", "ogg_opus", "mp3"):
            data, ext = transcode_audio_bytes(y, SAMPLE_RATE, codec)
            self.assertGreater(len(data), 100)
            decoded, _ = decode_audio_for_eval(data, ext)
            self.assertGreater(len(decoded), int(SAMPLE_RATE * 0.8))

    def test_loaders_and_summarize_evaluation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "human").mkdir()
            (root / "ai").mkdir()
            wav = np.zeros(SAMPLE_RATE, dtype=np.float32)
            sf.write(root / "human" / "h1.wav", wav, SAMPLE_RATE)
            sf.write(root / "ai" / "a1.wav", wav, SAMPLE_RATE)

            dir_samples = load_dataset_from_dir(root)
            self.assertEqual(len(dir_samples), 2)
            self.assertEqual({s.label for s in dir_samples}, {0, 1})

            manifest = root / "manifest.csv"
            with manifest.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["path", "label", "language", "source"])
                w.writerow(["human/h1.wav", "human", "hi", "mic"])
                w.writerow(["ai/a1.wav", "ai", "hi", "tts"])

            m_samples = load_dataset_from_manifest(manifest)
            self.assertEqual(len(m_samples), 2)
            self.assertEqual(m_samples[0].language, "hi")

            scored = [
                score_pcm(self._mock_session([0.1]), wav, m_samples[0]),
                score_pcm(self._mock_session([0.9]), wav, m_samples[1]),
            ]
            report = summarize_evaluation(scored, n_boot=50)
            self.assertEqual(report["eer_exact"], 0.0)
            self.assertEqual(report["roc_auc"], 1.0)
            self.assertIn("hi", report["by_language"])
            self.assertTrue(report["warnings"])  # warns on small sample count


if __name__ == "__main__":
    unittest.main()
