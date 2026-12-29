"""
api/core/phone.py — E.164 phone normalization, PII masking, and TRAI prefix checks.
"""

from __future__ import annotations

import re
from typing import Optional

E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")
_ALLOWED_CHARS_RE = re.compile(r"^[+\d\s\-().]+$")
_FORMAT_CHARS_RE = re.compile(r"[\s\-().]+")
_IN_MOBILE_10_RE = re.compile(r"^[6-9]\d{9}$")
_IN_TRUNK_11_RE = re.compile(r"^0[6-9]\d{9}$")
_IN_CC_12_RE = re.compile(r"^91[6-9]\d{9}$")
_NANP_10_RE = re.compile(r"^[2-9]\d{2}[2-9]\d{6}$")
_NANP_11_RE = re.compile(r"^1[2-9]\d{2}[2-9]\d{6}$")


def _strip_phone_formatting(raw: str) -> str:
    """Validate allowed characters and strip spaces, dashes, parens, and dots."""
    if not isinstance(raw, str):
        raise ValueError("Phone number must be a string.")
    text = raw.strip()
    if not text or not _ALLOWED_CHARS_RE.match(text):
        raise ValueError("Phone number contains invalid characters.")

    cleaned = _FORMAT_CHARS_RE.sub("", text)
    if not cleaned:
        raise ValueError("Phone number is empty after formatting removal.")
    if "+" in cleaned and (not cleaned.startswith("+") or "+" in cleaned[1:]):
        raise ValueError("Invalid '+' placement in phone number.")
    return cleaned


def normalize_phone_e164(raw: str, default_country: str = "IN") -> str:
    """
    Normalize a phone number string into strict E.164 format (e.g. "+919876543210").

    Supports formatting separators (whitespace, dashes, parentheses, dots),
    "00" international dialing prefix -> "+", and national formats for India ("IN")
    and NANP ("US"/"CA"). Raises ValueError for invalid inputs.
    """
    cleaned = _strip_phone_formatting(raw)

    if cleaned.startswith("+"):
        candidate = cleaned
    elif cleaned.startswith("00"):
        candidate = f"+{cleaned[2:]}"
    else:
        country = (default_country or "IN").strip().upper()
        if country == "IN":
            if _IN_MOBILE_10_RE.fullmatch(cleaned):
                candidate = f"+91{cleaned}"
            elif _IN_TRUNK_11_RE.fullmatch(cleaned):
                candidate = f"+91{cleaned[1:]}"
            elif _IN_CC_12_RE.fullmatch(cleaned):
                candidate = f"+{cleaned}"
            else:
                raise ValueError("Invalid Indian phone number format.")
        elif country in ("US", "CA"):
            if _NANP_10_RE.fullmatch(cleaned):
                candidate = f"+1{cleaned}"
            elif _NANP_11_RE.fullmatch(cleaned):
                candidate = f"+{cleaned}"
            else:
                raise ValueError("Invalid NANP phone number format.")
        else:
            raise ValueError(f"Unsupported default_country: {country!r}")

    if not E164_RE.fullmatch(candidate):
        raise ValueError("Phone number does not match strict E.164 format.")
    return candidate


def try_normalize_phone_e164(raw: str, default_country: str = "IN") -> Optional[str]:
    """Normalize a phone number to E.164, returning None instead of raising on invalid input."""
    try:
        return normalize_phone_e164(raw, default_country=default_country)
    except (ValueError, TypeError):
        return None


def mask_phone(phone: str) -> str:
    """Mask all but the last 4 characters of a phone number to avoid PII leaks in logs."""
    if not isinstance(phone, str):
        return "****"
    clean = phone.strip()
    if len(clean) <= 4:
        return "****"
    return f"{'*' * (len(clean) - 4)}{clean[-4:]}"


def is_trai_bfsi_prefix(phone_e164: str) -> bool:
    """
    Return True if the number matches Indian TRAI telemarketing/BFSI prefixes:
    - +91 140x / 160x / 1600xx (or 0091 / 91 prefixed)
    - domestic 140 / 1600 prefixes
    """
    try:
        cleaned = _strip_phone_formatting(phone_e164)
    except ValueError:
        return False

    if cleaned.startswith("00"):
        cleaned = f"+{cleaned[2:]}"

    if cleaned.startswith("+91"):
        national = cleaned[3:]
        return (
            national.isdigit()
            and len(national) >= 4
            and (national.startswith("140") or national.startswith("160"))
        )

    if cleaned.startswith("+"):
        return False

    if not cleaned.isdigit():
        return False

    if cleaned.startswith("91") and len(cleaned) >= 12:
        national = cleaned[2:]
        return national.startswith("140") or national.startswith("160")

    return len(cleaned) >= 6 and (
        cleaned.startswith("140") or cleaned.startswith("1600")
    )
