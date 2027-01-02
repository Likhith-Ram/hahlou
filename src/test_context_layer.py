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

    def test_suspicious_links_detection_and_synergy(self):
        samples = [
            "Please open https://verify-bank-login.example/kyc to continue.",
            "Check bit.ly/3xYz99 or tinyurl.com/kyc-now right away.",
            "Visit t.co/abc123 and install bank-update.apk on your phone.",
            "Click this link or link pe click karo to open your kyc link.",
            "Open the apk link we just sent on SMS.",
        ]
        for text in samples:
            res = self.analyzer.analyze_text(text)
            self.assertIn(ThreatCategory.SUSPICIOUS_LINKS.value, res.detected_categories, text)
            self.assertGreaterEqual(res.context_risk_score, 0.50)
            self.assertTrue(res.recommended_advice)

        benign = self.analyzer.analyze_text("Let us meet at the coffee shop tomorrow morning.")
        self.assertNotIn(ThreatCategory.SUSPICIOUS_LINKS.value, benign.detected_categories)

        # Synergy with urgency/authority escalates to CRITICAL + immediate alert
        combo = self.analyzer.analyze_text(
            "Cyber crime notice: your account will be blocked immediately, click this link bit.ly/kyc-fix."
        )
        self.assertIn(ThreatCategory.SUSPICIOUS_LINKS.value, combo.detected_categories)
        self.assertIn(ThreatCategory.URGENCY_COERCION.value, combo.detected_categories)
        self.assertIn(ThreatCategory.AUTHORITY_IMPERSONATION.value, combo.detected_categories)
        self.assertEqual(combo.threat_level, "CRITICAL")
        self.assertTrue(combo.requires_immediate_alert)

    def test_fusion_emergency_and_link_chips(self):
        em_ctx = self.analyzer.analyze_text("Your son is in hospital after an accident, send bail money fast.")
        em_fused = self.fusion.fuse(prob_ai=0.20, context=em_ctx)
        self.assertIn("Emergency Impersonation", em_fused.evidence_chips)

        link_ctx = self.analyzer.analyze_text("Open bit.ly/kyc-update immediately via this kyc link.")
        link_fused = self.fusion.fuse(prob_ai=0.20, context=link_ctx)
        self.assertIn("Suspicious Link", link_fused.evidence_chips)

    def test_fusion_stir_shaken_and_reputation_risk(self):
        clean_ctx = self.analyzer.analyze_text("Hello, how are you today?")
        scam_ctx = self.analyzer.analyze_text("Share the OTP code right now or your account will be blocked.")

        # Attestation C with suspicious acoustic/context adds +0.06 and chip
        base_mid = self.fusion.fuse(prob_ai=0.50, context=clean_ctx)
        c_mid = self.fusion.fuse(prob_ai=0.50, context=clean_ctx, stir_shaken_attestation="C")
        self.assertIn("Unverified Caller Attestation", c_mid.evidence_chips)
        self.assertAlmostEqual(c_mid.overall_risk_score, round(base_mid.overall_risk_score + 0.06, 4), places=4)

        # Attestation C with very low acoustic and context does not add +0.06 or false chip
        c_low = self.fusion.fuse(prob_ai=0.10, context=clean_ctx, stir_shaken_attestation="C")
        base_low = self.fusion.fuse(prob_ai=0.10, context=clean_ctx)
        self.assertEqual(c_low.overall_risk_score, base_low.overall_risk_score)
        self.assertNotIn("Unverified Caller Attestation", c_low.evidence_chips)

        # Attestation A adds STIR/SHAKEN Verified unless caller_is_trusted is False,
        # and never hides strong scams or synthetic clones.
        a_scam = self.fusion.fuse(prob_ai=0.85, context=scam_ctx, stir_shaken_attestation="A")
        self.assertIn("STIR/SHAKEN Verified", a_scam.evidence_chips)
        self.assertEqual(a_scam.verdict, FusedVerdict.CRITICAL_FRAUD)
        self.assertTrue(a_scam.should_alert_user)

        a_untrusted = self.fusion.fuse(
            prob_ai=0.20, context=clean_ctx, caller_is_trusted=False, stir_shaken_attestation="A"
        )
        self.assertNotIn("STIR/SHAKEN Verified", a_untrusted.evidence_chips)

        # Reputation risk >= 0.70 boosts score modestly and adds Flagged Number chip
        flagged = self.fusion.fuse(prob_ai=0.35, context=clean_ctx, reputation_risk=0.85)
        unflagged = self.fusion.fuse(prob_ai=0.35, context=clean_ctx, reputation_risk=0.40)
        self.assertIn("Flagged Number", flagged.evidence_chips)
        self.assertNotIn("Flagged Number", unflagged.evidence_chips)
        self.assertGreater(flagged.overall_risk_score, unflagged.overall_risk_score)


if __name__ == "__main__":
    unittest.main()
