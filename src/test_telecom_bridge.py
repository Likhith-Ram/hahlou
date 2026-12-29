"""
src/test_telecom_bridge.py — Unit and integration tests for RTP/G.711 decoding,
StreamPipeline adaptive DSP / codec profiles, and TelecomStreamBridge.
"""

from __future__ import annotations

import struct
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from src.config import SAMPLE_RATE, STREAM_WINDOW_SAMPLES
from src.pipeline import StreamPipeline
from src.scoring import PlattCalibrator
from src.telecom_bridge import (
    _ALAW_LUT,
    _MULAW_LUT,
    TelecomStreamBridge,
    decode_rtp_pcm,
)


def _mock_session(prob: float = 0.72) -> MagicMock:
    sess = MagicMock()
    inp = MagicMock()
    inp.name = "input"
    sess.get_inputs.return_value = [inp]
    sess.run.return_value = [np.array([[prob]], dtype=np.float32)]
    return sess


def _clean_speech_like(duration_s: float = 3.0, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Generate clean speech-like signal with silent pause + tone (SNR > 25 dB)."""
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    env = np.where((t % 1.0) > 0.25, 1.0, 0.0).astype(np.float32)
    return (env * (0.25 * np.sin(2.0 * np.pi * 800.0 * t) + 0.1 * np.sin(2.0 * np.pi * 5500.0 * t))).astype(
        np.float32
    )


class TestDecodeRtpPcm(unittest.TestCase):
    def test_g711_luts_valid_and_itu_vectors(self) -> None:
        self.assertEqual(_MULAW_LUT.shape, (256,))
        self.assertEqual(_ALAW_LUT.shape, (256,))
        self.assertEqual(_MULAW_LUT.dtype, np.float32)
        self.assertEqual(_ALAW_LUT.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(_MULAW_LUT)))
        self.assertTrue(np.all(np.isfinite(_ALAW_LUT)))
        self.assertGreaterEqual(float(_MULAW_LUT.min()), -1.0)
        self.assertLessEqual(float(_MULAW_LUT.max()), 1.0)
        self.assertGreaterEqual(float(_ALAW_LUT.min()), -1.0)
        self.assertLessEqual(float(_ALAW_LUT.max()), 1.0)

        # ITU-T G.711 mu-law digital silence (0xFF / 0x7F) -> 0.0
        self.assertEqual(float(_MULAW_LUT[0xFF]), 0.0)
        self.assertEqual(float(_MULAW_LUT[0x7F]), 0.0)

        # ITU-T G.711 1 kHz digital milliwatt symmetry
        dmw_u = bytes([0x1E, 0x0B, 0x0B, 0x1E, 0x9E, 0x8B, 0x8B, 0x9E])
        decoded_u = decode_rtp_pcm(dmw_u, encoding="mulaw", sample_rate=16000)
        self.assertAlmostEqual(float(decoded_u[0]), -float(decoded_u[4]), places=6)
        self.assertAlmostEqual(float(decoded_u[1]), -float(decoded_u[5]), places=6)

        dmw_a = bytes([0x34, 0x21, 0x21, 0x34, 0xB4, 0xA1, 0xA1, 0xB4])
        decoded_a = decode_rtp_pcm(dmw_a, encoding="alaw", sample_rate=16000)
        self.assertAlmostEqual(float(decoded_a[0]), -float(decoded_a[4]), places=6)
        self.assertAlmostEqual(float(decoded_a[1]), -float(decoded_a[5]), places=6)

    def test_mulaw_and_alaw_8k_resample_to_16k(self) -> None:
        # 1.0 s of 8 kHz G.711 bytes -> 16,000 samples at 16 kHz
        dmw_u = bytes([0x1E, 0x0B, 0x0B, 0x1E, 0x9E, 0x8B, 0x8B, 0x9E]) * 1000
        out_u = decode_rtp_pcm(dmw_u, encoding="mulaw", sample_rate=8000)
        self.assertEqual(out_u.dtype, np.float32)
        self.assertEqual(len(out_u), 16000)
        self.assertTrue(np.all(np.isfinite(out_u)))
        self.assertGreaterEqual(float(out_u.min()), -1.0)
        self.assertLessEqual(float(out_u.max()), 1.0)

        dmw_a = bytes([0x34, 0x21, 0x21, 0x34, 0xB4, 0xA1, 0xA1, 0xB4]) * 1000
        out_a = decode_rtp_pcm(dmw_a, encoding="alaw", sample_rate=8000)
        self.assertEqual(out_a.dtype, np.float32)
        self.assertEqual(len(out_a), 16000)
        self.assertTrue(np.all(np.isfinite(out_a)))
        self.assertGreaterEqual(float(out_a.min()), -1.0)
        self.assertLessEqual(float(out_a.max()), 1.0)

    def test_pcm16_and_pcm_f32_decode_and_resample(self) -> None:
        t8 = np.linspace(0.0, 0.5, 4000, endpoint=False, dtype=np.float32)
        sig8 = 0.5 * np.sin(2.0 * np.pi * 500.0 * t8)
        pcm16_bytes = (sig8 * 32767.0).astype("<i2").tobytes()
        out16 = decode_rtp_pcm(pcm16_bytes, encoding="pcm16", sample_rate=8000)
        self.assertEqual(out16.dtype, np.float32)
        self.assertEqual(len(out16), 8000)
        self.assertGreater(float(np.sqrt(np.mean(out16 ** 2))), 0.2)

        sig16 = (0.4 * np.sin(2.0 * np.pi * 500.0 * np.linspace(0.0, 0.25, 4000, endpoint=False))).astype(
            "<f4"
        )
        out_f32 = decode_rtp_pcm(sig16.tobytes(), encoding="pcm_f32", sample_rate=16000)
        self.assertEqual(out_f32.dtype, np.float32)
        np.testing.assert_allclose(out_f32, sig16, atol=1e-6)

    def test_decode_rtp_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            decode_rtp_pcm(b"", encoding="mulaw", sample_rate=8000)
        with self.assertRaises(ValueError):
            decode_rtp_pcm(b"\xff\xff", encoding="opus", sample_rate=8000)
        with self.assertRaises(ValueError):
            decode_rtp_pcm(b"\x01\x02\x03", encoding="pcm16", sample_rate=8000)
        with self.assertRaises(ValueError):
            decode_rtp_pcm(b"\x01\x02\x03\x04\x05", encoding="pcm_f32", sample_rate=8000)
        with self.assertRaises(ValueError):
            decode_rtp_pcm(struct.pack("<f", float("nan")), encoding="pcm_f32", sample_rate=16000)
        with self.assertRaises(ValueError):
            decode_rtp_pcm(b"\xff\xff", encoding="mulaw", sample_rate=0)


class TestStreamPipelineWave1Enhancements(unittest.TestCase):
    def test_adaptive_denoise_runs_only_on_noisy_when_enabled(self) -> None:
        rng = np.random.default_rng(7)
        noisy = np.clip(
            _clean_speech_like() + rng.normal(0.0, 0.05, size=STREAM_WINDOW_SAMPLES).astype(np.float32),
            -1.0,
            1.0,
        )
        clean = _clean_speech_like()

        sp_denoised = StreamPipeline(session=_mock_session(0.25), enable_adaptive_denoise=True)
        with patch("src.pipeline.adaptive_denoise", wraps=__import__("src.scoring", fromlist=["adaptive_denoise"]).adaptive_denoise) as spy:
            res_noisy = sp_denoised.write(noisy)
            self.assertEqual(len(res_noisy), 1)
            self.assertEqual(res_noisy[0].regime, "noisy_lt18db")
            self.assertEqual(spy.call_count, 1)

            sp_denoised.reset()
            res_clean = sp_denoised.write(clean)
            self.assertEqual(len(res_clean), 1)
            self.assertEqual(res_clean[0].regime, "wideband_clean")
            self.assertEqual(spy.call_count, 1)

    def test_codec_profile_forces_narrowband_when_snr_clean(self) -> None:
        clean_wb = _clean_speech_like()  # wideband > 4.2 kHz content
        rng = np.random.default_rng(9)
        noisy = np.clip(
            clean_wb + rng.normal(0.0, 0.05, size=STREAM_WINDOW_SAMPLES).astype(np.float32),
            -1.0,
            1.0,
        )
        for profile in ("telephony_8k", "mulaw", "alaw", "amr_nb"):
            sp = StreamPipeline(session=_mock_session(0.30), codec_profile=profile)
            res_clean = sp.write(clean_wb)
            self.assertEqual(res_clean[0].regime, "narrowband_8k")

            sp.reset()
            res_noisy = sp.write(noisy)
            self.assertEqual(res_noisy[0].regime, "noisy_lt18db")


class TestTelecomStreamBridge(unittest.TestCase):
    def test_rtp_mulaw_end_to_end_and_asr_hook(self) -> None:
        # 3 seconds of 8 kHz G.711 mulaw (24,000 bytes -> 48,000 samples @ 16 kHz)
        dmw_u = bytes([0x1E, 0x0B, 0x0B, 0x1E, 0x9E, 0x8B, 0x8B, 0x9E]) * 3000
        # Pad 0.75s silence (25% > 15th percentile floor) so SNR > 18 dB -> narrowband_8k
        mulaw_payload = (b"\xff" * 6000) + dmw_u[:18000]

        cal = PlattCalibrator(
            scale=1.0,
            bias=0.0,
            regimes={"narrowband_8k": {"scale": 1.0, "bias": 2.5}},
        )
        asr_seen: list[np.ndarray] = []

        def fake_asr(window_pcm: np.ndarray) -> str:
            asr_seen.append(window_pcm)
            return "Cyber crime officer here, share your OTP immediately."

        bridge = TelecomStreamBridge(
            session=_mock_session(0.25),
            calibrator=cal,
            codec_profile="mulaw",
            caller_is_trusted=False,
            stir_shaken_attestation="C",
            reputation_risk=0.85,
            asr_callback=fake_asr,
        )

        # Feed in 20 ms RTP frames (160 bytes @ 8 kHz)
        all_events: list[dict] = []
        for offset in range(0, len(mulaw_payload), 160):
            all_events.extend(
                bridge.ingest_rtp_bytes(mulaw_payload[offset:offset + 160], encoding="mulaw", sample_rate=8000)
            )
        all_events.extend(bridge.flush())

        audio_events = [e for e in all_events if e["type"] == "audio_window"]
        ctx_events = [e for e in all_events if e["type"] == "context_turn"]

        self.assertGreaterEqual(len(audio_events), 1)
        self.assertEqual(len(ctx_events), len(audio_events))
        self.assertEqual(len(asr_seen), len(audio_events))
        self.assertEqual(len(asr_seen[0]), STREAM_WINDOW_SAMPLES)

        ev = audio_events[0]
        required_keys = {
            "type",
            "prob_ai",
            "verdict",
            "risk_band",
            "risk_css",
            "calibrated",
            "regime",
            "status_level",
            "status_confidence",
            "fused_verdict",
            "overall_risk_score",
            "overall_risk_pct",
            "risk_level",
            "alert_title",
            "alert_message",
            "recommended_action",
            "intervention_tier",
            "evidence_chips",
            "threat_categories",
            "threat_reasons",
            "user_guidance",
            "should_alert_user",
        }
        self.assertTrue(required_keys.issubset(ev.keys()))
        self.assertTrue(ev["calibrated"])
        self.assertEqual(ev["regime"], "narrowband_8k")
        self.assertGreater(ev["prob_ai"], 0.70)
        self.assertEqual(ev["fused_verdict"], "CRITICAL_FRAUD")
        self.assertTrue(ev["should_alert_user"])
        self.assertIn("Unknown Caller", ev["evidence_chips"])
        self.assertIn("Unverified Caller Attestation", ev["evidence_chips"])
        self.assertIn("Flagged Number", ev["evidence_chips"])
        self.assertIn("OTP Requested", ev["evidence_chips"])

        ctx_ev = ctx_events[0]
        self.assertEqual(ctx_ev["speaker"], "caller")
        self.assertEqual(ctx_ev["threat_level"], "CRITICAL")
        self.assertIn("OTP_CREDENTIAL_THEFT", ctx_ev["detected_categories"])

    def test_silence_skips_asr_and_calibration(self) -> None:
        asr_calls = 0

        def fake_asr(_win: np.ndarray) -> str:
            nonlocal asr_calls
            asr_calls += 1
            return "should not be called"

        bridge = TelecomStreamBridge(
            session=_mock_session(0.95),
            calibrator=PlattCalibrator(scale=1.0, bias=3.0),
            asr_callback=fake_asr,
        )
        # 3 seconds of G.711 mulaw silence (0xFF) @ 8 kHz
        events = bridge.ingest_rtp_bytes(b"\xff" * 24000, encoding="mulaw", sample_rate=8000)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev["type"], "audio_window")
        self.assertEqual(ev["prob_ai"], 0.0)
        self.assertFalse(ev["calibrated"])
        self.assertEqual(ev["fused_verdict"], "NON_SPEECH_SIGNAL")
        self.assertFalse(ev["should_alert_user"])
        self.assertEqual(asr_calls, 0)

    def test_transcript_turn_update_caller_context_and_reset(self) -> None:
        bridge = TelecomStreamBridge(session=_mock_session(0.15))
        self.assertIsNone(bridge.ingest_transcript_turn("   "))

        turn_ev = bridge.ingest_transcript_turn(
            "Open this kyc link bit.ly/verify-now immediately.", speaker="caller"
        )
        self.assertIsNotNone(turn_ev)
        assert turn_ev is not None
        self.assertEqual(turn_ev["type"], "context_turn")
        self.assertIn("SUSPICIOUS_LINKS", turn_ev["detected_categories"])
        self.assertIn("Suspicious Link", turn_ev["evidence_chips"])

        # Partial update must preserve unspecified caller metadata
        bridge.update_caller_context(caller_is_trusted=False, stir_shaken_attestation="A")
        bridge.update_caller_context(reputation_risk=0.82)
        self.assertFalse(bridge.caller_is_trusted)
        self.assertEqual(bridge.stir_shaken_attestation, "A")
        self.assertEqual(bridge.reputation_risk, 0.82)

        turn_ev2 = bridge.ingest_transcript_turn("Anydesk install karo abhi.", speaker="caller")
        assert turn_ev2 is not None
        self.assertIn("Flagged Number", turn_ev2["evidence_chips"])
        self.assertNotIn("STIR/SHAKEN Verified", turn_ev2["evidence_chips"])

        bridge.reset()
        self.assertEqual(bridge.pipeline.total_windows, 0)
        self.assertEqual(bridge.risk_engine.get_state().window_count, 0)
        self.assertEqual(len(bridge.context_tracker.turns), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
