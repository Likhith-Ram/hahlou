"""
src/test_eval_calibrate_io.py — Offline tests for audio_io, prepare_eval, and calibrate_model.
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf

from src import audio_io
from src.calibrate_model import (
    _audio_sha256,
    _eval_summary,
    _load_existing_hashes,
    _load_val_dir,
    fit_platt_from_scores,
)
from src.config import SAMPLE_RATE
from src.prepare_eval import (
    ManifestRow,
    _format_group_breakdown,
    _write_manifest,
    add_white_noise_snr,
    build_parser,
    build_stress_sets,
    preprocess_clip,
    prepend_lead_in,
    select_stratified_candidates,
    simulate_telephony_8k,
    write_consolidated_summary,
)


def _sine_wave(duration_s: float = 3.5, freq_hz: float = 330.0, sr: int = SAMPLE_RATE) -> np.ndarray:
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    return (0.25 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def _wav_bytes(y: np.ndarray, sr: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, y, sr, format="WAV")
    return buf.getvalue()


class TestAudioIo:
    def test_decode_soundfile_mono_stereo_and_resample(self) -> None:
        mono = _sine_wave(duration_s=1.0, sr=8000)
        stereo = np.stack([mono, mono * 0.5], axis=1)
        out = audio_io._decode_audio_bytes(_wav_bytes(stereo, sr=8000), "wav")
        assert out.dtype == np.float32
        assert out.ndim == 1
        assert abs(len(out) - SAMPLE_RATE) <= 16

    def test_decode_invalid_raises_runtime_error(self) -> None:
        with pytest.raises(RuntimeError):
            audio_io._decode_audio_bytes(b"corrupt-audio", "wav")

    def test_ffmpeg_container_decoder_missing_and_mocked(self) -> None:
        with patch("src.audio_io.shutil.which", return_value=None):
            assert audio_io.has_ffmpeg_decoder() is False
            with pytest.raises(RuntimeError, match="without ffmpeg"):
                audio_io._decode_audio_bytes(b"m4a-bytes", "m4a")

        wav_out = _wav_bytes(_sine_wave(duration_s=0.5), sr=SAMPLE_RATE)
        fake_proc = SimpleNamespace(returncode=0, stdout=wav_out, stderr=b"")
        with (
            patch("src.audio_io.shutil.which", return_value="/usr/bin/ffmpeg"),
            patch("src.audio_io.subprocess.run", return_value=fake_proc),
        ):
            assert audio_io.has_ffmpeg_decoder() is True
            decoded = audio_io._decode_audio_bytes(b"fake-m4a", "m4a")
            assert decoded.dtype == np.float32
            assert len(decoded) == SAMPLE_RATE // 2

        fail_proc = SimpleNamespace(returncode=1, stdout=b"", stderr=b"bad input")
        with (
            patch("src.audio_io.shutil.which", return_value="/usr/bin/ffmpeg"),
            patch("src.audio_io.subprocess.run", return_value=fail_proc),
        ):
            with pytest.raises(RuntimeError, match="ffmpeg could not decode"):
                audio_io._decode_audio_bytes(b"bad-m4a", "m4a")


class TestPrepareEvalPrimitives:
    def test_preprocess_clip_and_filters(self) -> None:
        assert preprocess_clip(np.zeros(4000, dtype=np.float32), SAMPLE_RATE) is None

        raw = _sine_wave(duration_s=4.0, sr=24000)
        proc = preprocess_clip(raw, orig_sr=24000, min_duration_s=2.0, max_duration_s=3.5)
        assert proc is not None
        assert proc.dtype == np.float32
        assert len(proc) <= int(3.5 * SAMPLE_RATE) + 1
        assert np.isclose(np.sqrt(np.mean(proc**2)), 0.1, atol=1e-2)

    def test_stress_transforms_preserve_finite_float32(self) -> None:
        y = _sine_wave(duration_s=3.5)
        rng = np.random.default_rng(7)
        noisy = add_white_noise_snr(y, snr_db=15.0, rng=rng)
        tel = simulate_telephony_8k(y)
        delayed = prepend_lead_in(y, lead_s=3.5, rng=rng)

        assert noisy.shape == y.shape and np.all(np.isfinite(noisy))
        assert tel.shape == y.shape and np.all(np.isfinite(tel))
        assert len(delayed) == len(y) + int(3.5 * SAMPLE_RATE)

    def test_stratified_selection_manifest_and_stress_generation(self, tmp_path: Path) -> None:
        pool = [{"id": i, "gender": "f" if i % 2 == 0 else "m"} for i in range(10)]
        picked = select_stratified_candidates(pool, target_count=4, key_fn=lambda x: x["gender"], seed=1)
        assert len(picked) == 4
        assert {x["gender"] for x in picked} == {"f", "m"}

        clean_dir = tmp_path / "clean"
        (clean_dir / "human").mkdir(parents=True)
        (clean_dir / "AI").mkdir(parents=True)
        clip = _sine_wave(duration_s=3.2)
        h_path = clean_dir / "human" / "h0.wav"
        a_path = clean_dir / "AI" / "a0.wav"
        sf.write(h_path, clip, SAMPLE_RATE, subtype="PCM_16")
        sf.write(a_path, clip * 0.9, SAMPLE_RATE, subtype="PCM_16")

        items = [
            (ManifestRow("human/h0.wav", "human", "hi", "fleurs", "f", "clean"), clip),
            (ManifestRow("AI/a0.wav", "ai", "hi", "indicsynth", "m", "clean"), clip * 0.9),
        ]
        manifest_path = clean_dir / "manifest.csv"
        _write_manifest(manifest_path, [meta for meta, _ in items])
        assert manifest_path.is_file()

        stress_manifests = build_stress_sets(items, tmp_path / "stress", seed=42)
        assert set(stress_manifests.keys()) == {"noise_15db", "telephony_8k", "delayed_3s"}
        for mpath in stress_manifests.values():
            assert mpath.is_file()

    def test_summary_formatting_and_cli_parser(self, tmp_path: Path) -> None:
        args = build_parser().parse_args(["--per-lang", "8", "--skip-stress"])
        assert args.per_lang == 8
        assert args.skip_stress is True

        by_lang: dict[str, Any] = {
            "hi": {
                "n_total": 4,
                "n_negative": 2,
                "n_positive": 2,
                "eer_exact": 0.1,
                "roc_auc": 0.9,
                "pr_auc": 0.91,
                "at_thresh_sus": {"f1": 0.85, "far": 0.1, "frr": 0.1},
            }
        }
        slice_metrics: dict[str, Any] = {
            "n_total": 4,
            "n_negative": 2,
            "n_positive": 2,
            "eer_exact": 0.1,
            "eer_exact_ci95": [0.0, 0.25],
            "roc_auc": 0.9,
            "pr_auc": 0.91,
            "brier_score": 0.08,
            "operating_points": {"suspicious_0.60": {"f1": 0.85, "far": 0.1, "frr": 0.1}},
            "latency": {"total_p95_ms": 50.0, "mean_rtf": 0.02},
            "by_language": by_lang,
            "by_source": {},
        }
        lines = _format_group_breakdown("By Lang", by_lang)
        assert any("| `hi` |" in line for line in lines)

        out_md = write_consolidated_summary(
            tmp_path,
            {"summary": {"clean:first_3s": slice_metrics}},
            {"noise_15db": {"summary": {"robust_mean_logit": slice_metrics}}},
        )
        text = out_md.read_text(encoding="utf-8")
        assert "Clean & Codec Robustness" in text
        assert "noise_15db:robust_mean_logit" in text


class _MockOnnxSession:
    def get_inputs(self):
        return [SimpleNamespace(name="keras_tensor")]

    def run(self, _outputs, feed):
        batch = next(iter(feed.values()))
        # Return deterministic probability based on mean energy so human/AI differ cleanly
        val = float(np.mean(batch))
        prob = 0.85 if val > 0.5 else 0.15
        return [np.array([[prob]], dtype=np.float32)]


class TestCalibrateAndBenchmarkCli:
    def test_hashes_load_val_and_fit_platt(self, tmp_path: Path) -> None:
        clip = _sine_wave(duration_s=3.0)
        h = _audio_sha256(clip)
        assert len(h) == 64

        val_dir = tmp_path / "val"
        (val_dir / "human").mkdir(parents=True)
        (val_dir / "AI").mkdir(parents=True)
        sf.write(val_dir / "human" / "h0.wav", clip, SAMPLE_RATE, subtype="PCM_16")
        sf.write(val_dir / "AI" / "a0.wav", -clip, SAMPLE_RATE, subtype="PCM_16")
        _write_manifest(
            val_dir / "manifest.csv",
            [
                ManifestRow("human/h0.wav", "human", "hi", "fleurs_val", "f", "clean"),
                ManifestRow("AI/a0.wav", "ai", "hi", "indicsynth_val", "m", "clean"),
            ],
        )

        hashes = _load_existing_hashes(val_dir)
        assert len(hashes) >= 1
        loaded = _load_val_dir(val_dir)
        assert len(loaded) == 2

        y_true = np.array([0, 0, 0, 1, 1, 1])
        raw_probs = np.array([0.08, 0.12, 0.18, 0.72, 0.85, 0.93])
        cal = fit_platt_from_scores(y_true, raw_probs, scoring_mode="robust_median_logit", metadata={"n": 6})
        assert cal.scale >= 0.1
        assert cal.apply(0.90) > cal.apply(0.10)

        summary = _eval_summary("unit_val", y_true, raw_probs)
        assert summary["roc_auc"] > 0.9

    def test_calibrate_main_and_benchmark_cli_offline(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from src import benchmark, calibrate_model

        monkeypatch.chdir(tmp_path)
        val_dir = tmp_path / "val_data"
        test_dir = tmp_path / "test_data"
        (val_dir / "human").mkdir(parents=True)
        (val_dir / "AI").mkdir(parents=True)
        (test_dir / "human").mkdir(parents=True)
        (test_dir / "AI").mkdir(parents=True)

        rows = []
        for idx in range(2):
            h_wav = _sine_wave(duration_s=3.2, freq_hz=220.0 + idx * 40)
            a_wav = _sine_wave(duration_s=3.2, freq_hz=660.0 + idx * 40) * 1.4
            sf.write(val_dir / "human" / f"h{idx}.wav", h_wav, SAMPLE_RATE, subtype="PCM_16")
            sf.write(val_dir / "AI" / f"a{idx}.wav", a_wav, SAMPLE_RATE, subtype="PCM_16")
            sf.write(test_dir / "human" / f"th{idx}.wav", h_wav * 0.8, SAMPLE_RATE, subtype="PCM_16")
            sf.write(test_dir / "AI" / f"ta{idx}.wav", a_wav * 0.8, SAMPLE_RATE, subtype="PCM_16")
            rows.append(ManifestRow(f"human/h{idx}.wav", "human", "hi", "fleurs_val", "f", "clean"))
            rows.append(ManifestRow(f"AI/a{idx}.wav", "ai", "hi", "indicsynth_val", "m", "clean"))
        _write_manifest(val_dir / "manifest.csv", rows)

        cal_path = tmp_path / "models" / "calibration.json"
        mock_sess = _MockOnnxSession()
        with patch("src.calibrate_model.load_model", return_value=(mock_sess, None)):
            rc = calibrate_model.main(
                [
                    "--out", str(val_dir),
                    "--test-dir", str(test_dir),
                    "--save", str(cal_path),
                    "--reuse-existing",
                ]
            )
        assert rc == 0
        assert cal_path.is_file()
        assert (tmp_path / "eval_results" / "val_mode_selection.json").is_file()

        out_json = tmp_path / "diag.json"
        eval_json = tmp_path / "eval.json"
        eval_md = tmp_path / "eval.md"
        with patch("src.benchmark.load_model", return_value=(mock_sess, None)):
            rc_diag = benchmark.main(
                ["--input", str(val_dir / "human" / "h0.wav"), "--output-json", str(out_json)]
            )
            assert rc_diag == 0
            assert out_json.is_file()

            rc_eval = benchmark.main(
                [
                    "--dataset-dir", str(test_dir),
                    "--calibration", str(cal_path),
                    "--compare-modes",
                    "--bootstrap", "10",
                    "--output-json", str(eval_json),
                    "--output-md", str(eval_md),
                ]
            )
            assert rc_eval == 0
            assert eval_json.is_file()
            assert eval_md.is_file()
