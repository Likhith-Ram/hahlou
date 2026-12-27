"""
src/benchmark.py — Reproducible evaluation and diagnostic benchmark for Hahlou.

Two modes
---------
1. Diagnostic mode (``--input <file_or_dir>``)
   Runs real ONNX inference on any audio file(s) without labels:
   - Exact batch scoring (first 3.0 s, matching ``preprocess_audio``)
   - Full-clip sliding-window scan (3.0 s window, configurable hop) to detect
     spoofed segments that occur *after* the first 3 seconds
   - In-memory codec re-encoding drift test (FLAC, OGG-Vorbis, OGG-Opus, MP3)
   - Warmed-up latency breakdown (preprocess ms, ONNX ms, total ms, RTF)

2. Labeled evaluation mode (``--dataset-dir <dir>`` or ``--manifest <csv>``)
   Computes genuine, threshold-free and threshold-dependent deepfake metrics
   across clean and codec-degraded audio:
   - Exact EER & threshold (from unique score values) + repo grid EER
   - ROC-AUC and PR-AUC (Average Precision) with stratified bootstrap 95% CIs
   - Brier score (calibration error)
   - Confusion matrix, FAR, FRR, Precision, Recall, F1, Accuracy at key thresholds
   - Optional per-language / per-source breakdowns (manifest metadata columns)
   - Optional multi-window comparison (first 3 s vs sliding-window max/mean)

Honesty guards
--------------
- Refuses to benchmark random fallback mode if ``hahlou.onnx`` cannot load.
- Refuses to report EER/AUC unless both real human (0) and AI (1) samples exist.
- Warns when sample counts are too small for statistically credible reporting.

Usage
-----
    # Diagnose a single audio file (plus sliding window + codec drift)
    python -m src.benchmark --input scratch/sample_test.wav

    # Benchmark a labeled folder (must contain human/ and ai/ subfolders)
    python -m src.benchmark --dataset-dir path/to/eval --output-json eval.json

    # Benchmark from a CSV manifest: path,label[,language,source,split]
    python -m src.benchmark --manifest path/to/manifest.csv --compare-modes
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import librosa
import numpy as np
import soundfile as sf

from src.audio_io import _decode_audio_bytes
from src.classify import classify
from src.config import (
    DURATION,
    EER_THRESHOLD,
    MIN_DURATION,
    MODEL_PATH,
    SAMPLE_RATE,
    STREAM_HOP_S,
    STREAM_WINDOW_S,
    THRESH_HIGH,
    THRESH_SUS,
    THRESH_UNCERTAIN,
    VAD_RMS_THRESHOLD,
)
from src.features import _mel_to_tensor, _pad_or_trim
from src.metrics import calibrate_thresholds, compute_eer
from src.model import load_model, run_inference
from src.scoring import PlattCalibrator, score_audio_robust

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".wav", ".flac", ".ogg", ".opus", ".mp3", ".m4a"})
DEFAULT_CODECS: tuple[str, ...] = ("clean", "mp3", "ogg_opus", "ogg_vorbis")
_HUMAN_LABELS: frozenset[str] = frozenset({"0", "human", "real", "bonafide", "bona_fide", "genuine"})
_AI_LABELS: frozenset[str] = frozenset({"1", "ai", "fake", "spoof", "cloned", "synthetic"})


# ── Data structures ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class EvalSample:
    """Single audio sample entry for diagnostic or labeled evaluation."""

    path: Path
    label: Optional[int] = None  # 0 = human, 1 = AI, None = unlabeled
    language: Optional[str] = None
    source: Optional[str] = None
    split: Optional[str] = None


@dataclass(frozen=True)
class WindowPrediction:
    """Prediction on a single sliding window."""

    start_s: float
    end_s: float
    rms: float
    is_silence: bool
    prob_ai: float
    preprocess_ms: float
    inference_ms: float


@dataclass(frozen=True)
class ClipScore:
    """Inference result and timing for one audio clip under one codec/mode."""

    path: str
    codec: str
    mode: str
    decoder: str
    label: Optional[int]
    language: Optional[str]
    source: Optional[str]
    split: Optional[str]
    duration_s: float
    rms: float
    prob_ai: float
    verdict: str
    risk_band: str
    preprocess_ms: float
    inference_ms: float
    total_ms: float
    rtf: float
    n_windows: int
    windows: list[WindowPrediction]


# ── Audio decoding & codec simulation ─────────────────────────────────────


def decode_audio_for_eval(audio_bytes: bytes, ext: str) -> tuple[np.ndarray, str]:
    """
    Decode audio bytes to mono float32 PCM at ``SAMPLE_RATE``.

    Tries the production decoder (``src.audio_io._decode_audio_bytes``) first.
    When ``miniaudio`` is unavailable in the environment, falls back to
    ``soundfile`` directly for formats libsndfile supports (including MP3 and
    OGG/Opus on libsndfile >= 1.2).
    """
    clean_ext = ext.lstrip(".").lower()
    try:
        return _decode_audio_bytes(audio_bytes, clean_ext), "production"
    except RuntimeError as prod_exc:
        if "miniaudio is not installed" not in str(prod_exc):
            raise
        try:
            data, native_sr = sf.read(
                io.BytesIO(audio_bytes), dtype="float32", always_2d=False
            )
        except Exception as sf_exc:
            raise RuntimeError(
                f"Failed to decode .{clean_ext}: {prod_exc} | soundfile fallback failed: {sf_exc}"
            ) from sf_exc
        if data.ndim > 1:
            data = data.mean(axis=1)
        if native_sr != SAMPLE_RATE:
            data = librosa.resample(data, orig_sr=native_sr, target_sr=SAMPLE_RATE)
        return np.asarray(data, dtype=np.float32), "soundfile_fallback"


def transcode_audio_bytes(
    y: np.ndarray,
    sr: int,
    codec: str,
) -> tuple[bytes, str]:
    """
    Re-encode mono float32 PCM through a lossy/lossless codec in memory.

    Supported codecs: ``"flac"``, ``"ogg_vorbis"``, ``"ogg_opus"``, ``"mp3"``.
    Raises ``ValueError`` for unknown codecs and ``RuntimeError`` if the local
    ``libsndfile`` build lacks support for the requested format.
    """
    y_safe = np.clip(np.asarray(y, dtype=np.float32), -1.0, 1.0)
    buf = io.BytesIO()
    name = codec.lower()

    try:
        if name == "flac":
            sf.write(buf, y_safe, sr, format="FLAC")
            return buf.getvalue(), "flac"
        if name == "ogg_vorbis":
            sf.write(buf, y_safe, sr, format="OGG", subtype="VORBIS")
            return buf.getvalue(), "ogg"
        if name == "ogg_opus":
            opus_sr = 48_000
            y_opus = (
                librosa.resample(y_safe, orig_sr=sr, target_sr=opus_sr)
                if sr != opus_sr
                else y_safe
            )
            sf.write(buf, np.clip(y_opus, -1.0, 1.0), opus_sr, format="OGG", subtype="OPUS")
            return buf.getvalue(), "ogg"
        if name == "mp3":
            sf.write(buf, y_safe, sr, format="MP3", subtype="MPEG_LAYER_III")
            return buf.getvalue(), "mp3"
    except Exception as exc:
        raise RuntimeError(f"Codec transcode failed for '{codec}': {exc}") from exc

    raise ValueError(
        f"Unsupported codec '{codec}'. Choose from: clean, flac, ogg_vorbis, ogg_opus, mp3"
    )


# ── Dataset / file discovery ──────────────────────────────────────────────


def _parse_label(raw: str) -> int:
    val = raw.strip().lower()
    if val in _HUMAN_LABELS:
        return 0
    if val in _AI_LABELS:
        return 1
    raise ValueError(
        f"Unrecognized label '{raw}'. Expected 0/human/real/bonafide or 1/ai/fake/spoof/cloned."
    )


def collect_audio_paths(input_path: Path) -> list[EvalSample]:
    """Collect single audio file or recursively collect audio files under a directory."""
    if not input_path.exists():
        raise FileNotFoundError(f"Input path does not exist: {input_path}")
    if input_path.is_file():
        return [EvalSample(path=input_path)]
    files = sorted(
        p for p in input_path.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        raise ValueError(f"No supported audio files found under {input_path}")
    return [EvalSample(path=p) for p in files]


def load_dataset_from_dir(dataset_dir: Path) -> list[EvalSample]:
    """Load labeled samples from ``<dataset_dir>/human/`` (0) and ``<dataset_dir>/ai/`` (1)."""
    if not dataset_dir.is_dir():
        raise FileNotFoundError(f"Dataset directory does not exist: {dataset_dir}")

    subdir_map: dict[str, Path] = {
        p.name.lower(): p for p in dataset_dir.iterdir() if p.is_dir()
    }
    human_dir = subdir_map.get("human") or subdir_map.get("real") or subdir_map.get("bonafide")
    ai_dir = subdir_map.get("ai") or subdir_map.get("fake") or subdir_map.get("spoof")

    if human_dir is None or ai_dir is None:
        raise ValueError(
            f"Expected 'human/' and 'ai/' subdirectories under {dataset_dir}. "
            f"Found: {sorted(subdir_map.keys())}"
        )

    samples: list[EvalSample] = []
    for folder, label in ((human_dir, 0), (ai_dir, 1)):
        for p in sorted(folder.rglob("*")):
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS:
                samples.append(EvalSample(path=p, label=label))
    if not samples:
        raise ValueError(f"No supported audio files found in {human_dir} or {ai_dir}")
    return samples


def load_dataset_from_manifest(manifest_path: Path) -> list[EvalSample]:
    """Load labeled samples from CSV with required columns ``path,label``."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest file does not exist: {manifest_path}")

    samples: list[EvalSample] = []
    base_dir = manifest_path.parent
    with manifest_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise ValueError(f"Manifest {manifest_path} is empty.")
        fields = {f.strip().lower() for f in reader.fieldnames}
        if "path" not in fields or "label" not in fields:
            raise ValueError(
                f"Manifest must contain 'path' and 'label' columns. Found: {reader.fieldnames}"
            )
        for row_idx, row in enumerate(reader, start=2):
            norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k is not None}
            raw_path = norm["path"]
            if not raw_path:
                raise ValueError(f"Row {row_idx} in {manifest_path} has empty 'path'.")
            resolved = Path(raw_path)
            if not resolved.is_absolute():
                resolved = base_dir / resolved
            label = _parse_label(norm["label"])
            samples.append(
                EvalSample(
                    path=resolved,
                    label=label,
                    language=norm.get("language") or None,
                    source=norm.get("source") or None,
                    split=norm.get("split") or None,
                )
            )
    if not samples:
        raise ValueError(f"Manifest {manifest_path} contains zero rows.")
    return samples


# ── Scoring engine ────────────────────────────────────────────────────────


def _compute_rms(y: np.ndarray) -> float:
    if len(y) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(y, dtype=np.float64))))


def _run_window(session: Any, y_window: np.ndarray) -> tuple[float, float, float]:
    """Return ``(prob_ai, preprocess_ms, inference_ms)`` for one fixed-length window."""
    t0 = time.perf_counter()
    padded = _pad_or_trim(y_window, int(SAMPLE_RATE * DURATION))
    _, mel_tensor = _mel_to_tensor(padded)
    t1 = time.perf_counter()
    prob_ai = run_inference(session, mel_tensor)
    t2 = time.perf_counter()
    return prob_ai, (t1 - t0) * 1000.0, (t2 - t1) * 1000.0


def score_pcm(
    session: Any,
    y: np.ndarray,
    sample: EvalSample,
    codec: str = "clean",
    decoder: str = "production",
    mode: str = "first_3s",
    hop_s: float = STREAM_HOP_S,
    calibrator: Optional[PlattCalibrator] = None,
) -> ClipScore:
    """Score a decoded mono PCM clip using batch, sliding-window, or robust log-odds mode."""
    duration_s = len(y) / SAMPLE_RATE
    if duration_s < MIN_DURATION:
        raise ValueError(
            f"{sample.path}: clip too short ({duration_s:.2f} s < {MIN_DURATION} s)."
        )
    if hop_s <= 0:
        raise ValueError(f"hop_s must be positive, got {hop_s}")

    rms = _compute_rms(y)
    windows: list[WindowPrediction] = []

    if mode in ("robust_median_logit", "robust_mean_logit", "dual_view_logit"):
        t0 = time.perf_counter()
        res = score_audio_robust(session, y, mode=mode, hop_s=hop_s, calibrator=calibrator)
        total_ms = (time.perf_counter() - t0) * 1000.0
        prob_ai = res.prob_ai
        pre_ms = total_ms
        inf_ms = 0.0
        windows = [
            WindowPrediction(
                start_s=0.0,
                end_s=min(duration_s, DURATION),
                rms=rms,
                is_silence=rms < VAD_RMS_THRESHOLD,
                prob_ai=p,
                preprocess_ms=round(total_ms / max(res.n_windows, 1), 3),
                inference_ms=0.0,
            )
            for p in res.window_probs
        ]
    elif mode == "first_3s":
        prob_ai, pre_ms, inf_ms = _run_window(session, y)
        if calibrator is not None:
            prob_ai = calibrator.apply(prob_ai)
        windows.append(
            WindowPrediction(
                start_s=0.0,
                end_s=min(duration_s, DURATION),
                rms=rms,
                is_silence=rms < VAD_RMS_THRESHOLD,
                prob_ai=prob_ai,
                preprocess_ms=pre_ms,
                inference_ms=inf_ms,
            )
        )
    elif mode in ("multi_window_max", "multi_window_mean"):
        win_len = int(SAMPLE_RATE * STREAM_WINDOW_S)
        hop_len = max(1, int(SAMPLE_RATE * hop_s))
        starts: list[int] = [0]
        if len(y) > win_len:
            starts = list(range(0, len(y) - win_len + 1, hop_len))
            last_start = len(y) - win_len
            if starts[-1] != last_start:
                starts.append(last_start)

        pre_ms = 0.0
        inf_ms = 0.0
        for st in starts:
            chunk = y[st:st + win_len]
            w_rms = _compute_rms(chunk)
            w_prob, w_pre, w_inf = _run_window(session, chunk)
            pre_ms += w_pre
            inf_ms += w_inf
            windows.append(
                WindowPrediction(
                    start_s=round(st / SAMPLE_RATE, 3),
                    end_s=round(min(st + win_len, len(y)) / SAMPLE_RATE, 3),
                    rms=round(w_rms, 6),
                    is_silence=w_rms < VAD_RMS_THRESHOLD,
                    prob_ai=w_prob,
                    preprocess_ms=w_pre,
                    inference_ms=w_inf,
                )
            )

        active = [w for w in windows if not w.is_silence] or windows
        probs = [w.prob_ai for w in active]
        prob_ai = float(max(probs) if mode == "multi_window_max" else np.mean(probs))
        if calibrator is not None:
            prob_ai = calibrator.apply(prob_ai)
    else:
        raise ValueError(
            f"Unsupported mode '{mode}'. Choose from: first_3s, multi_window_max, "
            "multi_window_mean, robust_median_logit, robust_mean_logit, dual_view_logit"
        )

    total_ms = pre_ms + inf_ms
    rtf = (total_ms / 1000.0) / duration_s if duration_s > 0 else 0.0
    verdict, risk_band, _ = classify(prob_ai)

    return ClipScore(
        path=str(sample.path),
        codec=codec,
        mode=mode,
        decoder=decoder,
        label=sample.label,
        language=sample.language,
        source=sample.source,
        split=sample.split,
        duration_s=round(duration_s, 4),
        rms=round(rms, 6),
        prob_ai=round(prob_ai, 6),
        verdict=verdict,
        risk_band=risk_band,
        preprocess_ms=round(pre_ms, 3),
        inference_ms=round(inf_ms, 3),
        total_ms=round(total_ms, 3),
        rtf=round(rtf, 6),
        n_windows=len(windows),
        windows=windows,
    )


def warmup_session(session: Any, n_runs: int = 5) -> None:
    """Warm up ONNX runtime so first-call JIT/cache overhead does not skew timings."""
    if n_runs <= 0:
        return
    dummy = np.zeros(int(SAMPLE_RATE * DURATION), dtype=np.float32)
    _, mel_tensor = _mel_to_tensor(dummy)
    for _ in range(n_runs):
        run_inference(session, mel_tensor)


# ── Exact statistical metrics ─────────────────────────────────────────────


def _validate_binary_inputs(y_true: np.ndarray, y_scores: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    yt = np.asarray(y_true, dtype=np.int32)
    ys = np.asarray(y_scores, dtype=np.float64)
    if yt.shape != ys.shape:
        raise ValueError(f"Shape mismatch: y_true {yt.shape} vs y_scores {ys.shape}")
    if len(np.unique(yt)) < 2:
        raise ValueError(
            f"Need both human (0) and AI (1) labels; got unique labels {np.unique(yt).tolist()}."
        )
    return yt, ys


def compute_roc_auc(y_true: np.ndarray, y_scores: np.ndarray) -> float:
    """Exact ROC-AUC via rank-sum (Mann-Whitney U), handling score ties properly."""
    yt, ys = _validate_binary_inputs(y_true, y_scores)
    n_pos = int((yt == 1).sum())
    n_neg = int((yt == 0).sum())

    order = np.argsort(ys, kind="mergesort")
    sorted_scores = ys[order]
    ranks = np.empty(len(ys), dtype=np.float64)

    i = 0
    while i < len(sorted_scores):
        j = i
        while j + 1 < len(sorted_scores) and sorted_scores[j + 1] == sorted_scores[i]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0  # 1-indexed average rank for tied block
        ranks[order[i:j + 1]] = avg_rank
        i = j + 1

    pos_rank_sum = float(ranks[yt == 1].sum())
    auc_val = (pos_rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)
    return round(float(auc_val), 6)


def compute_pr_auc(y_true: np.ndarray, y_scores: np.ndarray) -> float:
    """Exact step-wise Average Precision (PR-AUC), matching scikit-learn."""
    yt, ys = _validate_binary_inputs(y_true, y_scores)
    order = np.argsort(-ys, kind="mergesort")
    y_sorted = yt[order]
    s_sorted = ys[order]

    total_pos = float(y_sorted.sum())
    tps = np.cumsum(y_sorted, dtype=np.float64)
    fps = np.cumsum(1 - y_sorted, dtype=np.float64)

    distinct_indices = np.where(np.diff(s_sorted) != 0)[0]
    threshold_idxs = np.r_[distinct_indices, len(y_sorted) - 1]

    tps_at = tps[threshold_idxs]
    fps_at = fps[threshold_idxs]
    precisions = tps_at / np.maximum(tps_at + fps_at, 1e-12)
    recalls = tps_at / total_pos

    prev_recalls = np.r_[0.0, recalls[:-1]]
    ap = float(np.sum((recalls - prev_recalls) * precisions))
    return round(ap, 6)


def compute_exact_eer(y_true: np.ndarray, y_scores: np.ndarray) -> tuple[float, float]:
    """
    Compute exact EER and threshold from sorted unique scores.

    Unlike a fixed 1000-point grid across ``[0, 1]``, evaluating at every unique
    score preserves resolution when predictions cluster near ``0.0`` or ``1.0``.
    """
    yt, ys = _validate_binary_inputs(y_true, y_scores)
    unique_desc = np.unique(ys)[::-1]
    thresholds = np.r_[np.inf, unique_desc]

    n_pos = float((yt == 1).sum())
    n_neg = float((yt == 0).sum())

    fars = np.empty(len(thresholds), dtype=np.float64)
    frrs = np.empty(len(thresholds), dtype=np.float64)
    neg_scores = ys[yt == 0]
    pos_scores = ys[yt == 1]

    for i, t in enumerate(thresholds):
        fars[i] = float((neg_scores >= t).sum()) / n_neg
        frrs[i] = float((pos_scores < t).sum()) / n_pos

    diff = fars - frrs
    sign_changes = np.where(np.diff(np.sign(diff)))[0]
    if len(sign_changes) == 0:
        idx = int(np.argmin(np.abs(diff)))
        eer = 0.5 * (fars[idx] + frrs[idx])
        thr = thresholds[idx]
    else:
        idx = int(sign_changes[0])
        t_lo, t_hi = thresholds[idx], thresholds[idx + 1]
        d1, d2 = abs(diff[idx]), abs(diff[idx + 1])
        w = 0.5 if (d1 + d2) < 1e-12 else d1 / (d1 + d2)
        eer = fars[idx] * (1.0 - w) + fars[idx + 1] * w
        if np.isinf(t_lo):
            thr = t_hi
        elif np.isinf(t_hi):
            thr = t_lo
        else:
            thr = t_lo * (1.0 - w) + t_hi * w

    return round(float(eer), 6), round(float(thr), 6)


def compute_brier_score(y_true: np.ndarray, y_scores: np.ndarray) -> float:
    """Mean squared probability error ∈ [0, 1] (lower is better)."""
    yt = np.asarray(y_true, dtype=np.float64)
    ys = np.asarray(y_scores, dtype=np.float64)
    return round(float(np.mean(np.square(ys - yt))), 6)


def compute_confusion(
    y_true: np.ndarray,
    y_scores: np.ndarray,
    threshold: float,
) -> dict[str, Any]:
    """Compute confusion matrix and derived classification metrics at ``threshold``."""
    yt = np.asarray(y_true, dtype=np.int32)
    ys = np.asarray(y_scores, dtype=np.float64)
    preds = (ys >= threshold).astype(np.int32)

    tp = int(((preds == 1) & (yt == 1)).sum())
    fp = int(((preds == 1) & (yt == 0)).sum())
    tn = int(((preds == 0) & (yt == 0)).sum())
    fn = int(((preds == 0) & (yt == 1)).sum())

    total = max(tp + fp + tn + fn, 1)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    far = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    frr = fn / (fn + tp) if (fn + tp) > 0 else 0.0

    return {
        "threshold": round(float(threshold), 6),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "accuracy": round((tp + tn) / total, 6),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "far": round(far, 6),
        "frr": round(frr, 6),
    }


def stratified_bootstrap_ci(
    y_true: np.ndarray,
    y_scores: np.ndarray,
    metric_fn: Callable[[np.ndarray, np.ndarray], float],
    n_boot: int = 500,
    seed: int = 42,
) -> Optional[tuple[float, float]]:
    """Compute stratified bootstrap 95% confidence interval ``(lo, hi)``."""
    if n_boot <= 0:
        return None
    yt, ys = _validate_binary_inputs(y_true, y_scores)
    pos_idx = np.where(yt == 1)[0]
    neg_idx = np.where(yt == 0)[0]
    if len(pos_idx) < 2 or len(neg_idx) < 2:
        return None

    rng = np.random.default_rng(seed)
    vals = np.empty(n_boot, dtype=np.float64)
    for i in range(n_boot):
        p_sample = rng.choice(pos_idx, size=len(pos_idx), replace=True)
        n_sample = rng.choice(neg_idx, size=len(neg_idx), replace=True)
        idx = np.concatenate([n_sample, p_sample])
        vals[i] = metric_fn(yt[idx], ys[idx])

    lo, hi = np.percentile(vals, [2.5, 97.5])
    return round(float(lo), 6), round(float(hi), 6)


def summarize_latency(scores: list[ClipScore]) -> dict[str, float]:
    """Summarize latency percentiles (ms) and mean real-time factor."""
    pre = np.array([s.preprocess_ms for s in scores], dtype=np.float64)
    inf = np.array([s.inference_ms for s in scores], dtype=np.float64)
    tot = np.array([s.total_ms for s in scores], dtype=np.float64)
    rtf = np.array([s.rtf for s in scores], dtype=np.float64)
    return {
        "n_clips": float(len(scores)),
        "preprocess_mean_ms": round(float(np.mean(pre)), 3),
        "preprocess_p95_ms": round(float(np.percentile(pre, 95)), 3),
        "inference_mean_ms": round(float(np.mean(inf)), 3),
        "inference_p95_ms": round(float(np.percentile(inf, 95)), 3),
        "total_mean_ms": round(float(np.mean(tot)), 3),
        "total_p50_ms": round(float(np.percentile(tot, 50)), 3),
        "total_p95_ms": round(float(np.percentile(tot, 95)), 3),
        "total_p99_ms": round(float(np.percentile(tot, 99)), 3),
        "mean_rtf": round(float(np.mean(rtf)), 6),
    }


def _summarize_group(
    scores: list[ClipScore],
    n_boot: int,
) -> dict[str, Any]:
    labeled = [s for s in scores if s.label is not None]
    y_true = np.array([s.label for s in labeled], dtype=np.int32)
    y_scores = np.array([s.prob_ai for s in labeled], dtype=np.float64)
    n_pos = int((y_true == 1).sum())
    n_neg = int((y_true == 0).sum())

    if n_pos == 0 or n_neg == 0:
        return {
            "n_total": len(labeled),
            "n_positive": n_pos,
            "n_negative": n_neg,
            "mean_prob_ai": round(float(np.mean(y_scores)), 6) if len(y_scores) else None,
            "note": "single-class group (EER/AUC unavailable)",
        }

    eer_exact, eer_thr = compute_exact_eer(y_true, y_scores)
    return {
        "n_total": len(labeled),
        "n_positive": n_pos,
        "n_negative": n_neg,
        "eer_exact": eer_exact,
        "eer_threshold": eer_thr,
        "eer_ci95": stratified_bootstrap_ci(
            y_true, y_scores, lambda yt, ys: compute_exact_eer(yt, ys)[0], n_boot=n_boot
        ),
        "roc_auc": compute_roc_auc(y_true, y_scores),
        "pr_auc": compute_pr_auc(y_true, y_scores),
        "at_thresh_sus": compute_confusion(y_true, y_scores, THRESH_SUS),
    }


def summarize_evaluation(
    scores: list[ClipScore],
    n_boot: int = 500,
) -> dict[str, Any]:
    """Build full evaluation report dict for one ``(codec, mode)`` slice."""
    labeled = [s for s in scores if s.label is not None]
    y_true = np.array([s.label for s in labeled], dtype=np.int32)
    y_scores = np.array([s.prob_ai for s in labeled], dtype=np.float64)
    _validate_binary_inputs(y_true, y_scores)

    n_pos = int((y_true == 1).sum())
    n_neg = int((y_true == 0).sum())
    eer_exact, eer_thr = compute_exact_eer(y_true, y_scores)
    grid_res = compute_eer(y_true, y_scores)
    calibrated = calibrate_thresholds(y_true, y_scores)

    warnings: list[str] = []
    if n_pos < 30 or n_neg < 30:
        warnings.append(
            f"Small evaluation set (n_ai={n_pos}, n_human={n_neg}); "
            "confidence intervals will be wide — do not quote on a resume without a larger held-out set."
        )

    operating_points = {
        "uncertain_0.40": compute_confusion(y_true, y_scores, THRESH_UNCERTAIN),
        "synthetic_eer_0.5055": compute_confusion(y_true, y_scores, EER_THRESHOLD),
        "suspicious_0.60": compute_confusion(y_true, y_scores, THRESH_SUS),
        "high_0.80": compute_confusion(y_true, y_scores, THRESH_HIGH),
        "exact_eer": compute_confusion(y_true, y_scores, eer_thr),
    }

    by_language: dict[str, dict[str, Any]] = {}
    for lang in sorted({s.language for s in labeled if s.language}):
        by_language[lang] = _summarize_group(
            [s for s in labeled if s.language == lang], n_boot=n_boot
        )

    by_source: dict[str, dict[str, Any]] = {}
    for src in sorted({s.source for s in labeled if s.source}):
        by_source[src] = _summarize_group(
            [s for s in labeled if s.source == src], n_boot=n_boot
        )

    return {
        "n_total": len(labeled),
        "n_positive": n_pos,
        "n_negative": n_neg,
        "eer_exact": eer_exact,
        "eer_exact_threshold": eer_thr,
        "eer_exact_ci95": stratified_bootstrap_ci(
            y_true, y_scores, lambda yt, ys: compute_exact_eer(yt, ys)[0], n_boot=n_boot
        ),
        "eer_grid": grid_res.eer,
        "eer_grid_threshold": grid_res.threshold,
        "roc_auc": compute_roc_auc(y_true, y_scores),
        "roc_auc_ci95": stratified_bootstrap_ci(
            y_true, y_scores, compute_roc_auc, n_boot=n_boot
        ),
        "pr_auc": compute_pr_auc(y_true, y_scores),
        "brier_score": compute_brier_score(y_true, y_scores),
        "calibrated_thresholds": asdict(calibrated),
        "operating_points": operating_points,
        "latency": summarize_latency(scores),
        "by_language": by_language,
        "by_source": by_source,
        "warnings": warnings,
    }


# ── Formatting helpers ────────────────────────────────────────────────────


def format_markdown_summary(
    eval_results: dict[str, dict[str, Any]],
) -> str:
    """Format labeled evaluation results as a Markdown table."""
    lines = [
        "| Slice | N (Human / AI) | EER (95% CI) | ROC-AUC | PR-AUC | F1 @0.60 | FAR / FRR @0.60 | Brier | p95 ms | RTF |",
        "|-------|----------------|--------------|---------|--------|----------|-----------------|-------|--------|-----|",
    ]
    for key, r in eval_results.items():
        eer_pct = r["eer_exact"] * 100.0
        ci = r["eer_exact_ci95"]
        eer_str = (
            f"{eer_pct:.2f}% ({ci[0] * 100:.2f}–{ci[1] * 100:.2f}%)"
            if ci
            else f"{eer_pct:.2f}%"
        )
        op = r["operating_points"]["suspicious_0.60"]
        lat = r["latency"]
        lines.append(
            f"| `{key}` | {r['n_total']} ({r['n_negative']} / {r['n_positive']}) "
            f"| {eer_str} | {r['roc_auc']:.4f} | {r['pr_auc']:.4f} "
            f"| {op['f1']:.4f} | {op['far'] * 100:.1f}% / {op['frr'] * 100:.1f}% "
            f"| {r['brier_score']:.4f} | {lat['total_p95_ms']:.2f} | {lat['mean_rtf']:.4f} |"
        )
    return "\n".join(lines)


def _print_diagnostic_report(
    samples_results: list[tuple[EvalSample, dict[str, ClipScore], ClipScore]],
) -> None:
    print("\n=== Hahlou Diagnostic Inference Report (Unlabeled) ===")
    print("Note: EER/ROC-AUC/F1 require labeled human (0) + AI (1) audio via --dataset-dir or --manifest.\n")

    for sample, codec_scores, sw_score in samples_results:
        clean = codec_scores.get("clean")
        if clean is None:
            continue
        print(f"File: {sample.path}")
        print(
            f"  Duration: {clean.duration_s:.3f} s | RMS: {clean.rms:.5f} "
            f"| Decoder: {clean.decoder}"
        )
        print(
            f"  First-3s score: prob_ai={clean.prob_ai:.6f} ({clean.verdict} — {clean.risk_band})"
        )
        print(
            f"  First-3s latency: preprocess={clean.preprocess_ms:.2f} ms, "
            f"onnx={clean.inference_ms:.2f} ms, total={clean.total_ms:.2f} ms, RTF={clean.rtf:.5f}"
        )
        print(
            f"  Sliding-window ({sw_score.n_windows} win, hop={STREAM_HOP_S:.1f}s): "
            f"max prob_ai={sw_score.prob_ai:.6f} ({sw_score.verdict})"
        )
        for w in sw_score.windows:
            sil_tag = " [silence]" if w.is_silence else ""
            print(
                f"    [{w.start_s:5.2f}s - {w.end_s:5.2f}s] rms={w.rms:.5f}{sil_tag} "
                f"prob_ai={w.prob_ai:.6f}"
            )
        if len(codec_scores) > 1:
            print("  Codec robustness drift (vs clean first-3s):")
            for cname, cs in codec_scores.items():
                if cname == "clean":
                    continue
                delta = cs.prob_ai - clean.prob_ai
                print(
                    f"    {cname:11s}: prob_ai={cs.prob_ai:.6f} (delta={delta:+.6f}) "
                    f"| {cs.verdict} | {cs.total_ms:.2f} ms"
                )
        print()


# ── Runner ────────────────────────────────────────────────────────────────


def _run_benchmark(args: argparse.Namespace) -> int:
    session, err = load_model(args.model)
    if session is None:
        print(f"ERROR: Could not load ONNX model ({args.model}): {err}", file=sys.stderr)
        print("Refusing to benchmark random fallback mode.", file=sys.stderr)
        return 1

    print(f"Loaded model: {args.model}")
    calibrator: Optional[PlattCalibrator] = None
    if args.calibration:
        calibrator = PlattCalibrator.load(args.calibration)
        if calibrator is None:
            print(f"ERROR: Could not load calibration artifact: {args.calibration}", file=sys.stderr)
            return 1
        print(
            f"Loaded calibration: {args.calibration} "
            f"(scale={calibrator.scale}, bias={calibrator.bias}, mode={calibrator.scoring_mode})"
        )
    warmup_session(session, args.warmup)

    codecs = [c.strip().lower() for c in args.codecs.split(",") if c.strip()]
    if "clean" not in codecs:
        codecs.insert(0, "clean")

    # Select mode(s)
    if args.input:
        samples = collect_audio_paths(Path(args.input))
        diag_outputs: list[tuple[EvalSample, dict[str, ClipScore], ClipScore]] = []
        json_records: list[dict[str, Any]] = []

        for sample in samples:
            raw_bytes = sample.path.read_bytes()
            clean_y, decoder = decode_audio_for_eval(raw_bytes, sample.path.suffix)
            codec_scores: dict[str, ClipScore] = {}
            for cname in codecs:
                if cname == "clean":
                    y_c, dec_c = clean_y, decoder
                else:
                    try:
                        enc_bytes, enc_ext = transcode_audio_bytes(clean_y, SAMPLE_RATE, cname)
                        y_c, dec_c = decode_audio_for_eval(enc_bytes, enc_ext)
                    except Exception as exc:
                        print(f"  WARN: Skipping codec '{cname}' for {sample.path}: {exc}")
                        continue
                cs = score_pcm(
                    session, y_c, sample, codec=cname, decoder=dec_c, mode="first_3s", hop_s=args.hop_s
                )
                codec_scores[cname] = cs
                json_records.append(asdict(cs))

            sw_score = score_pcm(
                session,
                clean_y,
                sample,
                codec="clean",
                decoder=decoder,
                mode="multi_window_max",
                hop_s=args.hop_s,
            )
            diag_outputs.append((sample, codec_scores, sw_score))

        _print_diagnostic_report(diag_outputs)
        if args.output_json:
            payload = {
                "mode": "diagnostic",
                "model": args.model,
                "metrics_note": "Unlabeled diagnostic run — EER/ROC-AUC/F1 require labeled human + AI audio.",
                "records": json_records,
                "sliding_window": [asdict(sw) for _, _, sw in diag_outputs],
            }
            out_path = Path(args.output_json)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(f"Wrote JSON diagnostic report to {out_path}")
        return 0

    # Labeled evaluation mode
    if args.dataset_dir:
        samples = load_dataset_from_dir(Path(args.dataset_dir))
    else:
        samples = load_dataset_from_manifest(Path(args.manifest))

    modes = (
        ["first_3s", "multi_window_max", "multi_window_mean"]
        if args.compare_modes
        else [args.mode]
    )

    all_eval: dict[str, dict[str, Any]] = {}
    all_errors: list[dict[str, str]] = []
    all_records: list[dict[str, Any]] = []

    for mode in modes:
        for cname in codecs:
            slice_key = f"{cname}:{mode}"
            slice_scores: list[ClipScore] = []
            for sample in samples:
                try:
                    raw_bytes = sample.path.read_bytes()
                    clean_y, decoder = decode_audio_for_eval(raw_bytes, sample.path.suffix)
                    if cname == "clean":
                        y_c, dec_c = clean_y, decoder
                    else:
                        enc_bytes, enc_ext = transcode_audio_bytes(clean_y, SAMPLE_RATE, cname)
                        y_c, dec_c = decode_audio_for_eval(enc_bytes, enc_ext)
                    cs = score_pcm(
                        session,
                        y_c,
                        sample,
                        codec=cname,
                        decoder=dec_c,
                        mode=mode,
                        hop_s=args.hop_s,
                        calibrator=calibrator,
                    )
                    slice_scores.append(cs)
                    all_records.append(asdict(cs))
                except Exception as exc:
                    all_errors.append({"slice": slice_key, "path": str(sample.path), "error": str(exc)})

            if not slice_scores:
                print(f"WARN: No samples succeeded for slice '{slice_key}'.", file=sys.stderr)
                continue
            try:
                all_eval[slice_key] = summarize_evaluation(slice_scores, n_boot=args.bootstrap)
            except ValueError as exc:
                print(f"ERROR: Slice '{slice_key}' cannot compute metrics: {exc}", file=sys.stderr)
                return 2

    if not all_eval:
        print("ERROR: No evaluation slices produced results.", file=sys.stderr)
        return 1

    md_table = format_markdown_summary(all_eval)
    print("\n=== Hahlou Labeled Evaluation Results ===\n")
    print(md_table)
    for key, r in all_eval.items():
        for w in r["warnings"]:
            print(f"\nWARNING [{key}]: {w}")
    if all_errors:
        print(f"\nSkipped {len(all_errors)} errored clip evaluations.")

    if args.output_json:
        out_json = Path(args.output_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps(
                {
                    "mode": "evaluation",
                    "model": args.model,
                    "codecs": codecs,
                    "scoring_modes": modes,
                    "summary": all_eval,
                    "errors": all_errors,
                    "records": all_records,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\nWrote JSON report to {out_json}")

    if args.output_md:
        out_md = Path(args.output_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md_table + "\n", encoding="utf-8")
        print(f"Wrote Markdown table to {out_md}")

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Hahlou genuine audio deepfake benchmark & diagnostic runner."
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument(
        "--input",
        help="Single audio file or directory for unlabeled diagnostic scoring.",
    )
    src_group.add_argument(
        "--dataset-dir",
        help="Labeled dataset folder containing human/ and ai/ subdirectories.",
    )
    src_group.add_argument(
        "--manifest",
        help="CSV manifest with columns: path,label[,language,source,split].",
    )
    parser.add_argument("--model", default=MODEL_PATH, help="Path to ONNX model.")
    parser.add_argument(
        "--codecs",
        default=",".join(DEFAULT_CODECS),
        help="Comma-separated codecs (clean,flac,ogg_vorbis,ogg_opus,mp3).",
    )
    parser.add_argument(
        "--mode",
        default="first_3s",
        choices=(
            "first_3s",
            "multi_window_max",
            "multi_window_mean",
            "robust_median_logit",
            "robust_mean_logit",
            "dual_view_logit",
        ),
        help="Scoring mode for labeled evaluation.",
    )
    parser.add_argument(
        "--calibration",
        help="Optional path to Platt calibrator JSON (e.g., models/calibration.json).",
    )
    parser.add_argument(
        "--compare-modes",
        action="store_true",
        help="Evaluate first_3s, multi_window_max, and multi_window_mean together.",
    )
    parser.add_argument(
        "--hop-s",
        type=float,
        default=STREAM_HOP_S,
        help="Sliding-window hop in seconds (default: config.STREAM_HOP_S).",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=5,
        help="Number of warmup ONNX runs before measuring latency.",
    )
    parser.add_argument(
        "--bootstrap",
        type=int,
        default=500,
        help="Stratified bootstrap resamples for 95%% CIs (0 to disable).",
    )
    parser.add_argument("--output-json", help="Path to save full JSON report.")
    parser.add_argument("--output-md", help="Path to save Markdown summary table.")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return _run_benchmark(args)


if __name__ == "__main__":
    raise SystemExit(main())
