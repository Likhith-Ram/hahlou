"""
src/r1_augment.py — R1 telephony, codec, and RawBoost waveform augmentations.

Pure NumPy/SciPy primitives (no PyTorch or librosa imports) so the exact same
module runs both locally for eval stress-set construction and inside Kaggle /
Colab GPU training dataloaders.

Implements:
  - RawBoost online waveform augmentations (Tak et al., ICASSP 2022,
    arXiv:2111.04433): LnL convolutive noise, ISD impulsive noise, SSI
    stationary colored noise, and combined algorithm modes 1-5.
  - ITU-T G.711 mu-law and A-law 8 kHz narrowband PSTN companding round-trips.
  - Narrowband 8 kHz resampling simulation (matching ``src/prepare_eval.py``).
  - Packet-loss concealment (PLC) bursts: zero-fill, frame repeat, comfort noise.
  - Lightweight synthetic room impulse response (RIR) reverberation.
  - Ambient lead-in padding (matching ``delayed_3s``) and partial-fake splicing.
  - Optional ``ffmpeg`` codec round-trip helper (AMR-NB, AMR-WB, Opus, AAC-LC, MP3)
    when ``ffmpeg`` is installed on PATH.
"""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

import numpy as np
from scipy.signal import butter, lfilter, resample_poly

DEFAULT_SAMPLE_RATE: int = 16_000
_EPS: float = 1e-12


def _as_mono_f32(y: np.ndarray) -> np.ndarray:
    """Convert input array to finite contiguous mono float32 waveform."""
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if arr.size == 0:
        return arr.copy()
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)
    return np.asarray(arr, dtype=np.float32)


def _normalize_peak(y: np.ndarray, max_peak: float = 0.99) -> np.ndarray:
    """Scale down only if absolute peak exceeds ``max_peak``."""
    if y.size == 0:
        return y
    peak = float(np.max(np.abs(y)))
    if peak > max_peak and math.isfinite(peak):
        return (y * (max_peak / peak)).astype(np.float32)
    return y.astype(np.float32, copy=False)


def _rng_or_default(rng: Optional[np.random.Generator]) -> np.random.Generator:
    return rng if rng is not None else np.random.default_rng()


# ── ITU-T G.711 mu-law / A-law companding ─────────────────────────────────


def _build_mulaw_decode_lut() -> np.ndarray:
    lut = np.empty(256, dtype=np.float32)
    bias = 0x84
    for u in range(256):
        u_inv = (~u) & 0xFF
        t = ((u_inv & 0x0F) << 3) + bias
        t <<= (u_inv & 0x70) >> 4
        val = (bias - t) if (u_inv & 0x80) else (t - bias)
        lut[u] = val / 32768.0
    return lut


def _build_alaw_decode_lut() -> np.ndarray:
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


_MULAW_DEC_LUT: np.ndarray = _build_mulaw_decode_lut()
_ALAW_DEC_LUT: np.ndarray = _build_alaw_decode_lut()


def encode_g711_mulaw(y: np.ndarray) -> np.ndarray:
    """Vectorized ITU-T G.711 mu-law encoder (float32 [-1, 1] -> uint8)."""
    arr = np.clip(_as_mono_f32(y), -1.0, 1.0)
    pcm = np.round(arr * 32767.0).astype(np.int32)
    sign = np.where(pcm < 0, 0x80, 0x00).astype(np.int32)
    mag = np.minimum(np.abs(pcm) + 0x84, 0x7FFF)
    # Determine segment exponent (0..7) matching standard G.711 breakpoints.
    exp = np.zeros_like(mag)
    for shift in range(1, 8):
        exp = np.where(mag >= (0x100 << (shift - 1)), shift, exp)
    mantissa = (mag >> (exp + 3)) & 0x0F
    code = ~(sign | (exp << 4) | mantissa) & 0xFF
    return code.astype(np.uint8)


def decode_g711_mulaw(codes: np.ndarray) -> np.ndarray:
    """Vectorized ITU-T G.711 mu-law decoder (uint8 -> float32)."""
    return _MULAW_DEC_LUT[np.asarray(codes, dtype=np.uint8)].copy()


def encode_g711_alaw(y: np.ndarray) -> np.ndarray:
    """Vectorized ITU-T G.711 A-law encoder (float32 [-1, 1] -> uint8)."""
    arr = np.clip(_as_mono_f32(y), -1.0, 1.0)
    pcm = np.round(arr * 32767.0).astype(np.int32)
    sign = np.where(pcm >= 0, 0x80, 0x00).astype(np.int32)
    mag = np.minimum(np.abs(pcm), 0x7FFF)
    seg = np.zeros_like(mag)
    for s in range(1, 8):
        seg = np.where(mag >= (0x100 << (s - 1)), s, seg)
    mantissa = np.where(seg == 0, (mag >> 4) & 0x0F, (mag >> (seg + 3)) & 0x0F)
    code = (sign | (seg << 4) | mantissa) ^ 0x55
    return (code & 0xFF).astype(np.uint8)


def decode_g711_alaw(codes: np.ndarray) -> np.ndarray:
    """Vectorized ITU-T G.711 A-law decoder (uint8 -> float32)."""
    return _ALAW_DEC_LUT[np.asarray(codes, dtype=np.uint8)].copy()


def resample_audio(y: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Polyphase resampling between integer sample rates."""
    arr = _as_mono_f32(y)
    if arr.size == 0 or orig_sr == target_sr:
        return arr
    g = math.gcd(int(orig_sr), int(target_sr))
    up = int(target_sr) // g
    down = int(orig_sr) // g
    return resample_poly(arr, up, down).astype(np.float32)


def simulate_telephony_8k(y: np.ndarray, sr: int = DEFAULT_SAMPLE_RATE) -> np.ndarray:
    """Bandlimit via 8 kHz narrowband round-trip and restore original length."""
    arr = _as_mono_f32(y)
    if arr.size == 0:
        return arr
    y8 = resample_audio(arr, sr, 8_000)
    y_back = resample_audio(y8, 8_000, sr)
    return _match_length(y_back, len(arr))


def simulate_g711(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    variant: str = "mulaw",
) -> np.ndarray:
    """Simulate an 8 kHz PSTN G.711 mu-law or A-law codec round-trip."""
    arr = _as_mono_f32(y)
    if arr.size == 0:
        return arr
    y8 = resample_audio(arr, sr, 8_000)
    if variant == "mulaw":
        y8_q = decode_g711_mulaw(encode_g711_mulaw(y8))
    elif variant == "alaw":
        y8_q = decode_g711_alaw(encode_g711_alaw(y8))
    else:
        raise ValueError(f"Unsupported G.711 variant '{variant}'. Expected 'mulaw' or 'alaw'.")
    return _normalize_peak(_match_length(resample_audio(y8_q, 8_000, sr), len(arr)))


def _match_length(y: np.ndarray, target_len: int) -> np.ndarray:
    if len(y) == target_len:
        return y.astype(np.float32, copy=False)
    if len(y) > target_len:
        return y[:target_len].astype(np.float32, copy=False)
    out = np.zeros(target_len, dtype=np.float32)
    out[:len(y)] = y
    return out


# ── Noise, PLC, reverb, lead-in, and partial-fake splicing ────────────────


def add_white_noise_snr(
    y: np.ndarray,
    snr_db: float = 15.0,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """Add stationary white Gaussian noise at a target SNR (dB)."""
    arr = _as_mono_f32(y)
    if arr.size == 0:
        return arr
    gen = _rng_or_default(rng)
    sig_power = float(np.mean(np.square(arr, dtype=np.float64))) + _EPS
    noise_power = sig_power / (10.0 ** (snr_db / 10.0))
    noise = gen.normal(0.0, math.sqrt(noise_power), size=arr.shape).astype(np.float32)
    return _normalize_peak(arr + noise)


def simulate_packet_loss(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    loss_rate: float = 0.08,
    min_frame_ms: float = 20.0,
    max_frame_ms: float = 60.0,
    mode: str = "repeat",
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """
    Simulate VoIP/cellular packet-loss concealment (PLC) burst dropouts.

    Supported ``mode`` values:
      - ``zero``: zero-fill dropped frames
      - ``repeat``: repeat the previous surviving frame with gentle decay
      - ``comfort_noise``: replace dropped frames with low-level Gaussian noise
    """
    arr = _as_mono_f32(y).copy()
    if arr.size == 0 or loss_rate <= 0.0:
        return arr
    if mode not in ("zero", "repeat", "comfort_noise"):
        raise ValueError(f"Unsupported PLC mode '{mode}'.")
    gen = _rng_or_default(rng)
    lo = max(1, int(sr * (min_frame_ms / 1000.0)))
    hi = max(lo, int(sr * (max_frame_ms / 1000.0)))
    rms = float(np.sqrt(np.mean(np.square(arr, dtype=np.float64)))) + 1e-6

    idx = 0
    while idx < len(arr):
        frame_len = int(gen.integers(lo, hi + 1))
        end = min(len(arr), idx + frame_len)
        seg_len = end - idx
        if gen.random() < loss_rate:
            if mode == "zero":
                arr[idx:end] = 0.0
            elif mode == "repeat":
                if idx > 0:
                    src_start = max(0, idx - seg_len)
                    prev = arr[src_start:idx]
                    if len(prev) > 0:
                        rep = np.resize(prev, seg_len) * 0.7
                        arr[idx:end] = rep.astype(np.float32)
                    else:
                        arr[idx:end] = 0.0
                else:
                    arr[idx:end] = 0.0
            else:
                arr[idx:end] = gen.normal(0.0, rms * 0.05, size=seg_len).astype(np.float32)
        idx = end
    return arr


def simulate_rir_reverb(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    rt60_s: float = 0.25,
    wet_mix: float = 0.25,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """Apply lightweight synthetic room impulse response (RIR) reverberation."""
    arr = _as_mono_f32(y)
    if arr.size == 0 or wet_mix <= 0.0 or rt60_s <= 0.01:
        return arr
    gen = _rng_or_default(rng)
    ir_len = max(32, int(sr * min(rt60_s, 1.0)))
    t = np.arange(ir_len, dtype=np.float32) / float(sr)
    decay = np.exp(-6.9078 * t / rt60_s).astype(np.float32)
    ir = gen.normal(0.0, 1.0, size=ir_len).astype(np.float32) * decay
    # Add direct path + sparse early reflections.
    ir[0] = 1.0
    for delay_ms, gain in ((7.0, 0.45), (13.0, 0.30), (21.0, 0.20)):
        pos = int(sr * delay_ms / 1000.0)
        if pos < ir_len:
            ir[pos] += gain
    ir_norm = float(np.sqrt(np.sum(np.square(ir, dtype=np.float64)))) + _EPS
    ir /= ir_norm

    # FFT convolution via numpy to stay lightweight and deterministic.
    n_fft = 1 << (len(arr) + ir_len - 1).bit_length()
    wet = np.fft.irfft(np.fft.rfft(arr, n_fft) * np.fft.rfft(ir, n_fft), n_fft)[:len(arr)]
    wet = wet.astype(np.float32)
    out = (1.0 - wet_mix) * arr + wet_mix * wet
    # Preserve approximate RMS energy.
    in_rms = float(np.sqrt(np.mean(np.square(arr, dtype=np.float64)))) + _EPS
    out_rms = float(np.sqrt(np.mean(np.square(out, dtype=np.float64)))) + _EPS
    out = out * (in_rms / out_rms)
    return _normalize_peak(out)


def prepend_lead_in(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    lead_s: float = 3.5,
    ambient_rms: float = 0.002,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """Prepend quiet ambient room noise lead-in (mirrors ``delayed_3s`` eval)."""
    arr = _as_mono_f32(y)
    if lead_s <= 0.0:
        return arr
    gen = _rng_or_default(rng)
    lead = gen.normal(0.0, ambient_rms, size=int(sr * lead_s)).astype(np.float32)
    return np.concatenate([lead, arr]).astype(np.float32)


def simulate_partial_fake(
    human_wav: np.ndarray,
    ai_wav: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    ai_ratio: float = 0.5,
    crossfade_ms: float = 15.0,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """Splice an AI segment into a human utterance with smooth crossfade."""
    h = _as_mono_f32(human_wav)
    a = _as_mono_f32(ai_wav)
    if h.size == 0 or a.size == 0:
        return h if a.size == 0 else a
    gen = _rng_or_default(rng)
    target_len = max(len(h), min(len(h) + len(a), int(sr * 6.0)))
    ai_len = max(int(sr * 0.5), min(len(a), int(target_len * max(0.15, min(0.85, ai_ratio)))))
    human_len = max(int(sr * 0.5), min(len(h), target_len - ai_len))

    a_start = int(gen.integers(0, max(1, len(a) - ai_len + 1)))
    h_start = int(gen.integers(0, max(1, len(h) - human_len + 1)))
    a_seg = a[a_start:a_start + ai_len]
    h_seg = h[h_start:h_start + human_len]

    first, second = (h_seg, a_seg) if gen.random() < 0.5 else (a_seg, h_seg)
    fade = min(int(sr * crossfade_ms / 1000.0), len(first) // 4, len(second) // 4)
    if fade <= 1:
        return _normalize_peak(np.concatenate([first, second]).astype(np.float32))
    w_out = np.linspace(1.0, 0.0, fade, dtype=np.float32)
    w_in = 1.0 - w_out
    mid = first[-fade:] * w_out + second[:fade] * w_in
    return _normalize_peak(np.concatenate([first[:-fade], mid, second[fade:]]).astype(np.float32))


# ── RawBoost (Tak et al., ICASSP 2022, arXiv:2111.04433) ──────────────────


def _rand_range(rng: np.random.Generator, low: float, high: float) -> float:
    return float(rng.uniform(low, high))


def _gen_notch_coeffs(
    n_bands: int,
    min_f: float,
    max_f: float,
    min_bw: float,
    max_bw: float,
    min_coeff: int,
    max_coeff: int,
    min_g: float,
    max_g: float,
    sr: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Build cascaded FIR notch/band-filter kernel for RawBoost LnL/SSI."""
    kernel = np.array([1.0], dtype=np.float64)
    nyq = sr / 2.0
    for _ in range(n_bands):
        fc = _rand_range(rng, min_f, max_f)
        bw = _rand_range(rng, min_bw, max_bw)
        f1 = max(20.0, fc - bw / 2.0)
        f2 = min(nyq - 20.0, fc + bw / 2.0)
        if f2 <= f1 + 10.0:
            continue
        order = int(rng.integers(min_coeff, max_coeff + 1))
        if order % 2 == 0:
            order += 1
        # Use Butterworth bandstop/bandpass impulse approximation via filt design.
        b_band, a_band = butter(2, [f1 / nyq, f2 / nyq], btype="bandpass")
        impulse = np.zeros(order, dtype=np.float64)
        impulse[order // 2] = 1.0
        fir = lfilter(b_band, a_band, impulse)
        gain_db = _rand_range(rng, min_g, max_g)
        gain_lin = 10.0 ** (gain_db / 20.0)
        # Blend bandpass notch response.
        unit = np.zeros(order, dtype=np.float64)
        unit[order // 2] = 1.0
        filt = unit - (1.0 - gain_lin) * fir
        kernel = np.convolve(kernel, filt)
    max_abs = float(np.max(np.abs(kernel)))
    if max_abs > 1e-6:
        kernel = kernel / max_abs
    return kernel.astype(np.float32)


def lnl_convolutive_noise(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    n_bands: int = 5,
    min_f: float = 20.0,
    max_f: float = 8_000.0,
    min_bw: float = 100.0,
    max_bw: float = 1_000.0,
    min_coeff: int = 10,
    max_coeff: int = 100,
    min_g: float = -10.0,
    max_g: float = 0.0,
    min_bias_lin_nonlin: float = 5.0,
    max_bias_lin_nonlin: float = 20.0,
    n_f: int = 5,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """RawBoost Algorithm 1: Linear and Non-linear convolutive noise (LnL)."""
    arr = _as_mono_f32(y)
    if arr.size == 0:
        return arr
    gen = _rng_or_default(rng)
    nyq = sr / 2.0
    hi_f = min(max_f, nyq - 50.0)
    out = np.zeros_like(arr, dtype=np.float64)
    x = arr.astype(np.float64)
    for i in range(max(1, n_f)):
        order = i + 1
        b = _gen_notch_coeffs(
            n_bands, min_f, hi_f, min_bw, max_bw, min_coeff, max_coeff, min_g, max_g, sr, gen
        )
        y_k = np.convolve(x ** order, b, mode="same")
        if i == 0:
            scale = _rand_range(gen, min_bias_lin_nonlin, max_bias_lin_nonlin)
            y_k = y_k * (10.0 ** (-scale / 20.0)) if scale > 0 else y_k
        else:
            y_k = y_k / (np.max(np.abs(y_k)) + _EPS) * (0.05 / order)
        out += y_k
    out_rms = float(np.sqrt(np.mean(np.square(out)))) + _EPS
    in_rms = float(np.sqrt(np.mean(np.square(x)))) + _EPS
    out = out * (in_rms / out_rms)
    return _normalize_peak(out.astype(np.float32))


def isd_additive_noise(
    y: np.ndarray,
    p_percent: float = 10.0,
    g_sd: float = 2.0,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """RawBoost Algorithm 2: Impulsive signal-dependent additive noise (ISD)."""
    arr = _as_mono_f32(y)
    if arr.size == 0 or p_percent <= 0.0:
        return arr
    gen = _rng_or_default(rng)
    beta = _rand_range(gen, 0.0, p_percent) / 100.0
    if beta <= 0.0:
        return arr.copy()
    mask = gen.random(arr.shape) < beta
    if not np.any(mask):
        return arr.copy()
    f_r = gen.uniform(-1.0, 1.0, size=arr.shape).astype(np.float32) * (
        gen.uniform(-1.0, 1.0, size=arr.shape).astype(np.float32)
    )
    noise = (g_sd * arr * f_r) * mask.astype(np.float32)
    return _normalize_peak(arr + noise)


def ssi_additive_noise(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    snr_min_db: float = 10.0,
    snr_max_db: float = 40.0,
    n_bands: int = 5,
    min_f: float = 20.0,
    max_f: float = 8_000.0,
    min_bw: float = 100.0,
    max_bw: float = 1_000.0,
    min_coeff: int = 10,
    max_coeff: int = 100,
    min_g: float = -10.0,
    max_g: float = 0.0,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """RawBoost Algorithm 3: Stationary signal-independent colored noise (SSI)."""
    arr = _as_mono_f32(y)
    if arr.size == 0:
        return arr
    gen = _rng_or_default(rng)
    nyq = sr / 2.0
    hi_f = min(max_f, nyq - 50.0)
    white = gen.normal(0.0, 1.0, size=arr.shape).astype(np.float32)
    b = _gen_notch_coeffs(
        n_bands, min_f, hi_f, min_bw, max_bw, min_coeff, max_coeff, min_g, max_g, sr, gen
    )
    colored = np.convolve(white, b, mode="same").astype(np.float32)
    noise_norm = float(np.sum(np.square(colored, dtype=np.float64))) + _EPS
    sig_norm = float(np.sum(np.square(arr, dtype=np.float64))) + _EPS
    snr_db = _rand_range(gen, snr_min_db, snr_max_db)
    scale = math.sqrt(sig_norm / (noise_norm * (10.0 ** (snr_db / 10.0))))
    return _normalize_peak(arr + (colored * scale).astype(np.float32))


def rawboost_augment(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    algo: int = 4,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """
    Apply RawBoost augmentation matching paper algorithm numbering:
      1 = LnL, 2 = ISD, 3 = SSI, 4 = LnL+ISD+SSI (series), 5 = LnL+ISD (series).
    """
    gen = _rng_or_default(rng)
    out = _as_mono_f32(y)
    if out.size == 0:
        return out
    if algo == 1:
        return lnl_convolutive_noise(out, sr=sr, rng=gen)
    if algo == 2:
        return isd_additive_noise(out, rng=gen)
    if algo == 3:
        return ssi_additive_noise(out, sr=sr, rng=gen)
    if algo == 4:
        out = lnl_convolutive_noise(out, sr=sr, rng=gen)
        out = isd_additive_noise(out, rng=gen)
        return ssi_additive_noise(out, sr=sr, rng=gen)
    if algo == 5:
        out = lnl_convolutive_noise(out, sr=sr, rng=gen)
        return isd_additive_noise(out, rng=gen)
    raise ValueError(f"Unsupported RawBoost algo={algo}. Expected 1..5.")


# ── Optional real ffmpeg codec round-trip ─────────────────────────────────


def has_ffmpeg() -> bool:
    """Return True if ``ffmpeg`` is available on PATH."""
    return shutil.which("ffmpeg") is not None


_FFMPEG_CODEC_SPECS: dict[str, tuple[str, list[str]]] = {
    "amr_nb": (".amr", ["-ar", "8000", "-ac", "1", "-c:a", "libopencore_amrnb", "-b:a", "12.2k"]),
    "amr_wb": (".awb", ["-ar", "16000", "-ac", "1", "-c:a", "libvo_amrwbenc", "-b:a", "15.85k"]),
    "ogg_opus": (".ogg", ["-ar", "16000", "-ac", "1", "-c:a", "libopus", "-b:a", "16k"]),
    "aac_m4a": (".m4a", ["-ar", "16000", "-ac", "1", "-c:a", "aac", "-b:a", "24k"]),
    "mp3": (".mp3", ["-ar", "16000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "32k"]),
}


def transcode_codec_ffmpeg(
    y: np.ndarray,
    codec: str,
    sr: int = DEFAULT_SAMPLE_RATE,
) -> np.ndarray:
    """Round-trip mono float32 audio through a real ``ffmpeg`` codec."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg is not installed on PATH.")
    if codec not in _FFMPEG_CODEC_SPECS:
        raise ValueError(f"Unsupported codec '{codec}'. Choose from {sorted(_FFMPEG_CODEC_SPECS)}.")
    import soundfile as sf

    arr = _as_mono_f32(y)
    ext, enc_args = _FFMPEG_CODEC_SPECS[codec]
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.wav"
        enc = Path(tmp) / f"mid{ext}"
        dec = Path(tmp) / "out.wav"
        sf.write(src, arr, sr, subtype="PCM_16")
        r1 = subprocess.run(
            [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), *enc_args, str(enc)],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if r1.returncode != 0 or not enc.exists():
            raise RuntimeError(f"ffmpeg encode failed for {codec}: {r1.stderr.decode(errors='ignore')}")
        r2 = subprocess.run(
            [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(enc), "-ar", str(sr), "-ac", "1", str(dec)],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if r2.returncode != 0 or not dec.exists():
            raise RuntimeError(f"ffmpeg decode failed for {codec}: {r2.stderr.decode(errors='ignore')}")
        out, _ = sf.read(dec, dtype="float32")
    return _normalize_peak(_match_length(_as_mono_f32(out), len(arr)))


# ── Unified stochastic training augmentation pipeline ─────────────────────


def augment_waveform(
    y: np.ndarray,
    sr: int = DEFAULT_SAMPLE_RATE,
    rng: Optional[np.random.Generator] = None,
    p_rawboost: float = 0.55,
    p_telephony: float = 0.45,
    p_plc: float = 0.25,
    p_reverb: float = 0.25,
    p_lead_in: float = 0.20,
    p_white_noise: float = 0.25,
    p_ffmpeg_codec: float = 0.0,
) -> tuple[np.ndarray, str]:
    """
    Apply a randomized telecom + RawBoost chain and return ``(wav, regime_tag)``.

    The returned ``regime_tag`` labels the dominant simulated condition
    (``wideband_clean``, ``narrowband_8k``, or ``noisy_lt18db``) so callers can
    optionally train domain-adversarial (GRL) heads or track slice coverage.
    """
    gen = _rng_or_default(rng)
    out = _as_mono_f32(y)
    regime = "wideband_clean"
    if out.size == 0:
        return out, regime

    if gen.random() < p_rawboost:
        algo = int(gen.choice([1, 2, 3, 4, 5]))
        out = rawboost_augment(out, sr=sr, algo=algo, rng=gen)
        if algo in (3, 4):
            regime = "noisy_lt18db"

    if gen.random() < p_reverb:
        rt60 = _rand_range(gen, 0.12, 0.45)
        mix = _rand_range(gen, 0.10, 0.35)
        out = simulate_rir_reverb(out, sr=sr, rt60_s=rt60, wet_mix=mix, rng=gen)

    if gen.random() < p_telephony:
        choice = gen.random()
        if choice < 0.45:
            out = simulate_g711(out, sr=sr, variant="mulaw")
        elif choice < 0.75:
            out = simulate_g711(out, sr=sr, variant="alaw")
        else:
            out = simulate_telephony_8k(out, sr=sr)
        regime = "narrowband_8k"

    if p_ffmpeg_codec > 0.0 and has_ffmpeg() and gen.random() < p_ffmpeg_codec:
        codec = str(gen.choice(["ogg_opus", "aac_m4a", "mp3"]))
        try:
            out = transcode_codec_ffmpeg(out, codec=codec, sr=sr)
            if codec in ("amr_nb",):
                regime = "narrowband_8k"
        except RuntimeError:
            pass

    if gen.random() < p_plc:
        mode = str(gen.choice(["zero", "repeat", "comfort_noise"]))
        out = simulate_packet_loss(
            out,
            sr=sr,
            loss_rate=_rand_range(gen, 0.03, 0.15),
            mode=mode,
            rng=gen,
        )

    if gen.random() < p_white_noise:
        snr_db = _rand_range(gen, 8.0, 22.0)
        out = add_white_noise_snr(out, snr_db=snr_db, rng=gen)
        if snr_db < 18.0:
            regime = "noisy_lt18db"

    if gen.random() < p_lead_in:
        lead_s = _rand_range(gen, 0.5, 3.5)
        out = prepend_lead_in(out, sr=sr, lead_s=lead_s, rng=gen)

    return _normalize_peak(out), regime
