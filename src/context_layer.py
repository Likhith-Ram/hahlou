"""
src/context_layer.py — Call Context & Semantic Threat Intelligence Layer.

Analyzes the context of phone calls and conversation transcripts in real time
to identify social engineering tactics, credential harvesting, coercion,
and scam indicators before financial damage occurs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Dict, FrozenSet, List, Optional, Set


class ThreatCategory(str, Enum):
    OTP_CREDENTIAL_THEFT = "OTP_CREDENTIAL_THEFT"
    AUTHORITY_IMPERSONATION = "AUTHORITY_IMPERSONATION"
    URGENCY_COERCION = "URGENCY_COERCION"
    FINANCIAL_EXTORTION = "FINANCIAL_EXTORTION"
    REMOTE_ACCESS_MALWARE = "REMOTE_ACCESS_MALWARE"
    EMERGENCY_IMPERSONATION = "EMERGENCY_IMPERSONATION"
    SUSPICIOUS_LINKS = "SUSPICIOUS_LINKS"


@dataclass(frozen=True)
class ThreatPattern:
    category: ThreatCategory
    pattern: re.Pattern
    weight: float
    description: str
    advice: str


# ── Threat Patterns & Rules Dictionary ───────────────────────────────────────
THREAT_PATTERNS: List[ThreatPattern] = [
    # 1. OTP & Credential Theft
    ThreatPattern(
        category=ThreatCategory.OTP_CREDENTIAL_THEFT,
        pattern=re.compile(
            r"\b(otp|one[-\s]?time[-\s]?password|verification[-\s]?code|6[-\s]?digit|four[-\s]?digit|"
            r"cvv|card[-\s]?number|pin[-\s]?code|upi[-\s]?pin|net[-\s]?banking[-\s]?password|"
            r"share[-\s]?the[-\s]?code|read[-\s]?(out)?[-\s]?the[-\s]?sms|tell[-\s]?me[-\s]?the[-\s]?code|"
            r"sms[-\s]?you[-\s]?received|message[-\s]?on[-\s]?your[-\s]?phone|"
            r"otp[-\s]?(batao|bhejo|boliye|share[-\s]?karo|sollunga|cheppandi)|"
            r"pin[-\s]?(daalo|batao|enter[-\s]?karo)|kyc[-\s]?(update|expire|suspend)|"
            r"(aadhaar|pan[-\s]?card)[-\s]?(block|link|suspend))\b",
            re.IGNORECASE,
        ),
        weight=0.75,
        description="Caller is requesting a one-time password (OTP), PIN, or security code.",
        advice="NEVER share OTPs or PINs. Bank employees, police, and government officials never ask for OTPs over the phone.",
    ),
    # 2. Authority Impersonation
    ThreatPattern(
        category=ThreatCategory.AUTHORITY_IMPERSONATION,
        pattern=re.compile(
            r"\b(police[-\s]?officer|cbi|cyber[-\s]?crime|cyber[-\s]?cell|reserve[-\s]?bank|rbi|"
            r"income[-\s]?tax|customs[-\s]?department|trai|telecom[-\s]?department|supreme[-\s]?court|"
            r"high[-\s]?court|dcp|inspector|crime[-\s]?branch|arrest[-\s]?warrant|illegal[-\s]?consignment|"
            r"parcel[-\s]?seized|narcotics|digital[-\s]?arrest|"
            r"police[-\s]?thana|court[-\s]?notice|crime[-\s]?department)\b",
            re.IGNORECASE,
        ),
        weight=0.55,
        description="Caller is impersonating law enforcement, judiciary, or regulatory authority.",
        advice="Legitimate law enforcement officers do NOT conduct official interrogations or issue arrest warrants via phone/video calls.",
    ),
    # 3. Urgency & Coercive Pressure
    ThreatPattern(
        category=ThreatCategory.URGENCY_COERCION,
        pattern=re.compile(
            r"\b(immediately|right[-\s]?now|within[-\s]?(\d+|ten|five|10|15)[-\s]?minutes|"
            r"account[-\s]?will[-\s]?be[-\s]?(blocked|frozen|suspended|deactivated)|"
            r"sim[-\s]?card[-\s]?blocked|electricity[-\s]?cut|last[-\s]?chance|urgent[-\s]?action|"
            r"do[-\s]?not[-\s]?disconnect|stay[-\s]?on[-\s]?the[-\s]?line|do[-\s]?not[-\s]?tell[-\s]?anyone|"
            r"keep[-\s]?this[-\s]?confidential|"
            r"abhi[-\s]?ke[-\s]?abhi|turant[-\s]?(karo|bhejo)|khata[-\s]?band|jaldi[-\s]?karo)\b",
            re.IGNORECASE,
        ),
        weight=0.45,
        description="Caller is applying intense artificial urgency or demanding secrecy.",
        advice="Scammers create false panic to bypass critical thinking. Take a breath and do not rush.",
    ),
    # 4. Financial Extortion & Fraudulent Transfers
    ThreatPattern(
        category=ThreatCategory.FINANCIAL_EXTORTION,
        pattern=re.compile(
            r"\b(safe[-\s]?(account|vault)|escrow[-\s]?account|transfer[-\s]?funds?|send[-\s]?money|"
            r"refundable[-\s]?(deposit|amount|charge)|pay[-\s]?fine|avoid[-\s]?arrest|"
            r"scan[-\s]?the[-\s]?qr|enter[-\s]?your[-\s]?upi[-\s]?pin[-\s]?to[-\s]?receive|"
            r"security[-\s]?deposit|verification[-\s]?fee|"
            r"paisa[-\s]?bhejo|upi[-\s]?collect|refund[-\s]?link)\b",
            re.IGNORECASE,
        ),
        weight=0.60,
        description="Caller is asking you to transfer funds to a 'safe account' or scan a QR code.",
        advice="There is no such thing as a government or bank 'safe verification account'. Never transfer money to prove innocence.",
    ),
    # 5. Remote Access Malware
    ThreatPattern(
        category=ThreatCategory.REMOTE_ACCESS_MALWARE,
        pattern=re.compile(
            r"\b(anydesk|teamviewer|quicksupport|rustdesk|zoho[-\s]?assist|screen[-\s]?share|"
            r"install[-\s]?(app|application|software)|download[-\s]?(apk|app)|"
            r"grant[-\s]?permission|accessibility[-\s]?permission|allow[-\s]?screen[-\s]?recording)\b",
            re.IGNORECASE,
        ),
        weight=0.65,
        description="Caller is instructing you to install remote desktop control software.",
        advice="Installing remote software allows criminals full access to your phone, bank apps, and SMS. Do not install any application.",
    ),
    # 6. Emergency / Kidnapping / Bail Scam
    ThreatPattern(
        category=ThreatCategory.EMERGENCY_IMPERSONATION,
        pattern=re.compile(
            r"\b(hospital|emergency|critical[-\s]?condition|accident|bail[-\s]?money|"
            r"police[-\s]?custody|son[-\s]?in[-\s]?trouble|daughter[-\s]?in[-\s]?trouble|"
            r"send[-\s]?money[-\s]?fast|in[-\s]?trouble)\b",
            re.IGNORECASE,
        ),
        weight=0.50,
        description="Caller claims a family member is injured, arrested, or in danger.",
        advice="Hang up immediately and contact your family member directly on their known phone number.",
    ),
    # 7. Suspicious / Phishing Links & Malicious APKs
    ThreatPattern(
        category=ThreatCategory.SUSPICIOUS_LINKS,
        pattern=re.compile(
            r"(?:https?://[^\s<>\"'\])]+|"
            r"\b(?:bit\.ly|tinyurl(?:\.com)?|t\.co|goo\.gl|rb\.gy|is\.gd|cutt\.ly|shorturl\.at|ow\.ly)"
            r"(?:/[^\s<>\"'\])]+)?(?!\w)|"
            r"(?:[\w.-]+)?\.apk\b|"
            r"\b(?:click[-\s]+(?:on[-\s]+)?(?:(?:this|the|that)[-\s]+)?link|"
            r"open[-\s]+(?:this|the)[-\s]+link|"
            r"link[-\s]+(?:pe|par)[-\s]+click[-\s]+karo|"
            r"(?:kyc|apk|reward|prize|refund|payment|verification|bank(?:ing)?|update|claim)[-\s]+link)\b)",
            re.IGNORECASE,
        ),
        weight=0.60,
        description="Caller is directing you to open a shortened, phishing, or malicious APK link.",
        advice="NEVER click unverified links or install .apk files sent during a call. Always use your bank's or service's official app directly.",
    ),
]


@dataclass
class ThreatMatch:
    category: ThreatCategory
    trigger_words: List[str]
    description: str
    advice: str
    weight: float


@dataclass
class ContextAnalysisResult:
    context_risk_score: float              # 0.0 - 1.0 (0% - 100%)
    threat_level: str                      # SAFE | SUSPICIOUS | HIGH | CRITICAL
    detected_categories: List[str]
    matches: List[ThreatMatch]
    primary_threat: str
    recommended_advice: List[str]
    transcript_summary: str
    urgency_index: float                   # 0.0 - 1.0
    coercion_score: float                  # 0.0 - 1.0
    requires_immediate_alert: bool


_SYNERGY_RULES: tuple[tuple[FrozenSet[ThreatCategory], float], ...] = (
    (frozenset({ThreatCategory.OTP_CREDENTIAL_THEFT, ThreatCategory.AUTHORITY_IMPERSONATION}), 0.25),
    (frozenset({ThreatCategory.REMOTE_ACCESS_MALWARE, ThreatCategory.AUTHORITY_IMPERSONATION}), 0.25),
    (frozenset({ThreatCategory.OTP_CREDENTIAL_THEFT, ThreatCategory.URGENCY_COERCION}), 0.20),
    (frozenset({ThreatCategory.FINANCIAL_EXTORTION, ThreatCategory.AUTHORITY_IMPERSONATION}), 0.20),
    (frozenset({ThreatCategory.SUSPICIOUS_LINKS, ThreatCategory.URGENCY_COERCION}), 0.20),
    (frozenset({ThreatCategory.SUSPICIOUS_LINKS, ThreatCategory.AUTHORITY_IMPERSONATION}), 0.20),
    (frozenset({ThreatCategory.SUSPICIOUS_LINKS, ThreatCategory.FINANCIAL_EXTORTION}), 0.15),
)


class CallContextAnalyzer:
    """
    Analyzes call transcript text for social engineering, coercion, and scam patterns.
    """

    def __init__(self, patterns: Optional[List[ThreatPattern]] = None):
        self.patterns = patterns or THREAT_PATTERNS

    def analyze_text(self, text: str) -> ContextAnalysisResult:
        """
        Evaluate a text passage or transcribed voice turn for fraud and manipulation.
        """
        if not text or not text.strip():
            return ContextAnalysisResult(
                context_risk_score=0.0,
                threat_level="SAFE",
                detected_categories=[],
                matches=[],
                primary_threat="No suspicious conversational indicators detected.",
                recommended_advice=[],
                transcript_summary="",
                urgency_index=0.0,
                coercion_score=0.0,
                requires_immediate_alert=False,
            )

        matches: List[ThreatMatch] = []
        category_hits: Dict[ThreatCategory, List[str]] = {}
        urgency_hits: int = 0
        coercion_hits: int = 0

        for pat in self.patterns:
            found_instances = pat.pattern.findall(text)
            if found_instances:
                triggers: List[str] = []
                for item in found_instances:
                    if isinstance(item, tuple):
                        for sub in item:
                            if sub and len(sub) > 1:
                                triggers.append(sub)
                    elif isinstance(item, str) and item:
                        triggers.append(item)
                triggers = list(dict.fromkeys(triggers))

                if triggers:
                    match = ThreatMatch(
                        category=pat.category,
                        trigger_words=triggers,
                        description=pat.description,
                        advice=pat.advice,
                        weight=pat.weight,
                    )
                    matches.append(match)
                    category_hits.setdefault(pat.category, []).extend(triggers)

                    if pat.category == ThreatCategory.URGENCY_COERCION:
                        urgency_hits += len(triggers)
                    if pat.category in (ThreatCategory.AUTHORITY_IMPERSONATION, ThreatCategory.REMOTE_ACCESS_MALWARE):
                        coercion_hits += len(triggers)

        if not matches:
            return ContextAnalysisResult(
                context_risk_score=0.05,
                threat_level="SAFE",
                detected_categories=[],
                matches=[],
                primary_threat="Standard conversation context.",
                recommended_advice=[],
                transcript_summary=text[:120] + ("..." if len(text) > 120 else ""),
                urgency_index=0.0,
                coercion_score=0.0,
                requires_immediate_alert=False,
            )

        prod_non_threat = 1.0
        for m in matches:
            prod_non_threat *= (1.0 - m.weight * 0.85)

        base_score = 1.0 - prod_non_threat

        category_set = set(category_hits.keys())
        synergy_boost = sum(
            boost for req, boost in _SYNERGY_RULES if req.issubset(category_set)
        )

        raw_score = min(1.0, base_score + synergy_boost)
        urgency_index = min(1.0, urgency_hits * 0.35)
        coercion_score = min(1.0, coercion_hits * 0.40)

        if (
            raw_score >= 0.80
            or ThreatCategory.OTP_CREDENTIAL_THEFT in category_set
            or ThreatCategory.REMOTE_ACCESS_MALWARE in category_set
        ):
            threat_level = "CRITICAL"
            requires_immediate_alert = True
        elif raw_score >= 0.60:
            threat_level = "HIGH"
            requires_immediate_alert = True
        elif raw_score >= 0.35:
            threat_level = "SUSPICIOUS"
            requires_immediate_alert = False
        else:
            threat_level = "SAFE"
            requires_immediate_alert = False

        advice_list = list(dict.fromkeys(m.advice for m in matches))
        top_match = max(matches, key=lambda m: m.weight)
        primary_threat = top_match.description

        return ContextAnalysisResult(
            context_risk_score=round(raw_score, 4),
            threat_level=threat_level,
            detected_categories=[c.value for c in category_hits.keys()],
            matches=matches,
            primary_threat=primary_threat,
            recommended_advice=advice_list,
            transcript_summary=text[:140] + ("..." if len(text) > 140 else ""),
            urgency_index=round(urgency_index, 2),
            coercion_score=round(coercion_score, 2),
            requires_immediate_alert=requires_immediate_alert,
        )


@dataclass
class ConversationTurn:
    speaker: str               # "caller" | "callee" | "unknown"
    text: str
    timestamp_s: float
    analysis: Optional[ContextAnalysisResult] = None


class CallContextTracker:
    """
    Maintains real-time state across an entire phone call as successive
    transcription turns or streaming audio segments arrive.
    """

    def __init__(self, analyzer: Optional[CallContextAnalyzer] = None):
        self.analyzer = analyzer or CallContextAnalyzer()
        self.turns: List[ConversationTurn] = []
        self.aggregate_risk: float = 0.0
        self.peak_risk: float = 0.0
        self.active_threats: Set[str] = set()

    def add_turn(self, speaker: str, text: str, timestamp_s: float = 0.0) -> ContextAnalysisResult:
        """
        Record a spoken sentence / turn and update cumulative call threat status.
        """
        result = self.analyzer.analyze_text(text)
        turn = ConversationTurn(speaker=speaker, text=text, timestamp_s=timestamp_s, analysis=result)
        self.turns.append(turn)

        self.active_threats.update(result.detected_categories)
        self.peak_risk = max(self.peak_risk, result.context_risk_score)

        if self.aggregate_risk == 0.0:
            self.aggregate_risk = result.context_risk_score
        else:
            self.aggregate_risk = max(
                self.aggregate_risk * 0.90 + result.context_risk_score * 0.10,
                result.context_risk_score * 0.85,
            )

        return result

    def get_full_transcript(self) -> str:
        """Returns the full concatenated call transcript."""
        return " ".join(t.text for t in self.turns)

    def analyze_full_call(self) -> ContextAnalysisResult:
        """Re-analyzes the full cumulative transcript."""
        full_text = self.get_full_transcript()
        return self.analyzer.analyze_text(full_text)
