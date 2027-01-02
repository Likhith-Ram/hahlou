"""Unit tests for src/prepare_eval_v2.py."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf

from src.config import SAMPLE_RATE
from src.prepare_eval_v2 import (
    ManifestV2Row,
    audio_sha256,
    expand_stress_views,
    ingest_local_corpus,
    read_manifest,
    verify_disjoint_manifests,
    write_manifest_v2,
)


def _write_tone(path: Path, freq: float, duration_s: float = 3.2) -> np.ndarray:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(SAMPLE_RATE * duration_s), dtype=np.float32) / SAMPLE_RATE
    y = (0.2 * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), y, SAMPLE_RATE, subtype="PCM_16")
    return y


def test_expand_stress_views_and_disjoint_audit(tmp_path: Path) -> None:
    src = tmp_path / "clean"
    h = _write_tone(src / "human" / "hi_000.wav", 240.0)
    a = _write_tone(src / "AI" / "hi_000.wav", 480.0)
    write_manifest_v2(
        src / "manifest_v2.csv",
        [
            ManifestV2Row("human/hi_000.wav", "human", "hi", "fleurs_test", "male", "clean", "human", "spk1", audio_sha256(h)),
            ManifestV2Row("AI/hi_000.wav", "ai", "hi", "indicsynth_xtts_v2", "female", "clean", "xtts_v2", "spk2", audio_sha256(a)),
        ],
    )

    counts = expand_stress_views(src, tmp_path / "stress", conditions=("g711_mulaw_8k", "plc_burst", "reverb"))
    assert counts == {"g711_mulaw_8k": 2, "plc_burst": 2, "reverb": 2}
    rows = read_manifest(tmp_path / "stress" / "g711_mulaw_8k" / "manifest.csv")
    assert len(rows) == 2 and rows[1].generator == "xtts_v2"

    # Disjoint val dir passes; duplicate speaker or hash fails.
    val_ok = tmp_path / "val_ok"
    v = _write_tone(val_ok / "human" / "hi_val.wav", 330.0)
    write_manifest_v2(
        val_ok / "manifest_v2.csv",
        [ManifestV2Row("human/hi_val.wav", "human", "hi", "fleurs_val", "female", "clean", "human", "spk9", audio_sha256(v))],
    )
    audit_ok = verify_disjoint_manifests([src, val_ok])
    assert audit_ok["is_disjoint"] is True

    val_leak = tmp_path / "val_leak"
    _write_tone(val_leak / "human" / "hi_dup.wav", 240.0)
    write_manifest_v2(
        val_leak / "manifest_v2.csv",
        [ManifestV2Row("human/hi_dup.wav", "human", "hi", "fleurs_val", "male", "clean", "human", "spk1", audio_sha256(h))],
    )
    audit_bad = verify_disjoint_manifests([src, val_leak])
    assert audit_bad["is_disjoint"] is False
    assert audit_bad["hash_overlap_count"] == 1
    assert audit_bad["speaker_overlap_count"] == 1


def test_ingest_local_corpus_deduplicates(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_tone(raw / "one.wav", 300.0)
    _write_tone(raw / "dup.wav", 300.0)
    _write_tone(raw / "two.wav", 520.0)
    added = ingest_local_corpus(raw, tmp_path / "out", label="ai", language="ta", source="copy_synth_vocos")
    assert len(added) == 2
    assert all(r.generator == "copy_synth" for r in added)
