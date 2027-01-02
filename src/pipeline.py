"""
src/pipeline.py — Public façade re-exporting all pipeline symbols.

Import from here for a stable API surface:

    from src.pipeline import (
        _decode_audio_bytes,
        preprocess_audio,
        load_model,
        run_inference,
        classify,
        load_history,
        save_to_history,
        clear_history,
    )

The internal split (audio_io / features / model / classify / history) is an
implementation detail — consumers only need to know this module.

Streaming support
-----------------
The :class:`StreamPipeline` class enables real-time, chunk-based inference.
Feed it arbitrary-length PCM chunks via :meth:`write`; it maintains a
pre-allocated contiguous float32 buffer and slides a 3.0-second window
with a 1.0-second hop, yielding one prediction per hop.

Buffer implementation note
--------------------------
The internal buffer uses a doubling contiguous NumPy float32 array with
read/write cursors and in-place compaction.  This avoids both per-sample
Python float boxing and the per-chunk ``np.concatenate`` reallocation
overhead on live audio streams.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, List, Optional

import numpy as np

from src.audio_io import _decode_audio_bytes  # noqa: F401
from src.classify import classify              # noqa: F401
from src.config import (                      # noqa: F401
    DURATION,
    HOP_LENGTH,
    HISTORY_COLS,
    HISTORY_FILE,
    MIN_DURATION,
    MODEL_PATH,
    N_FFT,
    N_MELS,
    NOISE_SNR_THRESHOLD_DB,
    SAMPLE_RATE,
    STREAM_HOP_SAMPLES,
    STREAM_HOP_S,
    STREAM_WINDOW_SAMPLES,
    STREAM_WINDOW_S,
    THRESH_HIGH,
    THRESH_SUS,
    THRESH_UNCERTAIN,
    VAD_RMS_THRESHOLD,
)
from src.features import preprocess_audio, preprocess_audio_array  # noqa: F401
from src.model import (                        # noqa: F401
    get_cached_session,
    load_model,
    run_inference,
)
from src.scoring import (                      # noqa: F401
    adaptive_denoise,
    detect_regime,
    estimate_highband_ratio,
    estimate_snr_db,
)

SNR_GATE_THRESHOLD_DB: float = NOISE_SNR_THRESHOLD_DB
_NARROWBAND_CODEC_PROFILES = frozenset({"telephony_8k", "mulaw", "alaw", "amr_nb"})


# ── Streaming pipeline ────────────────────────────────────────────────────


@dataclass
class WindowResult:
    """Result of inference on a single sliding window."""

    window_index: int
    """0-based index of this window among all windows emitted so far."""

    prob_ai: float
    """P(AI-generated) ∈ [0, 1] for this window."""

    verdict: str
    """Human-readable verdict (e.g. ``"AI-Generated"``, ``"Human"``)."""

    risk_band: str
    """Full risk-band description."""

    risk_css: str
    """CSS class name for UI styling."""

    is_silence: bool = False
    """True when the window was skipped by the RMS silence gate."""

    latency_ms: float = 0.0
    """End-to-end processing latency for this window in milliseconds."""

    regime: str = "wideband_clean"
    """Detected acoustic regime for condition-aware calibration."""


@dataclass
class StreamPipeline:
    """
    Stateful streaming pipeline with a pre-allocated buffer and sliding window.

    Maintains a contiguous float32 PCM buffer (16 kHz mono) and slides a
    **3.0-second window** (default 48 000 samples) with a **1.0-second hop**
    (default 16 000 samples) over incoming audio chunks.

    Buffer design
    -------------
    Uses a doubling NumPy float32 buffer with ``_read_pos`` / ``_write_pos``
    cursors and in-place compaction so appends are O(1) amortized with no
    per-chunk ``np.concatenate`` allocation or Python float boxing.

    Usage::

        sp = StreamPipeline()
        # or bring your own ONNX session:
        sp = StreamPipeline(session=my_session)

        for chunk in audio_source:
            results = sp.write(chunk)
            for r in results:
                print(r.window_index, r.prob_ai, r.verdict)

        # flush any remaining full window at the end:
        results = sp.flush()

    Parameters
    ----------
    session : optional
        Pre-loaded ONNX session.  When *None* (default), inference runs
        in random-fallback mode (same as ``run_inference(None, …)``).
    window_samples : int
        Number of samples per analysis window.  Default 48 000 (3 s @ 16 kHz).
    hop_samples : int
        Number of samples to advance between windows.  Default 16 000 (1 s).
    """

    session: Optional[Any] = None
    window_samples: int = STREAM_WINDOW_SAMPLES
    hop_samples: int = STREAM_HOP_SAMPLES
    vad_rms_threshold: float = VAD_RMS_THRESHOLD
    enable_adaptive_denoise: bool = False
    codec_profile: Optional[str] = None

    # ── internal state (not constructor args) ─────────────────────────────
    _buffer: np.ndarray = field(init=False)
    _read_pos: int = field(default=0, init=False)
    _write_pos: int = field(default=0, init=False)
    _window_count: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self._buffer = np.empty(max(self.window_samples * 2, 1), dtype=np.float32)
        self._read_pos = 0
        self._write_pos = 0

    # ── public API ────────────────────────────────────────────────────────

    def write(self, chunk: np.ndarray) -> List[WindowResult]:
        """
        Append a chunk of PCM samples and run inference on any new full windows.
        """
        arr = np.asarray(chunk, dtype=np.float32).ravel()
        if arr.size == 0:
            return []

        self._append(arr)
        return self._drain_windows()

    def flush(self) -> List[WindowResult]:
        """
        Process any remaining samples that form a complete window.
        """
        return self._drain_windows(limit=1)

    def reset(self) -> None:
        """Clear the internal buffer and reset window counter."""
        self._read_pos = 0
        self._write_pos = 0
        self._window_count = 0

    @property
    def total_windows(self) -> int:
        """Number of windows processed so far."""
        return self._window_count

    @property
    def buffered_samples(self) -> int:
        """Number of PCM samples currently in the buffer."""
        return self._write_pos - self._read_pos

    # ── internal helpers ──────────────────────────────────────────────────

    def _compact(self) -> None:
        """Shift unread samples to index 0 in place."""
        unread = self._write_pos - self._read_pos
        if unread > 0 and self._read_pos > 0:
            self._buffer[:unread] = self._buffer[self._read_pos:self._write_pos]
        self._read_pos = 0
        self._write_pos = unread

    def _append(self, arr: np.ndarray) -> None:
        """Append samples using in-place compaction and amortized doubling."""
        n = int(arr.size)
        if self._write_pos + n > self._buffer.size:
            self._compact()
            needed = self._write_pos + n
            if needed > self._buffer.size:
                new_cap = max(self._buffer.size * 2, needed, self.window_samples * 2)
                new_buf = np.empty(new_cap, dtype=np.float32)
                if self._write_pos > 0:
                    new_buf[:self._write_pos] = self._buffer[:self._write_pos]
                self._buffer = new_buf

        self._buffer[self._write_pos:self._write_pos + n] = arr
        self._write_pos += n

    def _drain_windows(self, limit: Optional[int] = None) -> List[WindowResult]:
        """Extract and process full windows from ``_buffer`` in contiguous views."""
        results: List[WindowResult] = []

        while self._write_pos - self._read_pos >= self.window_samples:
            window = self._buffer[self._read_pos:self._read_pos + self.window_samples]
            results.append(self._process_window(window))
            remaining = self._write_pos - self._read_pos
            self._read_pos += min(self.hop_samples, remaining)
            if limit is not None and len(results) >= limit:
                break

        if self._read_pos == self._write_pos:
            self._read_pos = 0
            self._write_pos = 0
        elif self._read_pos >= self._buffer.size // 2:
            self._compact()
        return results

    def _process_window(self, window: np.ndarray) -> WindowResult:
        """Gate silence via RMS energy, then extract features, infer, and classify."""
        t0 = time.perf_counter()
        idx = self._window_count
        self._window_count += 1

        if self.vad_rms_threshold > 0.0:
            rms = float(np.sqrt(np.mean(np.square(window))))
            if rms < self.vad_rms_threshold:
                return WindowResult(
                    window_index=idx,
                    prob_ai=0.0,
                    verdict="Human",
                    risk_band="LOW RISK — silence / no speech",
                    risk_css="risk-low",
                    is_silence=True,
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                )

        snr_db = estimate_snr_db(window, sr=SAMPLE_RATE)
        proc_window = window
        if self.enable_adaptive_denoise and snr_db < SNR_GATE_THRESHOLD_DB:
            proc_window, _, _ = adaptive_denoise(window, sr=SAMPLE_RATE)

        _, mel_tensor, _ = preprocess_audio_array(
            proc_window, target_duration=STREAM_WINDOW_S
        )
        prob_ai = run_inference(self.session, mel_tensor)
        verdict, risk_band, risk_css = classify(prob_ai)
        highband_ratio = estimate_highband_ratio(window, sr=SAMPLE_RATE)
        regime = detect_regime(snr_db, highband_ratio)
        if (
            self.codec_profile is not None
            and self.codec_profile.strip().lower() in _NARROWBAND_CODEC_PROFILES
            and snr_db >= SNR_GATE_THRESHOLD_DB
        ):
            regime = "narrowband_8k"
        return WindowResult(
            window_index=idx,
            prob_ai=prob_ai,
            verdict=verdict,
            risk_band=risk_band,
            risk_css=risk_css,
            is_silence=False,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            regime=regime,
        )
