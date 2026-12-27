"""
src/prepare_eval.py — Automated Step 2 + Step 3 pipeline for Hahlou audio benchmarking.

Automates:
  1. Stratified, leakage-free sampling of REAL human speech from
     ``google/fleurs`` (``test`` split, balanced across Hindi/Tamil/Telugu and gender)
     by streaming ``audio/test.tar.gz`` directly without dumping huge archives to disk.
  2. Stratified sampling of AI-generated speech from ``vdivyasharma/IndicSynth``
     via batched Hugging Face Datasets Server calls spread across generator offsets
     (so both ``freevc24`` and ``xtts_v2`` and both genders are balanced — never slicing
     the first 30 rows!).
  3. Identical preprocessing for both classes (mono, 16 kHz, 16-bit PCM WAV,
     silence-trimmed, >= 3.0 s, RMS-normalized) to eliminate trivial channel shortcuts.
  4. Automatic generation of critical real-world stress-test sets on the SAME clips:
       - ``noise_15db``   (additive white noise at 15 dB SNR on both human & AI)
       - ``telephony_8k`` (8 kHz narrowband phone-call simulation on both human & AI)
       - ``delayed_3s``   (3.5 s ambient lead-in on both classes to test batch cropping)
  5. Optional automatic execution of ``src.benchmark`` across clean, codec
     (MP3, OGG-Opus, OGG-Vorbis), and stress sets, producing a consolidated
     ``eval_results/summary.md`` and per-suite JSON reports.

Usage
-----
    # Build 48 human + 48 AI (16/lang: hi, ta, te) + stress sets + run full benchmark
    python -m src.prepare_eval --per-lang 16 --run-benchmark

    # Larger resume-grade run (32/lang = 96 human + 96 AI = 192 clips)
    python -m src.prepare_eval --per-lang 32 --run-benchmark
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import librosa
import numpy as np
import soundfile as sf

from src.config import MODEL_PATH, SAMPLE_RATE

# (short_code, fleurs_config, indicsynth_config)
LANGUAGES: tuple[tuple[str, str, str], ...] = (
    ("hi", "hi_in", "Hindi"),
    ("ta", "ta_in", "Tamil"),
    ("te", "te_in", "Telugu"),
)

HF_ROWS_URL = "https://datasets-server.huggingface.co/rows"
HF_SIZE_URL = "https://datasets-server.huggingface.co/size"
FLEURS_BASE_URL = "https://huggingface.co/datasets/google/fleurs/resolve/main"

# Offsets discovered on IndicSynth (rows 0-50% are freevc24, ~55-100% are xtts_v2).
DEFAULT_INDICSYNTH_FRACS: tuple[float, ...] = (0.04, 0.22, 0.40, 0.58, 0.76, 0.92)


@dataclass(frozen=True)
class ManifestRow:
    """Single row written to ``manifest.csv``."""

    path: str
    label: str
    language: str
    source: str
    gender: str
    condition: str


# ── HTTP helpers with retry/backoff ───────────────────────────────────────


def _http_get_bytes(url: str, timeout: int = 30, retries: int = 5) -> bytes:
    """GET URL bytes with exponential backoff on rate-limit / transient errors."""
    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": "HahlouEval/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (429, 500, 502, 503, 504):
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait_s = float(retry_after) if retry_after else min(2.0 ** (attempt + 1), 30.0)
                print(f"    HTTP {exc.code} — backing off {wait_s:.1f}s (attempt {attempt + 1}/{retries})")
                time.sleep(wait_s)
                continue
            raise
        except Exception as exc:
            last_exc = exc
            wait_s = min(1.5 ** (attempt + 1), 15.0)
            time.sleep(wait_s)
    raise RuntimeError(f"Failed GET after {retries} attempts: {url} ({last_exc})")


def _http_get_json(url: str, timeout: int = 30) -> dict[str, Any]:
    return json.loads(_http_get_bytes(url, timeout=timeout).decode("utf-8"))


# ── Preprocessing & stress transforms ─────────────────────────────────────


def preprocess_clip(
    y: np.ndarray,
    orig_sr: int,
    target_sr: int = SAMPLE_RATE,
    min_duration_s: float = 3.0,
    max_duration_s: float = 10.0,
    target_rms: float = 0.1,
    trim_top_db: float = 30.0,
) -> Optional[np.ndarray]:
    """
    Standardize human and AI audio identically to eliminate trivial shortcuts.

    Steps: mono -> resample 16 kHz -> trim silence -> duration filter
    (>= min_duration_s, capped to max_duration_s) -> RMS loudness match.
    """
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return None
    if orig_sr != target_sr:
        arr = librosa.resample(arr, orig_sr=orig_sr, target_sr=target_sr)

    trimmed, _ = librosa.effects.trim(arr, top_db=trim_top_db)
    if len(trimmed) < int(target_sr * min_duration_s):
        return None

    max_len = int(target_sr * max_duration_s)
    if len(trimmed) > max_len:
        trimmed = trimmed[:max_len]

    rms = float(np.sqrt(np.mean(np.square(trimmed, dtype=np.float64))))
    if rms < 1e-4:
        return None

    normed = np.clip(trimmed * (target_rms / rms), -1.0, 1.0)
    return np.asarray(normed, dtype=np.float32)


def add_white_noise_snr(
    y: np.ndarray,
    snr_db: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """Mix additive white Gaussian noise at ``snr_db`` relative to signal power."""
    sig_power = float(np.mean(np.square(y, dtype=np.float64)))
    if sig_power <= 0.0:
        return np.asarray(y, dtype=np.float32)
    noise_power = sig_power / (10.0 ** (snr_db / 10.0))
    noise = rng.normal(0.0, np.sqrt(noise_power), size=len(y)).astype(np.float32)
    return np.clip(y + noise, -1.0, 1.0).astype(np.float32)


def simulate_telephony_8k(y: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Simulate narrowband phone audio (downsample to 8 kHz and back to ``sr``)."""
    y8 = librosa.resample(y, orig_sr=sr, target_sr=8_000)
    y_back = librosa.resample(y8, orig_sr=8_000, target_sr=sr)
    return np.clip(y_back, -1.0, 1.0).astype(np.float32)


def prepend_lead_in(
    y: np.ndarray,
    lead_s: float,
    sr: int = SAMPLE_RATE,
    rng: Optional[np.random.Generator] = None,
    ambient_rms: float = 0.002,
) -> np.ndarray:
    """Prepend quiet ambient room tone so speech begins after batch 3 s crop."""
    n_lead = int(sr * lead_s)
    gen = rng if rng is not None else np.random.default_rng(0)
    lead = gen.normal(0.0, ambient_rms, size=n_lead).astype(np.float32)
    return np.concatenate([lead, np.asarray(y, dtype=np.float32)]).clip(-1.0, 1.0)


# ── Balanced selection helpers ────────────────────────────────────────────


def select_stratified_candidates(
    candidates: list[dict[str, Any]],
    target_count: int,
    key_fn: Any,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """
    Shuffle inside each stratum and pick round-robin up to ``target_count``.

    Ensures no single gender, speaker, or TTS generator dominates the slice.
    """
    rng = random.Random(seed)
    buckets: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for item in candidates:
        buckets[key_fn(item)].append(item)
    for vals in buckets.values():
        rng.shuffle(vals)

    keys = sorted(buckets.keys(), key=str)
    chosen: list[dict[str, Any]] = []
    idx = 0
    while len(chosen) < target_count and any(buckets[k] for k in keys):
        k = keys[idx % len(keys)]
        idx += 1
        if buckets[k]:
            chosen.append(buckets[k].pop())
    return chosen


# ── Step 2A: google/fleurs human clips ────────────────────────────────────


def fetch_fleurs_human(
    lang_code: str,
    fleurs_cfg: str,
    out_dir: Path,
    per_lang: int,
    min_duration_s: float,
    max_duration_s: float,
    seed: int,
) -> list[tuple[ManifestRow, np.ndarray]]:
    """Stream ``google/fleurs`` test split and extract gender-balanced human clips."""
    from huggingface_hub import hf_hub_download

    print(f"[{lang_code}] Fetching FLEURS test.tsv ({fleurs_cfg})...")
    tsv_path = hf_hub_download("google/fleurs", f"data/{fleurs_cfg}/test.tsv", repo_type="dataset")
    with open(tsv_path, encoding="utf-8") as fh:
        rows = [line.strip().split("\t") for line in fh if line.strip()]

    # Filter entries long enough even before silence trimming (~3.5s at 16 kHz = 56,000 samples).
    meta_by_name: dict[str, str] = {}
    pool: list[dict[str, Any]] = []
    for r in rows:
        if len(r) < 7:
            continue
        fname = r[1].strip()
        try:
            n_samp = int(r[5])
        except ValueError:
            n_samp = 0
        if n_samp < int(SAMPLE_RATE * (min_duration_s + 0.5)):
            continue
        gender = r[6].strip().lower()
        meta_by_name[fname] = gender
        pool.append({"filename": fname, "gender": gender})

    # Oversample targets so any clip failing post-trim duration still leaves >= per_lang.
    oversample = min(len(pool), int(per_lang * 2.2) + 8)
    targets_list = select_stratified_candidates(
        pool, oversample, key_fn=lambda x: x["gender"], seed=seed
    )
    target_set = {x["filename"] for x in targets_list}

    tar_url = f"{FLEURS_BASE_URL}/data/{fleurs_cfg}/audio/test.tar.gz"
    print(
        f"[{lang_code}] Streaming FLEURS test.tar.gz for {per_lang} gender-balanced clips "
        f"(watching {len(target_set)} candidate names)..."
    )

    picked: list[tuple[ManifestRow, np.ndarray]] = []
    gender_counts: dict[str, int] = defaultdict(int)
    per_gender_cap = (per_lang + 1) // 2

    req = urllib.request.Request(tar_url, headers={"User-Agent": "HahlouEval/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        with tarfile.open(fileobj=resp, mode="r|gz") as tf:
            seen_targets = 0
            for member in tf:
                if not member.isfile():
                    continue
                base_name = Path(member.name).name
                if base_name not in target_set:
                    continue
                seen_targets += 1
                gender = meta_by_name.get(base_name, "unknown")
                if gender_counts[gender] >= per_gender_cap and len(picked) < per_lang:
                    # Only skip if we still have room for the opposite gender.
                    if seen_targets < len(target_set) - 2:
                        continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                raw_bytes = extracted.read()
                try:
                    raw_y, raw_sr = sf.read(io.BytesIO(raw_bytes), dtype="float32")
                except Exception:
                    continue
                proc = preprocess_clip(
                    raw_y,
                    raw_sr,
                    min_duration_s=min_duration_s,
                    max_duration_s=max_duration_s,
                )
                if proc is None:
                    continue
                idx = len(picked)
                out_name = f"{lang_code}_fleurs_{idx:03d}.wav"
                sf.write(out_dir / out_name, proc, SAMPLE_RATE, subtype="PCM_16")
                picked.append(
                    (
                        ManifestRow(
                            path=f"human/{out_name}",
                            label="human",
                            language=lang_code,
                            source="fleurs_test",
                            gender=gender,
                            condition="clean",
                        ),
                        proc,
                    )
                )
                gender_counts[gender] += 1
                if len(picked) >= per_lang:
                    break

    print(
        f"[{lang_code}] Saved {len(picked)} human clips "
        f"(gender balance: {dict(gender_counts)})"
    )
    return picked


# ── Step 2B: vdivyasharma/IndicSynth AI clips ─────────────────────────────


def fetch_indicsynth_ai(
    lang_code: str,
    synth_cfg: str,
    out_dir: Path,
    per_lang: int,
    min_duration_s: float,
    max_duration_s: float,
    seed: int,
    batch_length: int = 16,
    pace_s: float = 0.6,
) -> list[tuple[ManifestRow, np.ndarray]]:
    """
    Sample balanced ``(Generative Model, Gender)`` AI clips from IndicSynth.

    Uses batched HF Datasets Server ``/rows`` calls spread across the dataset
    to avoid downloading 400+ GB of parquet shards while preventing ordered-slice bias.
    """
    size_url = (
        f"{HF_SIZE_URL}?dataset={urllib.parse.quote('vdivyasharma/IndicSynth')}"
        f"&config={urllib.parse.quote(synth_cfg)}"
    )
    size_data = _http_get_json(size_url)
    num_rows = next(
        s["num_rows"] for s in size_data["size"]["splits"] if s["split"] == "train"
    )
    print(f"[{lang_code}] IndicSynth/{synth_cfg} has {num_rows:,} rows; sampling spread offsets...")

    rng = random.Random(seed)
    candidates: list[dict[str, Any]] = []
    # Scale batch size slightly when per_lang is larger.
    eff_len = max(batch_length, (per_lang // 2) + 8)
    for frac in DEFAULT_INDICSYNTH_FRACS:
        # Small deterministic jitter around each offset anchor for reproducibility.
        jitter = rng.uniform(-0.015, 0.015)
        offset = int(max(0.0, min(0.98, frac + jitter)) * max(num_rows - eff_len, 0))
        url = (
            f"{HF_ROWS_URL}?dataset={urllib.parse.quote('vdivyasharma/IndicSynth')}"
            f"&config={urllib.parse.quote(synth_cfg)}"
            f"&split=train&offset={offset}&length={eff_len}"
        )
        time.sleep(pace_s)
        data = _http_get_json(url)
        for item in data.get("rows", []):
            row = item.get("row", {})
            audio_list = row.get("audio") or []
            if not audio_list or not audio_list[0].get("src"):
                continue
            model = str(row.get("Generative Model") or "unknown").strip().lower()
            gender = str(row.get("Gender") or "unknown").strip().lower()
            spk = str(row.get("Target Speaker ID") or row.get("Source Speaker_ID") or "")
            candidates.append(
                {
                    "src": audio_list[0]["src"],
                    "model": model,
                    "gender": gender,
                    "speaker": spk,
                }
            )

    # Deduplicate by audio URL and pick round-robin over (model, gender).
    seen_urls: set[str] = set()
    uniq_candidates: list[dict[str, Any]] = []
    for c in candidates:
        if c["src"] not in seen_urls:
            seen_urls.add(c["src"])
            uniq_candidates.append(c)

    # Shuffle inside each (model, gender) bucket, preferring distinct speakers.
    ordered = select_stratified_candidates(
        uniq_candidates,
        target_count=len(uniq_candidates),
        key_fn=lambda x: (x["model"], x["gender"]),
        seed=seed,
    )

    picked: list[tuple[ManifestRow, np.ndarray]] = []
    stratum_counts: dict[tuple[str, str], int] = defaultdict(int)
    n_strata = max(len({(c["model"], c["gender"]) for c in ordered}), 1)
    cap_per_stratum = (per_lang + n_strata - 1) // n_strata

    # Pass 1 respects stratum cap; Pass 2 fills any shortfall from trimmed-short clips.
    for enforce_cap in (True, False):
        if len(picked) >= per_lang:
            break
        for c in ordered:
            if len(picked) >= per_lang:
                break
            if c.get("_used"):
                continue
            key = (c["model"], c["gender"])
            if enforce_cap and stratum_counts[key] >= cap_per_stratum:
                continue
            c["_used"] = True
            try:
                wav_bytes = _http_get_bytes(c["src"], timeout=30)
                raw_y, raw_sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
            except Exception as exc:
                print(f"    WARN skip AI clip ({key}): {exc}")
                continue
            proc = preprocess_clip(
                raw_y,
                raw_sr,
                min_duration_s=min_duration_s,
                max_duration_s=max_duration_s,
            )
            if proc is None:
                continue
            idx = len(picked)
            out_name = f"{lang_code}_{c['model']}_{idx:03d}.wav"
            sf.write(out_dir / out_name, proc, SAMPLE_RATE, subtype="PCM_16")
            picked.append(
                (
                    ManifestRow(
                        path=f"AI/{out_name}",
                        label="ai",
                        language=lang_code,
                        source=f"indicsynth_{c['model']}",
                        gender=c["gender"],
                        condition="clean",
                    ),
                    proc,
                )
            )
            stratum_counts[key] += 1

    print(
        f"[{lang_code}] Saved {len(picked)} AI clips "
        f"(model/gender balance: {dict(sorted((f'{m}_{g}', n) for (m, g), n in stratum_counts.items()))})"
    )
    return picked


# ── Manifest & stress-set builders ────────────────────────────────────────


def _write_manifest(path: Path, rows: list[ManifestRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["path", "label", "language", "source", "gender", "condition"])
        for r in rows:
            w.writerow([r.path, r.label, r.language, r.source, r.gender, r.condition])


def build_stress_sets(
    items: list[tuple[ManifestRow, np.ndarray]],
    stress_root: Path,
    seed: int = 42,
) -> dict[str, Path]:
    """Generate matched noisy, 8 kHz telephony, and delayed-lead-in eval suites."""
    rng = np.random.default_rng(seed)
    manifests: dict[str, Path] = {}

    for cond in ("noise_15db", "telephony_8k", "delayed_3s"):
        cond_dir = stress_root / cond
        (cond_dir / "human").mkdir(parents=True, exist_ok=True)
        (cond_dir / "AI").mkdir(parents=True, exist_ok=True)
        rows: list[ManifestRow] = []
        for meta, y in items:
            if cond == "noise_15db":
                y_mod = add_white_noise_snr(y, snr_db=15.0, rng=rng)
            elif cond == "telephony_8k":
                y_mod = simulate_telephony_8k(y, sr=SAMPLE_RATE)
            else:
                y_mod = prepend_lead_in(y, lead_s=3.5, sr=SAMPLE_RATE, rng=rng)
            out_path = cond_dir / meta.path
            sf.write(out_path, y_mod, SAMPLE_RATE, subtype="PCM_16")
            rows.append(
                ManifestRow(
                    path=meta.path,
                    label=meta.label,
                    language=meta.language,
                    source=meta.source,
                    gender=meta.gender,
                    condition=cond,
                )
            )
        m_path = cond_dir / "manifest.csv"
        _write_manifest(m_path, rows)
        manifests[cond] = m_path
        print(f"[stress:{cond}] Wrote {len(rows)} clips -> {m_path}")

    return manifests


# ── Step 3: automated benchmark execution ─────────────────────────────────


def _run_benchmark_cli(
    manifest_path: Path,
    output_json: Path,
    codecs: str,
    compare_modes: bool,
    model_path: str,
    output_md: Optional[Path] = None,
) -> dict[str, Any]:
    cmd = [
        sys.executable,
        "-m",
        "src.benchmark",
        "--manifest",
        str(manifest_path),
        "--codecs",
        codecs,
        "--model",
        model_path,
        "--output-json",
        str(output_json),
    ]
    if compare_modes:
        cmd.append("--compare-modes")
    if output_md is not None:
        cmd.extend(["--output-md", str(output_md)])
    print(f"\n>>> Running: {' '.join(cmd)}")
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Benchmark failed ({proc.returncode}) for {manifest_path}")
    return json.loads(output_json.read_text(encoding="utf-8"))


def _format_group_breakdown(title: str, group_dict: dict[str, Any]) -> list[str]:
    if not group_dict:
        return []
    lines = [
        f"\n### {title}",
        "",
        "| Group | N (Human / AI) | EER | ROC-AUC | PR-AUC | F1 @0.60 | FAR / FRR @0.60 |",
        "|-------|----------------|-----|---------|--------|----------|-----------------|",
    ]
    for name, g in group_dict.items():
        if "eer_exact" not in g:
            lines.append(
                f"| `{name}` | {g['n_total']} ({g['n_negative']} / {g['n_positive']}) "
                f"| n/a | n/a | n/a | n/a | mean prob={g['mean_prob_ai']} |"
            )
            continue
        op = g["at_thresh_sus"]
        lines.append(
            f"| `{name}` | {g['n_total']} ({g['n_negative']} / {g['n_positive']}) "
            f"| {g['eer_exact'] * 100:.2f}% | {g['roc_auc']:.4f} | {g['pr_auc']:.4f} "
            f"| {op['f1']:.4f} | {op['far'] * 100:.1f}% / {op['frr'] * 100:.1f}% |"
        )
    return lines


def write_consolidated_summary(
    results_dir: Path,
    clean_codec_report: dict[str, Any],
    stress_reports: dict[str, dict[str, Any]],
) -> Path:
    """Write a single consolidated Markdown benchmark report."""
    lines = [
        "# Hahlou Benchmark Summary (Real Held-Out Audio)",
        "",
        "- **Human source:** `google/fleurs` (`test` split — `hi_in`, `ta_in`, `te_in`, gender-balanced)",
        "- **AI source:** `vdivyasharma/IndicSynth` (`Hindi`, `Tamil`, `Telugu`, stratified across generator & gender)",
        "- **Preprocessing (identical for both classes):** mono, 16 kHz, 16-bit PCM WAV, silence-trimmed (`top_db=30`), ≥ 3.0 s, RMS normalized to `0.1`",
        "",
        "## 1. Clean & Codec Robustness",
        "",
        "| Slice | N (Human / AI) | EER (95% CI) | ROC-AUC | PR-AUC | F1 @0.60 | FAR / FRR @0.60 | Brier | p95 ms | RTF |",
        "|-------|----------------|--------------|---------|--------|----------|-----------------|-------|--------|-----|",
    ]

    def _row_line(label: str, r: dict[str, Any]) -> str:
        ci = r.get("eer_exact_ci95")
        eer_str = (
            f"{r['eer_exact'] * 100:.2f}% ({ci[0] * 100:.2f}–{ci[1] * 100:.2f}%)"
            if ci
            else f"{r['eer_exact'] * 100:.2f}%"
        )
        op = r["operating_points"]["suspicious_0.60"]
        lat = r["latency"]
        return (
            f"| `{label}` | {r['n_total']} ({r['n_negative']} / {r['n_positive']}) "
            f"| {eer_str} | {r['roc_auc']:.4f} | {r['pr_auc']:.4f} "
            f"| {op['f1']:.4f} | {op['far'] * 100:.1f}% / {op['frr'] * 100:.1f}% "
            f"| {r['brier_score']:.4f} | {lat['total_p95_ms']:.2f} | {lat['mean_rtf']:.4f} |"
        )

    for key, r in clean_codec_report["summary"].items():
        lines.append(_row_line(key, r))

    clean_first = clean_codec_report["summary"].get("clean:first_3s")
    if clean_first:
        lines.extend(_format_group_breakdown("Clean First-3s — By Language", clean_first.get("by_language", {})))
        lines.extend(_format_group_breakdown("Clean First-3s — By Source / Generator", clean_first.get("by_source", {})))

    if stress_reports:
        lines.extend(
            [
                "",
                "## 2. Real-World Stress Tests",
                "",
                "| Condition / Mode | N (Human / AI) | EER (95% CI) | ROC-AUC | PR-AUC | F1 @0.60 | FAR / FRR @0.60 | Brier | p95 ms | RTF |",
                "|------------------|----------------|--------------|---------|--------|----------|-----------------|-------|--------|-----|",
            ]
        )
        for cond_name, rep in stress_reports.items():
            for slice_key, r in rep["summary"].items():
                lines.append(_row_line(f"{cond_name}:{slice_key}", r))

    summary_path = results_dir / "summary.md"
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary_path


# ── CLI ───────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automated Step 2 (dataset prep) + Step 3 (benchmark) runner for Hahlou."
    )
    parser.add_argument("--out-dir", default="eval_audio", help="Output dir for clean eval clips.")
    parser.add_argument(
        "--stress-dir", default="eval_audio_stress", help="Output dir for stress-test sets."
    )
    parser.add_argument(
        "--results-dir", default="eval_results", help="Output dir for JSON/Markdown reports."
    )
    parser.add_argument(
        "--per-lang",
        type=int,
        default=16,
        help="Clips per class per language (16 => 48 human + 48 AI across hi/ta/te).",
    )
    parser.add_argument("--min-duration", type=float, default=3.0, help="Min trimmed duration (s).")
    parser.add_argument("--max-duration", type=float, default=10.0, help="Max clip duration (s).")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible sampling.")
    parser.add_argument("--model", default=MODEL_PATH, help="ONNX model path.")
    parser.add_argument("--skip-stress", action="store_true", help="Skip noise/8k/delayed stress sets.")
    parser.add_argument("--run-benchmark", action="store_true", help="Run Step 3 benchmark immediately.")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    out_dir = Path(args.out_dir)
    human_dir = out_dir / "human"
    ai_dir = out_dir / "AI"
    human_dir.mkdir(parents=True, exist_ok=True)
    ai_dir.mkdir(parents=True, exist_ok=True)

    all_items: list[tuple[ManifestRow, np.ndarray]] = []
    for idx, (lang_code, fleurs_cfg, synth_cfg) in enumerate(LANGUAGES):
        lang_seed = args.seed + idx * 100
        h_items = fetch_fleurs_human(
            lang_code=lang_code,
            fleurs_cfg=fleurs_cfg,
            out_dir=human_dir,
            per_lang=args.per_lang,
            min_duration_s=args.min_duration,
            max_duration_s=args.max_duration,
            seed=lang_seed,
        )
        a_items = fetch_indicsynth_ai(
            lang_code=lang_code,
            synth_cfg=synth_cfg,
            out_dir=ai_dir,
            per_lang=args.per_lang,
            min_duration_s=args.min_duration,
            max_duration_s=args.max_duration,
            seed=lang_seed,
        )
        all_items.extend(h_items)
        all_items.extend(a_items)

    clean_manifest = out_dir / "manifest.csv"
    _write_manifest(clean_manifest, [m for m, _ in all_items])
    n_h = sum(1 for m, _ in all_items if m.label == "human")
    n_a = sum(1 for m, _ in all_items if m.label == "ai")
    print(f"\nClean eval set ready: {n_h} human + {n_a} AI -> {clean_manifest}")

    stress_manifests: dict[str, Path] = {}
    if not args.skip_stress:
        stress_manifests = build_stress_sets(all_items, Path(args.stress_dir), seed=args.seed)

    if args.run_benchmark:
        results_dir = Path(args.results_dir)
        results_dir.mkdir(parents=True, exist_ok=True)
        clean_codec_report = _run_benchmark_cli(
            manifest_path=clean_manifest,
            output_json=results_dir / "clean_codec.json",
            output_md=results_dir / "clean_codec.md",
            codecs="clean,mp3,ogg_opus,ogg_vorbis",
            compare_modes=True,
            model_path=args.model,
        )
        stress_reports: dict[str, dict[str, Any]] = {}
        for cond, m_path in stress_manifests.items():
            stress_reports[cond] = _run_benchmark_cli(
                manifest_path=m_path,
                output_json=results_dir / f"{cond}.json",
                codecs="clean",
                compare_modes=(cond == "delayed_3s"),
                model_path=args.model,
            )
        summary_path = write_consolidated_summary(results_dir, clean_codec_report, stress_reports)
        print(f"\nWrote consolidated summary -> {summary_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
