"""
src/classify.py — Map P(AI-generated) probability to verdict + risk band.

Zero Streamlit imports. Pure function with no side effects.

Supports two modes:
  1. **Manual thresholds** (default, backward-compatible):
     Uses the hard-coded values from ``config.py``.
  2. **EER-calibrated thresholds** (opt-in):
     Pass a ``CalibratedThresholds`` from ``src.metrics.calibrate_thresholds``
     to ``classify()`` to use data-driven thresholds instead.

Manual thresholds (all inclusive lower bound):
    P(AI) >= THRESH_HIGH      → "AI-Generated",  "HIGH RISK",   "risk-high"
    P(AI) >= THRESH_SUS       → "AI-Generated",  "SUSPICIOUS",  "risk-sus"
    P(AI) >= THRESH_UNCERTAIN → "UNCERTAIN",      "UNCERTAIN",   "risk-uncertain"
    P(AI) <  THRESH_UNCERTAIN → "Human",          "LOW RISK",    "risk-low"
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from src.config import THRESH_HIGH, THRESH_SUS, THRESH_UNCERTAIN

if TYPE_CHECKING:
    from src.metrics import CalibratedThresholds


@dataclass(frozen=True)
class RiskBand:
    """Mapping from a minimum probability threshold to verdict metadata."""

    min_prob: float
    verdict: str
    risk_band: str
    risk_css: str


_LOW_RISK_BAND = RiskBand(0.0, "Human", "LOW RISK — likely human speech", "risk-low")


def classify(
    prob_ai: float,
    calibrated: Optional[CalibratedThresholds] = None,
) -> tuple[str, str, str]:
    """
    Classify an AI-probability score into a verdict, risk band, and CSS class.
    """
    t_high = calibrated.high if calibrated is not None else THRESH_HIGH
    t_sus = calibrated.suspicious if calibrated is not None else THRESH_SUS
    t_unc = calibrated.uncertain if calibrated is not None else THRESH_UNCERTAIN

    bands = (
        RiskBand(t_high, "AI-Generated", "HIGH RISK — very likely AI-generated", "risk-high"),
        RiskBand(t_sus, "AI-Generated", "SUSPICIOUS — possibly AI-generated", "risk-sus"),
        RiskBand(t_unc, "UNCERTAIN", "UNCERTAIN — manual review advised", "risk-uncertain"),
    )
    match = next((b for b in bands if prob_ai >= b.min_prob), _LOW_RISK_BAND)
    return match.verdict, match.risk_band, match.risk_css