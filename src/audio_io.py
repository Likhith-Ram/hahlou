"""
src/audio_io.py — Audio decoding: bytes → float32 PCM numpy array.

Zero Streamlit imports. Strategy:
  A (container codecs): ffmpeg subprocess when available (M4A/AAC/WebM)
  B (preferred)       : miniaudio — native C decoder, handles MP3/WAV/FLAC/OGG
  C (fallback)        : soundfile + librosa.resample — WAV/FLAC/OGG/Opus/MP3
"""

import io
import shutil
import subprocess

import librosa
import numpy as np
import soundfile as sf

from src.config import SAMPLE_RATE

# Optional miniaudio — present when installed, absent in some CI envs.
try:
    import miniaudio
    _MINIAUDIO_OK: bool = True
except ImportError:
    _MINIAUDIO_OK = False

FFMPEG_CONTAINER_EXTS: frozenset[str] = frozenset({"m4a", "aac", "webm", "weba"})


def has_ffmpeg_decoder() -> bool:
    """Return True if an ``ffmpeg`` binary is available on PATH."""
    return shutil.which("ffmpeg") is not None


def _decode_via_ffmpeg(audio_bytes: bytes, ext: str) -> np.ndarray:
    """Decode M4A/AAC/WebM bytes to 16 kHz mono float32 PCM via ffmpeg."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(
            f"Cannot decode {ext.upper()} files without ffmpeg/AAC support. "
            "Please convert to WAV, FLAC, OGG, or MP3."
        )
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-f",
            "wav",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "pipe:1",
        ],
        input=audio_bytes,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(
            f"ffmpeg could not decode the {ext.upper()} file."
        )
    data, native_sr = sf.read(io.BytesIO(proc.stdout), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    if native_sr != SAMPLE_RATE:
        data = librosa.resample(data, orig_sr=native_sr, target_sr=SAMPLE_RATE)
    return np.asarray(data, dtype=np.float32)


def _decode_audio_bytes(audio_bytes: bytes, ext: str) -> np.ndarray:
    """
    Decode raw upload bytes to a float32 mono PCM array at SAMPLE_RATE.

    Parameters
    ----------
    audio_bytes : bytes
        Raw audio file content (as read from an uploaded file).
    ext : str
        File extension without dot, lower-case (e.g. ``"wav"``, ``"mp3"``).

    Returns
    -------
    np.ndarray
        1-D float32 array of PCM samples, resampled to SAMPLE_RATE.

    Raises
    ------
    RuntimeError
        If decoding fails for any reason, or if M4A/AAC/WebM is requested
        without ffmpeg available.
    """
    clean_ext = ext.lstrip(".").lower()
    if clean_ext in FFMPEG_CONTAINER_EXTS:
        return _decode_via_ffmpeg(audio_bytes, clean_ext)

    miniaudio_err: Exception | None = None
    if _MINIAUDIO_OK:
        # Strategy B — miniaudio (MP3/WAV/FLAC/OGG-Vorbis, no ffmpeg)
        try:
            decoded = miniaudio.decode(
                audio_bytes,
                output_format=miniaudio.SampleFormat.FLOAT32,
                nchannels=1,
                sample_rate=SAMPLE_RATE,
            )
            return np.frombuffer(decoded.samples, dtype=np.float32).copy()
        except miniaudio.DecodeError as exc:
            # Fall through to soundfile (handles OGG-Opus via libsndfile >= 1.2).
            miniaudio_err = exc
        except Exception as exc:
            raise RuntimeError(f"Decode error: {exc}") from exc

    # Strategy C — soundfile fallback (WAV/FLAC/OGG/Opus, plus MP3 on libsndfile >= 1.2)
    try:
        data, native_sr = sf.read(
            io.BytesIO(audio_bytes), dtype="float32", always_2d=False
        )
    except Exception as exc:
        if miniaudio_err is not None:
            raise RuntimeError(
                f"miniaudio could not decode the {clean_ext.upper()} file: {miniaudio_err}. "
                f"soundfile fallback also failed: {exc}. Try converting to WAV or FLAC."
            ) from exc
        hint = (
            " Install miniaudio (pip install miniaudio) or upload WAV/FLAC."
            if clean_ext == "mp3"
            else ""
        )
        raise RuntimeError(
            f"soundfile could not decode the {clean_ext.upper()} file: {exc}.{hint}"
        ) from exc
    if data.ndim > 1:
        data = data.mean(axis=1)  # stereo → mono
    if native_sr != SAMPLE_RATE:
        try:
            data = librosa.resample(data, orig_sr=native_sr, target_sr=SAMPLE_RATE)
        except Exception as exc:
            raise RuntimeError(
                f"Failed to resample from {native_sr} Hz to {SAMPLE_RATE} Hz: {exc}"
            ) from exc
    return np.asarray(data, dtype=np.float32)
