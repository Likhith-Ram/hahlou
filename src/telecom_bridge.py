"""
src/telecom_bridge.py — Telecom RTP / G.711 Audio & Context Streaming Bridge.

Decodes carrier/SIP/RTP media frames (ITU-T G.711 mu-law, A-law, PCM16, and
float32 PCM) into 16 kHz mono float32 PCM without relying on ``audioop`` (which
was removed in Python 3.14), and bridges audio + optional ASR/transcript turns
through :class:`StreamPipeline`, :class:`PlattCalibrator`, :class:`RiskEngine`,
:class:`CallContextTracker`, and :class:`DecisionFusionEngine`.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Optional, Union

import numpy as np
from scipy.signal import resample_poly

from src.classify import classify
from src.config import SAMPLE_RATE
from src.context_layer import (
    CallContextAnalyzer,
    CallContextTracker,
    ContextAnalysisResult,
)
from src.fusion_engine import DecisionFusionEngine, FusedAssessment
from src.pipeline import StreamPipeline, WindowResult
from src.risk_engine import RiskEngine, RiskState
from src.scoring import PlattCalibrator

try:
    import soxr

    _SOXR_OK = True
except ImportError:
    _SOXR_OK = False


class _Unset:
    """Sentinel distinguishing omitted update arguments from explicit ``None``."""


_UNSET = _Unset()

_SUPPORTED_ENCODINGS = frozenset({"mulaw", "alaw", "pcm16", "pcm_f32"})


def _build_mulaw_lut() -> np.ndarray:
    """Build pure-NumPy 256-entry ITU-T G.711 mu-law → float32 lookup table."""
    lut = np.empty(256, dtype=np.float32)
    bias = 0x84
    for u in range(256):
        u_inv = (~u) & 0xFF
        t = ((u_inv & 0x0F) << 3) + bias
        t <<= (u_inv & 0x70) >> 4
        val = (bias - t) if (u_inv & 0x80) else (t - bias)
        lut[u] = val / 32768.0
    return lut


def _build_alaw_lut() -> np.ndarray:
    """Build pure-NumPy 256-entry ITU-T G.711 A-law → float32 lookup table."""
    lut = np.empty(256, dtype=np.float32)
    for a in range(256):
        x = a ^ 0x55
        t = (x & 0x0F) << 4
        seg = (x & 0x70) >> 4
        if seg == 0:
            t += 8
        elif seg == 1:
            t += 0x108
        else:
            t += 0x108
            t <<= seg - 1
        val = t if (x & 0x80) else -t
        lut[a] = val / 32768.0
    return lut


_MULAW_LUT: np.ndarray = _build_mulaw_lut()
_ALAW_LUT: np.ndarray = _build_alaw_lut()


def decode_rtp_pcm(
    payload: bytes,
    encoding: str = "mulaw",
    sample_rate: int = 8000,
) -> np.ndarray:
    """
    Decode raw RTP/telephony audio bytes to 16 kHz mono float32 PCM in ``[-1.0, 1.0]``.

    Supported encodings:
      - ``"mulaw"``: ITU-T G.711 mu-law (8-bit samples)
      - ``"alaw"``: ITU-T G.711 A-law (8-bit samples)
      - ``"pcm16"``: signed 16-bit little-endian linear PCM
      - ``"pcm_f32"``: IEEE-754 32-bit little-endian float PCM

    Raises
    ------
    ValueError
        If payload is empty, encoding is unsupported, sample_rate is invalid,
        byte alignment is malformed, or decoded samples are non-finite.
    """
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise ValueError("Audio payload must be bytes-like.")
    buf = bytes(payload)
    if len(buf) == 0:
        raise ValueError("Audio payload must not be empty.")
    if sample_rate <= 0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate}")

    enc = encoding.strip().lower() if isinstance(encoding, str) else ""
    if enc not in _SUPPORTED_ENCODINGS:
        raise ValueError(
            f"Unsupported RTP encoding '{encoding}'. "
            f"Choose from: {sorted(_SUPPORTED_ENCODINGS)}"
        )

    if enc == "mulaw":
        indices = np.frombuffer(buf, dtype=np.uint8)
        pcm = _MULAW_LUT[indices].copy()
    elif enc == "alaw":
        indices = np.frombuffer(buf, dtype=np.uint8)
        pcm = _ALAW_LUT[indices].copy()
    elif enc == "pcm16":
        if len(buf) % 2 != 0:
            raise ValueError(
                f"pcm16 payload length ({len(buf)}) must be a multiple of 2 bytes."
            )
        pcm = np.frombuffer(buf, dtype=np.dtype("<i2")).astype(np.float32) / 32768.0
    else:  # pcm_f32
        if len(buf) % 4 != 0:
            raise ValueError(
                f"pcm_f32 payload length ({len(buf)}) must be a multiple of 4 bytes."
            )
        pcm = np.frombuffer(buf, dtype=np.dtype("<f4")).astype(np.float32, copy=True)

    if pcm.size == 0 or not np.all(np.isfinite(pcm)):
        raise ValueError("Decoded audio contains empty or non-finite samples.")

    pcm = np.clip(pcm, -1.0, 1.0).astype(np.float32, copy=False)

    if sample_rate != SAMPLE_RATE:
        if _SOXR_OK:
            resampled = soxr.resample(pcm, sample_rate, SAMPLE_RATE)
        else:
            divisor = math.gcd(sample_rate, SAMPLE_RATE)
            up = SAMPLE_RATE // divisor
            down = sample_rate // divisor
            resampled = resample_poly(pcm, up, down)
        pcm = np.asarray(resampled, dtype=np.float32)
        if pcm.size == 0 or not np.all(np.isfinite(pcm)):
            raise ValueError("Resampled audio contains empty or non-finite samples.")
        pcm = np.clip(pcm, -1.0, 1.0).astype(np.float32, copy=False)

    return pcm


def _fused_event_fields(fused: FusedAssessment) -> dict[str, Any]:
    """Serialize common fused-assessment fields matching ``/stream`` payloads."""
    return {
        "fused_verdict": fused.verdict.value,
        "overall_risk_score": fused.overall_risk_score,
        "overall_risk_pct": round(fused.overall_risk_score * 100, 1),
        "risk_level": fused.risk_level,
        "alert_title": fused.alert_title,
        "alert_message": fused.alert_message,
        "recommended_action": fused.recommended_action.value,
        "intervention_tier": fused.intervention_tier.value,
        "evidence_chips": fused.evidence_chips,
        "threat_categories": fused.threat_categories,
        "threat_reasons": fused.threat_reasons,
        "user_guidance": fused.user_guidance,
        "should_alert_user": fused.should_alert_user,
    }


class TelecomStreamBridge:
    """
    Stateful real-time telecom media + context fusion bridge.

    Wraps :class:`StreamPipeline` (with noise-adaptive DSP enabled), optional
    :class:`PlattCalibrator`, :class:`RiskEngine`, :class:`CallContextTracker`,
    and :class:`DecisionFusionEngine`, emitting ``/stream``-compatible JSON
    event dictionaries for carrier/SIP/WebRTC media adapters.
    """

    def __init__(
        self,
        session: Optional[Any] = None,
        calibrator: Optional[PlattCalibrator] = None,
        codec_profile: Optional[str] = None,
        enable_adaptive_denoise: bool = True,
        caller_is_trusted: Optional[bool] = None,
        stir_shaken_attestation: Optional[str] = None,
        reputation_risk: Optional[float] = None,
        asr_callback: Optional[Callable[[np.ndarray], Optional[str]]] = None,
        context_analyzer: Optional[CallContextAnalyzer] = None,
        fusion_engine: Optional[DecisionFusionEngine] = None,
        risk_engine: Optional[RiskEngine] = None,
    ) -> None:
        self.session = session
        self.pipeline = StreamPipeline(
            session=session,
            enable_adaptive_denoise=enable_adaptive_denoise,
            codec_profile=codec_profile,
        )
        self.calibrator = calibrator
        self.risk_engine = risk_engine or RiskEngine()
        self.context_tracker = CallContextTracker(analyzer=context_analyzer)
        self.fusion_engine = fusion_engine or DecisionFusionEngine()
        self.caller_is_trusted = caller_is_trusted
        self.stir_shaken_attestation = stir_shaken_attestation
        self.reputation_risk = reputation_risk
        self.asr_callback = asr_callback

        self._latest_prob_ai: float = 0.0
        self._latest_context: Optional[ContextAnalysisResult] = None
        self._asr_buffer: np.ndarray = np.empty(0, dtype=np.float32)

    def update_caller_context(
        self,
        caller_is_trusted: Union[Optional[bool], _Unset] = _UNSET,
        stir_shaken_attestation: Union[Optional[str], _Unset] = _UNSET,
        reputation_risk: Union[Optional[float], _Unset] = _UNSET,
    ) -> None:
        """Update caller reputation and STIR/SHAKEN metadata mid-call."""
        if not isinstance(caller_is_trusted, _Unset):
            self.caller_is_trusted = caller_is_trusted
        if not isinstance(stir_shaken_attestation, _Unset):
            self.stir_shaken_attestation = stir_shaken_attestation
        if not isinstance(reputation_risk, _Unset):
            self.reputation_risk = reputation_risk

    def ingest_rtp_bytes(
        self,
        payload: bytes,
        encoding: str = "mulaw",
        sample_rate: int = 8000,
    ) -> list[dict[str, Any]]:
        """Decode RTP/telephony bytes to 16 kHz PCM and process any complete windows."""
        pcm = decode_rtp_pcm(payload, encoding=encoding, sample_rate=sample_rate)
        return self.ingest_pcm_f32(pcm)

    def ingest_pcm_f32(self, chunk: np.ndarray) -> list[dict[str, Any]]:
        """Ingest 16 kHz mono float32 PCM samples and emit ``/stream``-compatible events."""
        arr = np.asarray(chunk, dtype=np.float32).ravel()
        if arr.size == 0:
            return []
        if not np.all(np.isfinite(arr)):
            raise ValueError("PCM chunk contains non-finite samples (NaN or Inf).")

        if self.asr_callback is not None:
            if self._asr_buffer.size == 0:
                self._asr_buffer = arr.copy()
            else:
                self._asr_buffer = np.concatenate((self._asr_buffer, arr))

        results = self.pipeline.write(arr)
        return self._process_window_results(results)

    def ingest_transcript_turn(
        self,
        text: str,
        speaker: str = "caller",
        timestamp_s: float = 0.0,
    ) -> Optional[dict[str, Any]]:
        """Analyze a caller/callee transcript turn and return a ``context_turn`` event."""
        if not isinstance(text, str) or not text.strip():
            return None
        self._latest_context = self.context_tracker.add_turn(
            speaker=speaker,
            text=text,
            timestamp_s=timestamp_s,
        )
        fused = self._fuse(is_silence=False)
        return self._build_context_event(
            speaker=speaker,
            transcript=text,
            context=self._latest_context,
            fused=fused,
        )

    def flush(self) -> list[dict[str, Any]]:
        """Flush at most one remaining full window from the underlying stream buffer."""
        results = self.pipeline.flush()
        return self._process_window_results(results)

    def reset(self) -> None:
        """Reset stream buffers, rolling risk state, and conversation history."""
        self.pipeline.reset()
        self.risk_engine.reset()
        self.context_tracker = CallContextTracker(analyzer=self.context_tracker.analyzer)
        self._latest_prob_ai = 0.0
        self._latest_context = None
        self._asr_buffer = np.empty(0, dtype=np.float32)

    def _fuse(self, is_silence: bool) -> FusedAssessment:
        return self.fusion_engine.fuse(
            prob_ai=self._latest_prob_ai,
            context=self._latest_context,
            is_silence=is_silence,
            caller_is_trusted=self.caller_is_trusted,
            stir_shaken_attestation=self.stir_shaken_attestation,
            reputation_risk=self.reputation_risk,
        )

    def _process_window_results(self, results: list[WindowResult]) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        win_len = self.pipeline.window_samples
        hop_len = self.pipeline.hop_samples

        for r in results:
            win_audio: Optional[np.ndarray] = None
            if self.asr_callback is not None:
                if self._asr_buffer.size >= win_len:
                    win_audio = self._asr_buffer[:win_len].copy()
                if self._asr_buffer.size > 0:
                    step = min(hop_len, self._asr_buffer.size)
                    self._asr_buffer = self._asr_buffer[step:]

            raw_prob = float(r.prob_ai)
            is_calibrated = (
                self.session is not None
                and self.calibrator is not None
                and not r.is_silence
            )
            if is_calibrated:
                assert self.calibrator is not None
                self._latest_prob_ai = self.calibrator.apply(raw_prob, regime=r.regime)
                verdict, risk_band, risk_css = classify(self._latest_prob_ai)
            else:
                self._latest_prob_ai = raw_prob
                verdict, risk_band, risk_css = r.verdict, r.risk_band, r.risk_css

            state = self.risk_engine.ingest(self._latest_prob_ai)

            asr_text: Optional[str] = None
            if self.asr_callback is not None and not r.is_silence and win_audio is not None:
                candidate = self.asr_callback(win_audio)
                if isinstance(candidate, str) and candidate.strip():
                    asr_text = candidate
                    timestamp_s = round((r.window_index * hop_len) / SAMPLE_RATE, 3)
                    self._latest_context = self.context_tracker.add_turn(
                        speaker="caller",
                        text=asr_text,
                        timestamp_s=timestamp_s,
                    )

            fused = self._fuse(is_silence=(r.is_silence and self._latest_context is None))
            events.append(
                self._build_audio_event(
                    result=r,
                    prob_ai=self._latest_prob_ai,
                    verdict=verdict,
                    risk_band=risk_band,
                    risk_css=risk_css,
                    calibrated=is_calibrated,
                    state=state,
                    fused=fused,
                )
            )
            if asr_text is not None and self._latest_context is not None:
                events.append(
                    self._build_context_event(
                        speaker="caller",
                        transcript=asr_text,
                        context=self._latest_context,
                        fused=fused,
                    )
                )

        return events

    def _build_audio_event(
        self,
        result: WindowResult,
        prob_ai: float,
        verdict: str,
        risk_band: str,
        risk_css: str,
        calibrated: bool,
        state: RiskState,
        fused: FusedAssessment,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "audio_window",
            "window_index": result.window_index,
            "prob_ai": prob_ai,
            "verdict": verdict,
            "risk_band": risk_band,
            "risk_css": risk_css,
            "calibrated": calibrated,
            "regime": result.regime,
            "status_level": state.level.name,
            "status_confidence": float(state.confidence),
        }
        payload.update(_fused_event_fields(fused))
        return payload

    def _build_context_event(
        self,
        speaker: str,
        transcript: str,
        context: ContextAnalysisResult,
        fused: FusedAssessment,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "context_turn",
            "speaker": speaker,
            "transcript": transcript,
            "context_risk_score": context.context_risk_score,
            "threat_level": context.threat_level,
            "detected_categories": context.detected_categories,
            "primary_threat": context.primary_threat,
            "recommended_advice": context.recommended_advice,
            "urgency_index": context.urgency_index,
            "coercion_score": context.coercion_score,
            "requires_immediate_alert": context.requires_immediate_alert,
        }
        payload.update(_fused_event_fields(fused))
        return payload
