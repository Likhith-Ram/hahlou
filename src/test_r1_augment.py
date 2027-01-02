"""Unit tests for src/r1_augment.py."""

from __future__ import annotations

import numpy as np
import pytest

from src.r1_augment import (
    DEFAULT_SAMPLE_RATE,
    add_white_noise_snr,
    augment_waveform,
    decode_g711_alaw,
    decode_g711_mulaw,
    encode_g711_alaw,
    encode_g711_mulaw,
    isd_additive_noise,
    lnl_convolutive_noise,
    prepend_lead_in,
    rawboost_augment,
    resample_audio,
    simulate_g711,
    simulate_packet_loss,
    simulate_partial_fake,
    simulate_rir_reverb,
    simulate_telephony_8k,
    ssi_additive_noise,
)


def _sine(freq_hz: float = 440.0, duration_s: float = 1.5, amp: float = 0.25) -> np.ndarray:
    t = np.arange(int(DEFAULT_SAMPLE_RATE * duration_s), dtype=np.float32) / DEFAULT_SAMPLE_RATE
    return (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def test_g711_mulaw_and_alaw_roundtrip_preserve_signal() -> None:
    sig = _sine(freq_hz=500.0, duration_s=1.0, amp=0.35)
    mu_dec = decode_g711_mulaw(encode_g711_mulaw(sig))
    a_dec = decode_g711_alaw(encode_g711_alaw(sig))
    assert mu_dec.shape == sig.shape
    assert a_dec.shape == sig.shape
    assert np.all(np.isfinite(mu_dec)) and np.all(np.isfinite(a_dec))
    # Companding SQNR for sine at -9 dBFS should be comfortably > 25 dB.
    for dec in (mu_dec, a_dec):
        err = float(np.mean((sig - dec) ** 2))
        pwr = float(np.mean(sig ** 2))
        assert 10.0 * np.log10(pwr / max(err, 1e-12)) > 25.0


def test_simulate_telephony_and_g711_attenuate_high_band() -> None:
    high = _sine(freq_hz=6000.0, duration_s=1.0, amp=0.3)
    nb = simulate_telephony_8k(high)
    mu = simulate_g711(high, variant="mulaw")
    al = simulate_g711(high, variant="alaw")
    for out in (nb, mu, al):
        assert len(out) == len(high)
        assert float(np.sqrt(np.mean(out ** 2))) < 0.05
    with pytest.raises(ValueError, match="Unsupported G.711"):
        simulate_g711(high, variant="invalid")


def test_resample_noise_plc_reverb_lead_in_and_partial_fake() -> None:
    rng = np.random.default_rng(7)
    sig = _sine(freq_hz=300.0, duration_s=2.0, amp=0.2)
    assert len(resample_audio(sig, 16_000, 8_000)) == len(sig) // 2

    noisy = add_white_noise_snr(sig, snr_db=15.0, rng=rng)
    assert len(noisy) == len(sig) and np.all(np.isfinite(noisy))
    assert float(np.mean((noisy - sig) ** 2)) > 0.0

    for mode in ("zero", "repeat", "comfort_noise"):
        plc = simulate_packet_loss(sig, loss_rate=0.25, mode=mode, rng=rng)
        assert len(plc) == len(sig) and np.all(np.isfinite(plc))
    with pytest.raises(ValueError, match="Unsupported PLC"):
        simulate_packet_loss(sig, mode="bad")

    rev = simulate_rir_reverb(sig, rt60_s=0.25, wet_mix=0.3, rng=rng)
    assert len(rev) == len(sig) and np.all(np.isfinite(rev))

    delayed = prepend_lead_in(sig, lead_s=1.0, rng=rng)
    assert len(delayed) == len(sig) + DEFAULT_SAMPLE_RATE

    spliced = simulate_partial_fake(sig, _sine(freq_hz=600.0, duration_s=2.0), ai_ratio=0.5, rng=rng)
    assert len(spliced) >= DEFAULT_SAMPLE_RATE and np.all(np.isfinite(spliced))


def test_rawboost_modes_and_augment_waveform() -> None:
    rng = np.random.default_rng(123)
    sig = _sine(freq_hz=280.0, duration_s=1.5, amp=0.25)

    for fn in (lnl_convolutive_noise, isd_additive_noise, ssi_additive_noise):
        out = fn(sig) if fn is isd_additive_noise else fn(sig, rng=rng)
        assert out.shape == sig.shape
        assert np.all(np.isfinite(out))
        assert float(np.max(np.abs(out))) <= 1.0

    for algo in (1, 2, 3, 4, 5):
        out = rawboost_augment(sig, algo=algo, rng=rng)
        assert out.shape == sig.shape and np.all(np.isfinite(out))
    with pytest.raises(ValueError, match="Unsupported RawBoost"):
        rawboost_augment(sig, algo=99)

    aug, regime = augment_waveform(
        sig,
        rng=np.random.default_rng(9),
        p_rawboost=1.0,
        p_telephony=1.0,
        p_plc=1.0,
        p_reverb=1.0,
        p_lead_in=1.0,
        p_white_noise=1.0,
    )
    assert len(aug) > len(sig)
    assert np.all(np.isfinite(aug))
    assert regime in ("wideband_clean", "narrowband_8k", "noisy_lt18db")


def test_empty_and_nonfinite_inputs_handled_safely() -> None:
    empty = np.array([], dtype=np.float32)
    assert rawboost_augment(empty, algo=4).size == 0
    assert simulate_g711(empty).size == 0
    assert simulate_telephony_8k(empty).size == 0
    nan_sig = np.array([np.nan, np.inf, -np.inf, 0.1], dtype=np.float32)
    out = simulate_g711(nan_sig)
    assert np.all(np.isfinite(out))
