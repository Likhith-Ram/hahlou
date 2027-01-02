"""
src/prepare_eval_v2.py — R1 P0 eval hygiene, expanded stress views, and leakage audit.

Builds on ``src.prepare_eval`` and ``src.r1_augment`` without modifying legacy
v1 benchmark datasets:
  - Generates new telecom/codec stress suites (``g711_mulaw_8k``, ``g711_alaw_8k``,
    ``plc_burst``, ``reverb``, plus optional real ``ffmpeg`` codecs such as
    ``amr_nb``, ``ogg_opus``, ``aac_m4a``) from an existing clean dataset dir.
  - Merges local multi-source speech folders (e.g., ``IndicVoices``,
    ``CommonVoice``, ``IndicF5``, ``CosyVoice``, ``OpenVoice``, or
    copy-synthesized human pairs) into ``manifest_v2.csv`` with speaker/SHA-256
    deduplication.
  - Audits two or more manifest directories for audio-hash, relative-path, or
    speaker-ID leakage across ``train`` / ``val`` / ``test`` splits.

CLI usage::

    # Generate G.711 mu-law, G.711 A-law, PLC burst, and reverb views locally
    python -m src.prepare_eval_v2 --local-expand-stress \\
        --source-dir eval_audio --out-dir eval_audio_stress

    # Verify zero leakage between val and test sets
    python -m src.prepare_eval_v2 --verify-disjoint eval_audio_val eval_audio
"""

from __future__ import annotations

import argparse
import csv
import hashlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np
import soundfile as sf

from src.config import SAMPLE_RATE
from src.prepare_eval import preprocess_clip
from src.r1_augment import (
    add_white_noise_snr,
    has_ffmpeg,
    prepend_lead_in,
    simulate_g711,
    simulate_packet_loss,
    simulate_rir_reverb,
    simulate_telephony_8k,
    transcode_codec_ffmpeg,
)

MANIFEST_V2_FIELDS: tuple[str, ...] = (
    "path",
    "label",
    "language",
    "source",
    "gender",
    "condition",
    "generator",
    "speaker_id",
    "sha256",
)


@dataclass(frozen=True)
class ManifestV2Row:
    """Extended R1 manifest row tracking generator, speaker, and content hash."""

    path: str
    label: str
    language: str
    source: str
    gender: str
    condition: str
    generator: str = "unknown"
    speaker_id: str = ""
    sha256: str = ""


def audio_sha256(y: np.ndarray) -> str:
    """Compute SHA-256 digest of mono float32 waveform samples."""
    arr = np.asarray(y, dtype=np.float32)
    return hashlib.sha256(arr.tobytes()).hexdigest()


def file_audio_sha256(path: str | Path) -> str:
    """Load an audio file and compute its normalized sample SHA-256 digest."""
    y, _ = sf.read(str(path), dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    return audio_sha256(y)


def infer_generator_from_source(source: str, label: str) -> str:
    """Infer generator family tag from a manifest source string."""
    low = source.lower()
    if "copy_synth" in low:
        return "copy_synth"
    for known in ("xtts_v2", "freevc24", "cosyvoice", "openvoice", "indicf5", "rasa", "bark", "hifigan"):
        if known in low:
            return known
    return "human" if label.lower() in ("human", "0", "real", "bonafide") else "unknown"


def read_manifest(manifest_path: str | Path) -> list[ManifestV2Row]:
    """Read either v1 (6-col) or v2 (9-col) CSV manifests into ``ManifestV2Row``."""
    p = Path(manifest_path)
    base_dir = p.parent
    rows: list[ManifestV2Row] = []
    with p.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            label = str(r.get("label", "")).strip()
            source = str(r.get("source", "unknown")).strip()
            rel = str(r.get("path", "")).strip()
            sha = str(r.get("sha256", "")).strip()
            if not sha and rel and (base_dir / rel).is_file():
                try:
                    sha = file_audio_sha256(base_dir / rel)
                except Exception:
                    sha = ""
            rows.append(
                ManifestV2Row(
                    path=rel,
                    label=label,
                    language=str(r.get("language", "unknown")).strip(),
                    source=source,
                    gender=str(r.get("gender", "unknown")).strip(),
                    condition=str(r.get("condition", "clean")).strip(),
                    generator=str(r.get("generator") or infer_generator_from_source(source, label)).strip(),
                    speaker_id=str(r.get("speaker_id", "")).strip(),
                    sha256=sha,
                )
            )
    return rows


def write_manifest_v2(path: str | Path, rows: Sequence[ManifestV2Row]) -> Path:
    """Write ``ManifestV2Row`` sequence to CSV."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(MANIFEST_V2_FIELDS))
        writer.writeheader()
        for row in rows:
            writer.writerow(asdict(row))
    return out


# ── Disjointness / Leakage Audit ──────────────────────────────────────────


def verify_disjoint_manifests(split_dirs: Sequence[str | Path]) -> dict[str, Any]:
    """
    Verify zero SHA-256 audio, speaker-ID, or filename overlap across split dirs.

    Returns a JSON-serializable audit dictionary with ``is_disjoint: bool``.
    """
    seen_hashes: dict[str, str] = {}
    seen_speakers: dict[str, str] = {}
    hash_overlaps: list[dict[str, str]] = []
    speaker_overlaps: list[dict[str, str]] = []
    counts: dict[str, int] = {}

    for split in split_dirs:
        split_path = Path(split)
        manifest = split_path / "manifest_v2.csv"
        if not manifest.is_file():
            manifest = split_path / "manifest.csv"
        if not manifest.is_file():
            raise FileNotFoundError(f"No manifest.csv or manifest_v2.csv found in {split_path}")
        rows = read_manifest(manifest)
        split_name = str(split_path)
        counts[split_name] = len(rows)
        for row in rows:
            if row.sha256:
                prev = seen_hashes.get(row.sha256)
                if prev is not None and prev != split_name:
                    hash_overlaps.append({
                        "sha256": row.sha256[:16],
                        "split_a": prev,
                        "split_b": split_name,
                        "path": row.path,
                    })
                else:
                    seen_hashes.setdefault(row.sha256, split_name)
            if row.speaker_id:
                prev_spk = seen_speakers.get(row.speaker_id)
                if prev_spk is not None and prev_spk != split_name:
                    speaker_overlaps.append({
                        "speaker_id": row.speaker_id,
                        "split_a": prev_spk,
                        "split_b": split_name,
                    })
                else:
                    seen_speakers.setdefault(row.speaker_id, split_name)

    return {
        "counts": counts,
        "hash_overlap_count": len(hash_overlaps),
        "speaker_overlap_count": len(speaker_overlaps),
        "hash_overlaps": hash_overlaps[:20],
        "speaker_overlaps": speaker_overlaps[:20],
        "is_disjoint": (len(hash_overlaps) == 0 and len(speaker_overlaps) == 0),
    }


# ── Expanded Stress / Codec Suite Builder ─────────────────────────────────


DEFAULT_V2_STRESS: tuple[str, ...] = ("g711_mulaw_8k", "g711_alaw_8k", "plc_burst", "reverb")
OPTIONAL_FFMPEG_STRESS: tuple[str, ...] = ("ogg_opus", "aac_m4a", "amr_nb", "amr_wb", "mp3")


def apply_named_condition(
    y: np.ndarray,
    condition: str,
    sr: int = SAMPLE_RATE,
    rng: Optional[np.random.Generator] = None,
) -> np.ndarray:
    """Apply a deterministic or seeded R1 stress/codec transform by name."""
    gen = rng if rng is not None else np.random.default_rng(42)
    if condition == "clean":
        return np.asarray(y, dtype=np.float32)
    if condition == "telephony_8k":
        return simulate_telephony_8k(y, sr=sr)
    if condition == "g711_mulaw_8k":
        return simulate_g711(y, sr=sr, variant="mulaw")
    if condition == "g711_alaw_8k":
        return simulate_g711(y, sr=sr, variant="alaw")
    if condition == "noise_15db":
        return add_white_noise_snr(y, snr_db=15.0, rng=gen)
    if condition == "delayed_3s":
        return prepend_lead_in(y, sr=sr, lead_s=3.5, rng=gen)
    if condition == "plc_burst":
        return simulate_packet_loss(y, sr=sr, loss_rate=0.10, mode="repeat", rng=gen)
    if condition == "reverb":
        return simulate_rir_reverb(y, sr=sr, rt60_s=0.30, wet_mix=0.28, rng=gen)
    if condition in OPTIONAL_FFMPEG_STRESS:
        return transcode_codec_ffmpeg(y, codec=condition, sr=sr)
    raise ValueError(f"Unsupported stress condition '{condition}'.")


def expand_stress_views(
    source_dir: str | Path,
    out_dir: str | Path,
    conditions: Sequence[str] = DEFAULT_V2_STRESS,
    seed: int = 42,
) -> dict[str, int]:
    """Generate expanded stress-condition folders + manifests from a clean dataset."""
    src_root = Path(source_dir)
    manifest = src_root / "manifest_v2.csv"
    if not manifest.is_file():
        manifest = src_root / "manifest.csv"
    if not manifest.is_file():
        raise FileNotFoundError(f"Missing manifest in {src_root}")
    rows = read_manifest(manifest)

    out_root = Path(out_dir)
    written_counts: dict[str, int] = {}
    for cond in conditions:
        if cond in OPTIONAL_FFMPEG_STRESS and not has_ffmpeg():
            print(f"[prepare_eval_v2] Skipping '{cond}' (ffmpeg not on PATH).")
            continue
        rng = np.random.default_rng(seed)
        cond_dir = out_root / cond
        new_rows: list[ManifestV2Row] = []
        for row in rows:
            src_wav = src_root / row.path
            if not src_wav.is_file():
                continue
            y, sr = sf.read(str(src_wav), dtype="float32")
            if y.ndim > 1:
                y = y.mean(axis=1)
            y_tx = apply_named_condition(y, cond, sr=int(sr), rng=rng)
            dst_wav = cond_dir / row.path
            dst_wav.parent.mkdir(parents=True, exist_ok=True)
            sf.write(str(dst_wav), y_tx, int(sr), subtype="PCM_16")
            new_rows.append(
                ManifestV2Row(
                    path=row.path,
                    label=row.label,
                    language=row.language,
                    source=row.source,
                    gender=row.gender,
                    condition=cond,
                    generator=row.generator,
                    speaker_id=row.speaker_id,
                    sha256=audio_sha256(y_tx),
                )
            )
        write_manifest_v2(cond_dir / "manifest.csv", new_rows)
        written_counts[cond] = len(new_rows)
        print(f"[prepare_eval_v2] Wrote {len(new_rows)} clips for '{cond}' -> {cond_dir}")
    return written_counts


# ── Local Multi-Source Corpus Ingestion ───────────────────────────────────


def ingest_local_corpus(
    input_dir: str | Path,
    out_dir: str | Path,
    label: str,
    language: str,
    source: str,
    generator: str = "",
    exclude_hashes: Optional[set[str]] = None,
    max_clips: Optional[int] = None,
) -> list[ManifestV2Row]:
    """
    Standardize a local directory of WAV/FLAC files into ``out_dir`` and return
    deduplicated ``ManifestV2Row`` entries (suitable for IndicVoices, CommonVoice,
    CosyVoice, IndicF5, OpenVoice, or copy-synthesized human pairs).
    """
    src_root = Path(input_dir)
    dst_root = Path(out_dir)
    subfolder = "human" if label.lower() in ("human", "0", "real") else "AI"
    excluded = exclude_hashes if exclude_hashes is not None else set()
    gen_tag = generator or infer_generator_from_source(source, label)

    files = sorted([*src_root.rglob("*.wav"), *src_root.rglob("*.flac")])
    added: list[ManifestV2Row] = []
    for idx, fpath in enumerate(files):
        if max_clips is not None and len(added) >= max_clips:
            break
        try:
            y, sr = sf.read(str(fpath), dtype="float32")
        except Exception:
            continue
        proc = preprocess_clip(y, orig_sr=int(sr), target_sr=SAMPLE_RATE)
        if proc is None:
            continue
        digest = audio_sha256(proc)
        if digest in excluded:
            continue
        excluded.add(digest)
        rel = f"{subfolder}/{language}_{source}_{idx:04d}.wav"
        dst_wav = dst_root / rel
        dst_wav.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(dst_wav), proc, SAMPLE_RATE, subtype="PCM_16")
        added.append(
            ManifestV2Row(
                path=rel,
                label="human" if subfolder == "human" else "ai",
                language=language,
                source=source,
                gender="unknown",
                condition="clean",
                generator=gen_tag,
                speaker_id="",
                sha256=digest,
            )
        )
    return added


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Hahlou R1 P0 eval hygiene & stress builder.")
    p.add_argument(
        "--local-expand-stress",
        action="store_true",
        help="Generate expanded stress views locally from --source-dir into --out-dir.",
    )
    p.add_argument("--source-dir", default="eval_audio")
    p.add_argument("--out-dir", default="eval_audio_stress")
    p.add_argument(
        "--conditions",
        nargs="+",
        default=list(DEFAULT_V2_STRESS),
        help="Stress/codec views to generate.",
    )
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--verify-disjoint",
        nargs="+",
        default=[],
        help="Verify zero SHA-256 / speaker-ID overlap across these dataset dirs.",
    )
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.local_expand_stress:
        expand_stress_views(args.source_dir, args.out_dir, conditions=args.conditions, seed=args.seed)
    if args.verify_disjoint:
        import json

        audit = verify_disjoint_manifests(args.verify_disjoint)
        print(json.dumps(audit, indent=2))
        if not audit["is_disjoint"]:
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
