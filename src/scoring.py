"""
src/scoring.py — Noise-adaptive dual-view log-odds scoring & Platt calibration.

Pure, side-effect-free primitives shared between the FastAPI backend
(``api/main.py``) and the benchmark/calibration scripts (``src/benchmark.py``,
``src/calibrate_model.py``).

Why this exists
---------------
Real held-out benchmarking (``google/fleurs`` test + ``vdivyasharma/IndicSynth``)
revealed three failure modes in naive ``first_3s`` batch scoring:
  1. Silent/music lead-ins > 3 s collapse ``first_3s`` to ~50% EER.
  2. 15 dB additive noise collapses raw mel scoring to ~50% EER.
  3. Out-of-distribution logits shift sharply negative, so raw probabilities
     cluster near 0.0004–0.02 and miss ~98% of unseen AI clips at ``0.60``.

Fix (without retraining weights):
  - RMS-VAD sliding-window log-odds pooling (``median_logit`` / ``mean_logit``)
  - Training-free SNR estimator gating STFT spectral gating + 80–4000 Hz
    speech-core Butterworth bandpass on noisy inputs
  - Optional 2-parameter Platt calibrator ``sigma(a * logit(p) + b)`` fitted
    strictly on a disjoint validation split (``models/calibration.json``).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

import librosa
import numpy as np
from scipy.signal import butter, sosfiltfilt

from src.config import (
    DURATION,
    HOP_LENGTH,
    LOGIT_EPS,
    MIN_DURATION,
    N_FFT,
    NOISE_SNR_THRESHOLD_DB,
    SAMPLE_RATE,
    SPEECH_BAND_HIGH_HZ,
    SPEECH_BAND_LOW_HZ,
    SPECTRAL_GATE_FLOOR,
    SPECTRAL_GATE_STRENGTH,
    STREAM_HOP_S,
    STREAM_WINDOW_S,
    VAD_RMS_THRESHOLD,
)
from src.features import _mel_to_tensor, _pad_or_trim
from src.model import run_inference

# Cache Butterworth SOS coefficients per (sr, lo, hi) so repeated calls are free.
_SOS_CACHE: dict[tuple[int, float, float], np.ndarray] = {}


# ── Logit math ────────────────────────────────────────────────────────────


def logit(p: float, eps: float = LOGIT_EPS) -> float:
    """Numerically safe log-odds ``log(p / (1 - p))``."""
    val = float(p)
    if not math.isfinite(val):
        val = 0.5
    clamped = min(max(val, eps), 1.0 - eps)
    return math.log(clamped / (1.0 - clamped))


def sigmoid(z: float) -> float:
    """Numerically safe logistic sigmoid."""
    val = float(z)
    if not math.isfinite(val):
        return 0.5
    clamped = max(min(val, 30.0), -30.0)
    return 1.0 / (1.0 + math.exp(-clamped))


def pool_logits(probs: list[float], method: str = "median_logit") -> float:
    """Aggregate window probabilities using log-odds or probability pooling."""
    if not probs:
        return 0.0
    if method == "first":
        return float(probs[0])
    if method == "mean_prob":
        return float(np.mean(probs))
    if method == "max_prob":
        return float(np.max(probs))
    if method == "mean_logit":
        return sigmoid(float(np.mean([logit(p) for p in probs])))
    if method == "median_logit":
        return sigmoid(float(np.median([logit(p) for p in probs])))
    raise ValueError(
        f"Unsupported pooling method '{method}'. "
        "Choose from: first, mean_prob, max_prob, mean_logit, median_logit"
    )


# ── Training-free SNR estimation & noise-adaptive DSP ─────────────────────


def estimate_snr_db(y: np.ndarray, sr: int = SAMPLE_RATE) -> float:
    """
    Estimate signal-to-noise ratio (dB) from frame RMS percentiles (p90 / p15).

    Uses 25 ms frames with 10 ms hop on non-empty audio. On clean read speech,
    silent pauses give a low p15 floor (typically > 25 dB SNR). On 15 dB white
    noise, p15 rises sharply so estimated SNR drops below ~18 dB.
    """
    arr = np.asarray(y, dtype=np.float32)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return 0.0
    frame_len = max(int(sr * 0.025), 64)
    hop_len = max(int(sr * 0.010), 32)
    if arr.size < frame_len:
        return 0.0
    rms = librosa.feature.rms(y=arr, frame_length=frame_len, hop_length=hop_len)[0]
    if rms.size < 4:
        return 0.0
    noise_floor = max(float(np.percentile(rms, 15)), 1e-6)
    speech_level = max(float(np.percentile(rms, 90)), noise_floor)
    return float(20.0 * math.log10(speech_level / noise_floor))


def spectral_gate(
    y: np.ndarray,
    strength: float = SPECTRAL_GATE_STRENGTH,
    floor_ratio: float = SPECTRAL_GATE_FLOOR,
) -> np.ndarray:
    """
    Training-free STFT soft spectral subtraction / Wiener-like noise gate.

    Estimates the stationary per-bin magnitude floor from the 15th percentile
    across time frames and attenuates bins near or below that floor while
    preserving phase.
    """
    arr = np.asarray(y, dtype=np.float32)
    if arr.size == 0:
        return arr
    stft = librosa.stft(arr, n_fft=N_FFT, hop_length=HOP_LENGTH)
    mag = np.abs(stft)
    phase = np.exp(1j * np.angle(stft))
    noise_est = np.percentile(mag, 15, axis=1, keepdims=True)
    gain = np.maximum((mag - strength * noise_est) / np.maximum(mag, 1e-8), floor_ratio)
    out = librosa.istft(gain * mag * phase, hop_length=HOP_LENGTH, length=len(arr))
    return np.clip(np.asarray(out, dtype=np.float32), -1.0, 1.0)


def speech_core_bandpass(
    y: np.ndarray,
    lo_hz: float = SPEECH_BAND_LOW_HZ,
    hi_hz: float = SPEECH_BAND_HIGH_HZ,
    sr: int = SAMPLE_RATE,
) -> np.ndarray:
    """Apply zero-phase 4th-order Butterworth bandpass focused on core speech frequencies."""
    arr = np.asarray(y, dtype=np.float32)
    if arr.size < 64:
        return arr
    nyq = sr / 2.0
    eff_hi = min(hi_hz, nyq - 50.0)
    eff_lo = max(10.0, min(lo_hz, eff_hi - 50.0))
    key = (int(sr), float(eff_lo), float(eff_hi))
    sos = _SOS_CACHE.get(key)
    if sos is None:
        sos = butter(4, [eff_lo, eff_hi], btype="bandpass", fs=sr, output="sos")
        _SOS_CACHE[key] = sos
    filtered = sosfiltfilt(sos, arr)
    return np.clip(np.asarray(filtered, dtype=np.float32), -1.0, 1.0)


def adaptive_denoise(
    y: np.ndarray,
    sr: int = SAMPLE_RATE,
    snr_threshold_db: float = NOISE_SNR_THRESHOLD_DB,
    force_mode: str = "auto",
) -> tuple[np.ndarray, float, bool]:
    """
    Conditionally apply spectral gating + speech-core bandpass on noisy audio.

    Returns ``(processed_pcm, estimated_snr_db, denoising_applied)``.
    """
    snr_db = estimate_snr_db(y, sr=sr)
    if force_mode == "off":
        return np.asarray(y, dtype=np.float32), snr_db, False
    if force_mode == "always" or (force_mode == "auto" and snr_db < snr_threshold_db):
        gated = spectral_gate(y)
        return speech_core_bandpass(gated, sr=sr), snr_db, True
    if force_mode == "auto":
        return np.asarray(y, dtype=np.float32), snr_db, False
    raise ValueError(f"Unsupported force_mode '{force_mode}'. Use: off, auto, always.")


# ── Platt / Temperature Calibration ───────────────────────────────────────


def estimate_highband_ratio(y: np.ndarray, sr: int = SAMPLE_RATE) -> float:
    """
    Estimate upper-band (4.2–7.9 kHz) to speech-core (0.3–4.0 kHz) power ratio.

    Narrowband 8 kHz telephony (Nyquist = 4 kHz) collapses energy above 4.2 kHz
    toward zero, cleanly separating narrowband from wideband speech.
    """
    arr = np.asarray(y, dtype=np.float32)
    if arr.size < 256 or not np.all(np.isfinite(arr)):
        return 1.0
    if sr <= 8400:
        return 0.0
    # Use centered window up to 4 s for fast, stable spectral balance estimate.
    if arr.size > sr * 4:
        mid = arr.size // 2
        half = sr * 2
        arr = arr[mid - half:mid + half]
    spec = np.abs(np.fft.rfft(arr)) ** 2
    freqs = np.fft.rfftfreq(arr.size, d=1.0 / sr)
    core_power = float(np.sum(spec[(freqs >= 300.0) & (freqs <= 4000.0)]))
    high_power = float(np.sum(spec[(freqs >= 4200.0) & (freqs <= min(7900.0, sr / 2.0 - 50.0))]))
    if core_power <= 1e-12:
        return 1.0
    return float(high_power / core_power)


def detect_regime(
    snr_db: float,
    highband_ratio: float,
    snr_threshold_db: float = NOISE_SNR_THRESHOLD_DB,
    narrowband_ratio_threshold: float = 0.002,
) -> str:
    """Classify audio into one of three calibration regimes."""
    if snr_db < snr_threshold_db:
        return "noisy_lt18db"
    if highband_ratio < narrowband_ratio_threshold:
        return "narrowband_8k"
    return "wideband_clean"


@dataclass(frozen=True)
class PlattCalibrator:
    """
    Logistic calibrator fitted strictly on a disjoint validation split.

    Supports both legacy global ``(scale, bias)`` and optional condition-aware
    per-regime ``regimes`` (``wideband_clean``, ``narrowband_8k``, ``noisy_lt18db``).
    """

    scale: float
    bias: float
    scoring_mode: str = "robust_median_logit"
    metadata: dict[str, Any] = field(default_factory=dict)
    regimes: dict[str, dict[str, float]] = field(default_factory=dict)

    def apply(self, raw_prob: float, regime: Optional[str] = None) -> float:
        """Map raw model probability into calibrated ``P(AI) ∈ [0, 1]``."""
        scale, bias = self.scale, self.bias
        if regime and regime in self.regimes:
            cfg = self.regimes[regime]
            if isinstance(cfg, dict) and "scale" in cfg and "bias" in cfg:
                try:
                    r_scale = float(cfg["scale"])
                    r_bias = float(cfg["bias"])
                    if math.isfinite(r_scale) and math.isfinite(r_bias):
                        scale, bias = r_scale, r_bias
                except (TypeError, ValueError):
                    pass
        return float(sigmoid(scale * logit(raw_prob) + bias))

    def save(self, path: str | Path) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        return out

    @classmethod
    def load(cls, path: str | Path) -> Optional["PlattCalibrator"]:
        p = Path(path)
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            scale = float(data["scale"])
            bias = float(data["bias"])
            if not (math.isfinite(scale) and math.isfinite(bias)):
                return None
            raw_regimes = data.get("regimes") or {}
            regimes: dict[str, dict[str, float]] = {}
            if isinstance(raw_regimes, dict):
                for name, cfg in raw_regimes.items():
                    if isinstance(cfg, dict) and "scale" in cfg and "bias" in cfg:
                        try:
                            rs = float(cfg["scale"])
                            rb = float(cfg["bias"])
                        except (TypeError, ValueError):
                            continue
                        if math.isfinite(rs) and math.isfinite(rb):
                            regimes[str(name)] = {"scale": rs, "bias": rb}
            return cls(
                scale=scale,
                bias=bias,
                scoring_mode=str(data.get("scoring_mode", "robust_median_logit")),
                metadata=dict(data.get("metadata") or {}),
                regimes=regimes,
            )
        except Exception:
            return None


# ── Unified robust scoring entrypoint ─────────────────────────────────────


@dataclass(frozen=True)
class RobustScoreResult:
    """Output of :func:`score_audio_robust`."""

    raw_prob_ai: float
    prob_ai: float
    calibrated: bool
    scoring_mode: str
    n_windows: int
    estimated_snr_db: float
    denoised: bool
    window_probs: list[float]
    regime: str = "wideband_clean"


def _window_starts(length: int, win_len: int, hop_len: int) -> list[int]:
    if length <= win_len:
        return [0]
    starts = list(range(0, length - win_len + 1, hop_len))
    last = length - win_len
    if starts[-1] != last:
        starts.append(last)
    return starts


def _score_view(
    session: Any,
    y: np.ndarray,
    pool_method: str,
    hop_s: float,
    vad_rms_threshold: float,
) -> list[float]:
    win_len = int(SAMPLE_RATE * STREAM_WINDOW_S)
    hop_len = max(1, int(SAMPLE_RATE * hop_s))
    starts = _window_starts(len(y), win_len, hop_len)

    active_probs: list[float] = []
    all_probs: list[float] = []
    for st in starts:
        chunk = y[st:st + win_len]
        rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64))))
        if vad_rms_threshold > 0.0 and rms < vad_rms_threshold:
            continue
        _, mel_tensor = _mel_to_tensor(_pad_or_trim(chunk, int(SAMPLE_RATE * DURATION)))
        p = run_inference(session, mel_tensor)
        active_probs.append(p)

    if not active_probs:
        # All windows below VAD threshold — fall back to scoring the first window.
        _, mel_tensor = _mel_to_tensor(_pad_or_trim(y[:win_len], int(SAMPLE_RATE * DURATION)))
        all_probs.append(run_inference(session, mel_tensor))
        return all_probs

    return active_probs


def score_audio_robust(
    session: Any,
    y: np.ndarray,
    mode: str = "robust_median_logit",
    hop_s: float = STREAM_HOP_S,
    vad_rms_threshold: float = VAD_RMS_THRESHOLD,
    snr_threshold_db: float = NOISE_SNR_THRESHOLD_DB,
    calibrator: Optional[PlattCalibrator] = None,
) -> RobustScoreResult:
    """
    Score mono 16 kHz PCM using noise-adaptive log-odds pooling.

    Supported modes:
      - ``robust_median_logit``: SNR-gated denoise + VAD windows + median logit
      - ``robust_mean_logit``:   SNR-gated denoise + VAD windows + mean logit
      - ``dual_view_logit``:     mean of full-band and speech-core denoised logits
    """
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if not np.all(np.isfinite(arr)):
        raise ValueError("Audio contains non-finite samples (NaN or Inf).")
    duration_s = len(arr) / SAMPLE_RATE
    if duration_s < MIN_DURATION:
        raise ValueError(
            f"Audio clip is too short ({duration_s:.2f} s). "
            f"Minimum required duration is {MIN_DURATION} s."
        )
    if hop_s <= 0.0:
        raise ValueError(f"hop_s must be positive, got {hop_s}")

    if mode in ("robust_median_logit", "robust_mean_logit"):
        pool_method = "median_logit" if mode == "robust_median_logit" else "mean_logit"
        proc_y, snr_db, denoised = adaptive_denoise(
            arr, sr=SAMPLE_RATE, snr_threshold_db=snr_threshold_db, force_mode="auto"
        )
        probs = _score_view(session, proc_y, pool_method, hop_s, vad_rms_threshold)
        raw_prob = pool_logits(probs, pool_method)
    elif mode == "dual_view_logit":
        snr_db = estimate_snr_db(arr, sr=SAMPLE_RATE)
        core_y = speech_core_bandpass(spectral_gate(arr), sr=SAMPLE_RATE)
        probs_full = _score_view(session, arr, "median_logit", hop_s, vad_rms_threshold)
        probs_core = _score_view(session, core_y, "median_logit", hop_s, vad_rms_threshold)
        z_full = logit(pool_logits(probs_full, "median_logit"))
        z_core = logit(pool_logits(probs_core, "median_logit"))
        raw_prob = sigmoid(0.5 * (z_full + z_core))
        probs = probs_full
        denoised = True
    else:
        raise ValueError(
            f"Unsupported mode '{mode}'. "
            "Choose from: robust_median_logit, robust_mean_logit, dual_view_logit"
        )

    highband_ratio = estimate_highband_ratio(arr, sr=SAMPLE_RATE)
    regime = detect_regime(snr_db, highband_ratio, snr_threshold_db=snr_threshold_db)
    final_prob = calibrator.apply(raw_prob, regime=regime) if calibrator is not None else raw_prob
    return RobustScoreResult(
        raw_prob_ai=float(raw_prob),
        prob_ai=float(final_prob),
        calibrated=(calibrator is not None),
        scoring_mode=mode,
        n_windows=len(probs),
        estimated_snr_db=round(snr_db, 2),
        denoised=denoised,
        window_probs=[round(float(p), 6) for p in probs],
        regime=regime,
    )
