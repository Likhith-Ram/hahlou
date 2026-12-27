"""
src/test_context_layer.py — Unit tests for CallContextAnalyzer, CallContextTracker,
and DecisionFusionEngine (reconstructed from chat history after recovery).
"""

import unittest

from src.context_layer import CallContextAnalyzer, CallContextTracker, ThreatCategory
from src.fusion_engine import DecisionFusionEngine, FusedVerdict, RecommendedAction


class TestContextAndFusion(unittest.TestCase):
    def setUp(self):
        self.analyzer = CallContextAnalyzer()
        self.fusion = DecisionFusionEngine()

    def test_empty_and_normal_text(self):
        empty = self.analyzer.analyze_text("")
        self.assertEqual(empty.threat_level, "SAFE")
        self.assertEqual(empty.context_risk_score, 0.0)

        normal = self.analyzer.analyze_text("Hi Rahul, let us meet for coffee at 4 PM.")
        self.assertEqual(normal.threat_level, "SAFE")
        self.assertFalse(normal.requires_immediate_alert)

    def test_tracker_accumulates_turns(self):
        tracker = CallContextTracker(self.analyzer)
        tracker.add_turn("caller", "Hello, this is customer support calling.")
        tracker.add_turn("caller", "Your account will be suspended today unless you share the OTP code.")
        self.assertIn(ThreatCategory.OTP_CREDENTIAL_THEFT.value, tracker.active_threats)
        self.assertGreaterEqual(tracker.peak_risk, 0.6)

    def test_scam_tactic_even_with_human_voice(self):
        ctx = self.analyzer.analyze_text("I am from CBI, verify the one time password right now.")
        assessment = self.fusion.fuse(prob_ai=0.05, context=ctx)
        self.assertEqual(assessment.verdict, FusedVerdict.SCAM_TACTIC)
        self.assertTrue(assessment.should_alert_user)
        self.assertIn(
            assessment.recommended_action,
            [RecommendedAction.CHALLENGE_WITH_OTP, RecommendedAction.WARN_USER],
        )

    def test_synthetic_voice_without_threat_context(self):
        ctx = self.analyzer.analyze_text("Good morning, how are you doing today?")
        assessment = self.fusion.fuse(prob_ai=0.88, context=ctx)
        self.assertEqual(assessment.verdict, FusedVerdict.SYNTHETIC_VOICE)
        self.assertEqual(assessment.recommended_action, RecommendedAction.CHALLENGE_WITH_OTP)
        self.assertTrue(assessment.should_alert_user)

    def test_authentic_conversation(self):
        ctx = self.analyzer.analyze_text("Hi Rahul, let us meet for coffee at 4 PM.")
        assessment = self.fusion.fuse(prob_ai=0.04, context=ctx)
        self.assertEqual(assessment.verdict, FusedVerdict.AUTHENTIC_SPEECH)
        self.assertEqual(assessment.recommended_action, RecommendedAction.ALLOW)

    def test_silence_input(self):
        assessment = self.fusion.fuse(prob_ai=0.0, context=None, is_silence=True)
        self.assertEqual(assessment.verdict, FusedVerdict.NON_SPEECH_SIGNAL)
        self.assertFalse(assessment.should_alert_user)

    def test_indian_codemixed_hinglish_scam(self):
        ctx = self.analyzer.analyze_text(
            "Police thana se bol raha hoon, abhi ke abhi otp batao warna khata band ho jayega."
        )
        self.assertIn(ThreatCategory.OTP_CREDENTIAL_THEFT.value, ctx.detected_categories)
        self.assertIn(ThreatCategory.AUTHORITY_IMPERSONATION.value, ctx.detected_categories)
        self.assertEqual(ctx.threat_level, "CRITICAL")

    def test_caller_aware_fusion_trusted_vs_unknown(self):
        ctx = self.analyzer.analyze_text("Hello, can you hear me clearly?")
        trusted = self.fusion.fuse(prob_ai=0.62, context=ctx, caller_is_trusted=True)
        unknown = self.fusion.fuse(prob_ai=0.62, context=ctx, caller_is_trusted=False)
        self.assertIn("Trusted Contact", trusted.evidence_chips)
        self.assertIn("Unknown Caller", unknown.evidence_chips)
        self.assertGreater(unknown.overall_risk_score, trusted.overall_risk_score)

    def test_stream_pipeline_vad_silence_gate(self):
        import numpy as np
        from src.pipeline import StreamPipeline, STREAM_WINDOW_SAMPLES

        sp = StreamPipeline()
        silent_chunk = np.zeros(STREAM_WINDOW_SAMPLES, dtype=np.float32)
        results = sp.write(silent_chunk)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].is_silence)
        self.assertEqual(results[0].prob_ai, 0.0)


if __name__ == "__main__":
    unittest.main()
