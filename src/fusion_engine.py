"""
src/fusion_engine.py — Multi-Layer Decision Fusion Engine for Hahlou.

Combines:
1. Acoustic Voice Intelligence (ONNX Mel-Spectrogram model + Voice Activity Gate)
2. Call Context Intelligence (Semantic Threat & Coercion Analyzer)
into an authoritative, explainable fraud verdict with real-time user alerting.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional

from src.context_layer import ContextAnalysisResult, ThreatCategory


class FusedVerdict(str, Enum):
    CRITICAL_FRAUD = "CRITICAL_FRAUD"
    SCAM_TACTIC = "SCAM_TACTIC"
    SYNTHETIC_VOICE = "SYNTHETIC_VOICE"
    SUSPICIOUS = "SUSPICIOUS"
    AUTHENTIC_SPEECH = "AUTHENTIC_SPEECH"
    NON_SPEECH_SIGNAL = "NON_SPEECH_SIGNAL"


class RecommendedAction(str, Enum):
    TERMINATE_CALL = "TERMINATE_CALL"
    CHALLENGE_WITH_OTP = "CHALLENGE_WITH_OTP"
    WARN_USER = "WARN_USER"
    ALLOW = "ALLOW"


class InterventionTier(str, Enum):
    MONITOR = "MONITOR"
    CHALLENGE = "CHALLENGE"
    INTERVENE = "INTERVENE"


_ACTION_TO_TIER: Dict[RecommendedAction, InterventionTier] = {
    RecommendedAction.ALLOW: InterventionTier.MONITOR,
    RecommendedAction.WARN_USER: InterventionTier.CHALLENGE,
    RecommendedAction.CHALLENGE_WITH_OTP: InterventionTier.CHALLENGE,
    RecommendedAction.TERMINATE_CALL: InterventionTier.INTERVENE,
}

_CATEGORY_CHIP_LABELS: Dict[str, str] = {
    ThreatCategory.OTP_CREDENTIAL_THEFT.value: "OTP Requested",
    ThreatCategory.REMOTE_ACCESS_MALWARE.value: "Remote Access Mentioned",
    ThreatCategory.AUTHORITY_IMPERSONATION.value: "Authority Impersonation",
    ThreatCategory.URGENCY_COERCION.value: "Artificial Urgency",
    ThreatCategory.FINANCIAL_EXTORTION.value: "Financial Extortion",
    ThreatCategory.EMERGENCY_IMPERSONATION.value: "Emergency Impersonation",
    ThreatCategory.SUSPICIOUS_LINKS.value: "Suspicious Link",
}


@dataclass
class FusedAssessment:
    overall_risk_score: float             # 0.0 - 1.0 (0% - 100%)
    verdict: FusedVerdict
    risk_level: str                       # CRITICAL | HIGH | MEDIUM | LOW
    alert_title: str
    alert_message: str
    recommended_action: RecommendedAction
    acoustic_score: float                 # 0.0 - 1.0
    context_score: float                  # 0.0 - 1.0
    threat_categories: List[str]
    threat_reasons: List[str]
    user_guidance: List[str]
    should_alert_user: bool
    is_cloned_voice: bool
    is_social_engineering: bool
    intervention_tier: InterventionTier = InterventionTier.MONITOR
    evidence_chips: List[str] = field(default_factory=list)


_DEFAULT_GUIDANCE: Dict[RecommendedAction, str] = {
    RecommendedAction.TERMINATE_CALL: "Do not disclose passwords, OTPs, or financial details.",
    RecommendedAction.WARN_USER: "Do not disclose passwords, OTPs, or financial details.",
    RecommendedAction.CHALLENGE_WITH_OTP: "Trigger carrier out-of-band OTP verification to challenge caller.",
}


class DecisionFusionEngine:
    """
    Fuses acoustic AI voice probabilities with real-time semantic context
    to make robust, tamper-resistant call security decisions.
    """

    def __init__(
        self,
        acoustic_weight: float = 0.40,
        context_weight: float = 0.60,
    ):
        self.acoustic_weight = acoustic_weight
        self.context_weight = context_weight

    def fuse(
        self,
        prob_ai: float,
        context: Optional[ContextAnalysisResult] = None,
        is_silence: bool = False,
        caller_is_trusted: Optional[bool] = None,
        stir_shaken_attestation: Optional[str] = None,
        reputation_risk: Optional[float] = None,
    ) -> FusedAssessment:
        """
        Synthesize acoustic inference and call context into an actionable alert.
        """
        prob_ai = max(0.0, min(1.0, float(prob_ai)))
        ctx_score = context.context_risk_score if context else 0.0
        categories = context.detected_categories if context else []
        advice = context.recommended_advice if context else []

        reasons: List[str] = []
        user_guidance: List[str] = list(advice)
        evidence_chips: List[str] = []
        is_cloned = prob_ai >= 0.65
        is_se = ctx_score >= 0.50

        if is_silence:
            return FusedAssessment(
                overall_risk_score=0.0,
                verdict=FusedVerdict.NON_SPEECH_SIGNAL,
                risk_level="LOW",
                alert_title="Awaiting Voice Input",
                alert_message="No active speech detected on line.",
                recommended_action=RecommendedAction.ALLOW,
                acoustic_score=0.0,
                context_score=0.0,
                threat_categories=[],
                threat_reasons=["Audio input is silent or background noise."],
                user_guidance=[],
                should_alert_user=False,
                is_cloned_voice=False,
                is_social_engineering=False,
                intervention_tier=InterventionTier.MONITOR,
                evidence_chips=[],
            )

        if ctx_score >= 0.70:
            effective_risk = max(ctx_score, 0.70 * ctx_score + 0.30 * prob_ai)
        elif prob_ai >= 0.75:
            effective_risk = max(prob_ai, 0.65 * prob_ai + 0.35 * ctx_score)
        else:
            effective_risk = (self.acoustic_weight * prob_ai) + (self.context_weight * ctx_score)

        # Caller-reputation calibration: untrusted callers escalate slightly
        # faster; saved trusted contacts tolerate minor VoIP artifacts.
        if caller_is_trusted is False and (ctx_score >= 0.40 or prob_ai >= 0.55):
            effective_risk += 0.08
        elif caller_is_trusted is True and ctx_score < 0.35 and prob_ai < 0.75:
            effective_risk *= 0.85

        attestation = (
            stir_shaken_attestation.strip().upper()
            if isinstance(stir_shaken_attestation, str) and stir_shaken_attestation.strip()
            else None
        )
        unverified_attestation = attestation == "C" and (ctx_score >= 0.30 or prob_ai >= 0.45)
        verified_attestation = attestation == "A" and caller_is_trusted is not False
        if unverified_attestation:
            effective_risk += 0.06

        rep_risk: Optional[float] = None
        if reputation_risk is not None:
            rep_val = float(reputation_risk)
            if math.isfinite(rep_val):
                rep_risk = max(0.0, min(1.0, rep_val))
        flagged_number = rep_risk is not None and rep_risk >= 0.70
        if flagged_number:
            assert rep_risk is not None
            blended = 0.85 * effective_risk + 0.15 * rep_risk
            effective_risk = max(effective_risk + 0.05, blended)

        effective_risk = round(max(0.0, min(1.0, effective_risk)), 4)

        if caller_is_trusted is True:
            evidence_chips.append("Trusted Contact")
        elif caller_is_trusted is False:
            evidence_chips.append("Unknown Caller")

        if verified_attestation:
            evidence_chips.append("STIR/SHAKEN Verified")
        elif unverified_attestation:
            evidence_chips.append("Unverified Caller Attestation")

        if flagged_number:
            evidence_chips.append("Flagged Number")

        for cat in categories:
            label = _CATEGORY_CHIP_LABELS.get(cat, cat.replace("_", " ").title())
            if label not in evidence_chips:
                evidence_chips.append(label)

        if is_cloned and "Synthetic Voice" not in evidence_chips:
            evidence_chips.append("Synthetic Voice")

        if prob_ai >= 0.60 and ctx_score >= 0.55:
            verdict = FusedVerdict.CRITICAL_FRAUD
            risk_level = "CRITICAL"
            alert_title = "CRITICAL FRAUD ALERT — AI VOICE & SOCIAL ENGINEERING"
            alert_message = (
                "High probability AI synthetic voice combined with severe conversational threat vectors "
                f"({', '.join(categories)}). Disconnect immediately!"
            )
            action = RecommendedAction.TERMINATE_CALL
            reasons.append(f"Synthetic voice artifacts detected (Acoustic Risk: {prob_ai * 100:.1f}%)")
            reasons.append(f"Conversational threat detected: {context.primary_threat if context else ''}")
            should_alert = True

        elif (
            ctx_score >= 0.65
            or ThreatCategory.OTP_CREDENTIAL_THEFT.value in categories
            or ThreatCategory.REMOTE_ACCESS_MALWARE.value in categories
        ):
            verdict = FusedVerdict.SCAM_TACTIC
            risk_level = "CRITICAL" if ctx_score >= 0.80 else "HIGH"
            alert_title = "SCAM INTERVENTION — CREDENTIAL OR COERCION TACTIC DETECTED"
            alert_message = (
                f"Caller is using dangerous social engineering: {context.primary_threat if context else 'Scam intent'}. "
                "Do NOT share OTPs or install requested software."
            )
            action = (
                RecommendedAction.CHALLENGE_WITH_OTP
                if ThreatCategory.OTP_CREDENTIAL_THEFT.value in categories
                else RecommendedAction.WARN_USER
            )
            reasons.append(f"High-risk conversational tactic identified: {context.primary_threat if context else ''}")
            if prob_ai >= 0.40:
                reasons.append(f"Borderline acoustic confidence ({prob_ai * 100:.1f}%)")
            should_alert = True

        elif prob_ai >= 0.70:
            verdict = FusedVerdict.SYNTHETIC_VOICE
            risk_level = "HIGH"
            alert_title = "SYNTHETIC VOICE DETECTED"
            alert_message = (
                f"Acoustic analysis indicates a {prob_ai * 100:.1f}% probability of an AI-generated or cloned voice. "
                "Verify identity with a separate channel."
            )
            action = RecommendedAction.CHALLENGE_WITH_OTP
            reasons.append(f"Acoustic spectral distribution matches AI deepfake models ({prob_ai * 100:.1f}%)")
            should_alert = True

        elif effective_risk >= 0.35:
            verdict = FusedVerdict.SUSPICIOUS
            risk_level = "MEDIUM"
            alert_title = "SUSPICIOUS CALL PATTERNS"
            alert_message = "Minor conversational pressure or acoustic anomalies observed. Exercise caution."
            action = RecommendedAction.WARN_USER
            if ctx_score >= 0.30:
                reasons.append(f"Elevated urgency or pressure patterns ({ctx_score * 100:.1f}%)")
            if prob_ai >= 0.35:
                reasons.append(f"Acoustic anomaly score: {prob_ai * 100:.1f}%")
            if unverified_attestation:
                reasons.append("Unverified carrier caller attestation (STIR/SHAKEN C)")
            if flagged_number:
                reasons.append("Caller number flagged for elevated scam reputation risk")
            if not reasons:
                reasons.append("Elevated combined caller risk indicators observed")
            should_alert = False

        else:
            verdict = FusedVerdict.AUTHENTIC_SPEECH
            risk_level = "LOW"
            alert_title = "VERIFIED AUTHENTIC CALL"
            alert_message = "Natural human voice dynamics and no social engineering tactics detected."
            action = RecommendedAction.ALLOW
            reasons.append(f"Natural speech acoustics verified ({prob_ai * 100:.1f}% AI probability)")
            reasons.append("Standard conversational indicators")
            should_alert = False

        if not user_guidance and action in _DEFAULT_GUIDANCE:
            user_guidance.append(_DEFAULT_GUIDANCE[action])

        return FusedAssessment(
            overall_risk_score=effective_risk,
            verdict=verdict,
            risk_level=risk_level,
            alert_title=alert_title,
            alert_message=alert_message,
            recommended_action=action,
            acoustic_score=round(prob_ai, 4),
            context_score=round(ctx_score, 4),
            threat_categories=categories,
            threat_reasons=reasons,
            user_guidance=user_guidance,
            should_alert_user=should_alert,
            is_cloned_voice=is_cloned,
            is_social_engineering=is_se,
            intervention_tier=_ACTION_TO_TIER[action],
            evidence_chips=evidence_chips,
        )
