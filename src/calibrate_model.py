"""
src/calibrate_model.py — Disjoint validation-split Platt calibrator for Hahlou.

Fetches a strictly disjoint validation set into ``eval_audio_val/``:
  - Human (0): ``google/fleurs`` **validation** split (``hi_in``, ``ta_in``, ``te_in``)
  - AI (1):    ``vdivyasharma/IndicSynth`` offsets shifted away from the test offsets
               used by ``src/prepare_eval.py``, plus SHA-256 content deduplication
               against ``eval_audio/`` to guarantee zero overlap/leakage.

Fits a 2-parameter logistic (Platt) calibrator ``sigma(a * logit(p) + b)`` on
the validation logits only, verifies validation metrics, and saves the artifact
to ``models/calibration.json``.

Usage
-----
    python -m src.calibrate_model --per-lang 16 --out eval_audio_val --save models/calibration.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import tarfile
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np
import soundfile as sf

from src.benchmark import (
    compute_brier_score,
    compute_confusion,
    compute_exact_eer,
    compute_roc_auc,
)
from src.config import CALIBRATION_PATH, MODEL_PATH, SAMPLE_RATE, THRESH_SUS
from src.model import load_model
from src.prepare_eval import (
    FLEURS_BASE_URL,
    HF_ROWS_URL,
    HF_SIZE_URL,
    LANGUAGES,
    ManifestRow,
    _http_get_bytes,
    _http_get_json,
    _write_manifest,
    add_white_noise_snr,
    preprocess_clip,
    select_stratified_candidates,
    simulate_telephony_8k,
)
from src.scoring import PlattCalibrator, logit, score_audio_robust

# Disjoint from prepare_eval.DEFAULT_INDICSYNTH_FRACS = (0.04, 0.22, 0.40, 0.58, 0.76, 0.92)
VAL_INDICSYNTH_FRACS: tuple[float, ...] = (0.12, 0.30, 0.47, 0.65, 0.83, 0.97)


def _audio_sha256(y: np.ndarray) -> str:
    arr = np.asarray(y, dtype=np.float32)
    return hashlib.sha256(arr.tobytes()).hexdigest()


def _load_existing_hashes(test_dir: Path) -> set[str]:
    hashes: set[str] = set()
    if not test_dir.is_dir():
        return hashes
    for p in test_dir.rglob("*.wav"):
        try:
            y, _ = sf.read(p, dtype="float32")
            hashes.add(_audio_sha256(y))
        except Exception:
            continue
    return hashes


def _fetch_fleurs_val_human(
    lang_code: str,
    fleurs_cfg: str,
    out_dir: Path,
    per_lang: int,
    exclude_hashes: set[str],
    seed: int,
) -> list[tuple[ManifestRow, np.ndarray]]:
    print(f"[val:{lang_code}] Fetching FLEURS dev.tsv ({fleurs_cfg})...")
    from huggingface_hub import hf_hub_download

    tsv_path = hf_hub_download("google/fleurs", f"data/{fleurs_cfg}/dev.tsv", repo_type="dataset")
    with open(tsv_path, encoding="utf-8") as fh:
        rows = [line.strip().split("\t") for line in fh if line.strip()]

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
        if n_samp < int(SAMPLE_RATE * 3.5):
            continue
        gender = r[6].strip().lower()
        meta_by_name[fname] = gender
        pool.append({"filename": fname, "gender": gender})

    oversample = min(len(pool), int(per_lang * 2.5) + 10)
    targets = select_stratified_candidates(pool, oversample, key_fn=lambda x: x["gender"], seed=seed)
    target_set = {x["filename"] for x in targets}

    tar_url = f"{FLEURS_BASE_URL}/data/{fleurs_cfg}/audio/dev.tar.gz"
    picked: list[tuple[ManifestRow, np.ndarray]] = []
    gender_counts: dict[str, int] = defaultdict(int)
    per_gender_cap = (per_lang + 1) // 2

    req = urllib.request.Request(tar_url, headers={"User-Agent": "HahlouCalib/1.0"})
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
                    if seen_targets < len(target_set) - 2:
                        continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                try:
                    raw_y, raw_sr = sf.read(io.BytesIO(extracted.read()), dtype="float32")
                except Exception:
                    continue
                proc = preprocess_clip(raw_y, raw_sr)
                if proc is None or _audio_sha256(proc) in exclude_hashes:
                    continue
                idx = len(picked)
                out_name = f"{lang_code}_fleurs_val_{idx:03d}.wav"
                sf.write(out_dir / out_name, proc, SAMPLE_RATE, subtype="PCM_16")
                picked.append(
                    (
                        ManifestRow(
                            path=f"human/{out_name}",
                            label="human",
                            language=lang_code,
                            source="fleurs_val",
                            gender=gender,
                            condition="clean",
                        ),
                        proc,
                    )
                )
                gender_counts[gender] += 1
                if len(picked) >= per_lang:
                    break
    print(f"[val:{lang_code}] Saved {len(picked)} human clips {dict(gender_counts)}")
    return picked


def _fetch_indicsynth_val_ai(
    lang_code: str,
    synth_cfg: str,
    out_dir: Path,
    per_lang: int,
    exclude_hashes: set[str],
    seed: int,
    batch_length: int = 16,
    pace_s: float = 0.6,
) -> list[tuple[ManifestRow, np.ndarray]]:
    size_url = (
        f"{HF_SIZE_URL}?dataset={urllib.parse.quote('vdivyasharma/IndicSynth')}"
        f"&config={urllib.parse.quote(synth_cfg)}"
    )
    num_rows = next(
        s["num_rows"] for s in _http_get_json(size_url)["size"]["splits"] if s["split"] == "train"
    )
    rng = random.Random(seed)
    candidates: list[dict[str, Any]] = []
    eff_len = max(batch_length, (per_lang // 2) + 8)
    for frac in VAL_INDICSYNTH_FRACS:
        offset = int(max(0.0, min(0.98, frac + rng.uniform(-0.01, 0.01))) * max(num_rows - eff_len, 0))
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
            candidates.append(
                {
                    "src": audio_list[0]["src"],
                    "model": str(row.get("Generative Model") or "unknown").strip().lower(),
                    "gender": str(row.get("Gender") or "unknown").strip().lower(),
                }
            )

    seen_urls: set[str] = set()
    uniq: list[dict[str, Any]] = []
    for c in candidates:
        if c["src"] not in seen_urls:
            seen_urls.add(c["src"])
            uniq.append(c)
    ordered = select_stratified_candidates(
        uniq, len(uniq), key_fn=lambda x: (x["model"], x["gender"]), seed=seed
    )

    picked: list[tuple[ManifestRow, np.ndarray]] = []
    stratum_counts: dict[tuple[str, str], int] = defaultdict(int)
    n_strata = max(len({(c["model"], c["gender"]) for c in ordered}), 1)
    cap = (per_lang + n_strata - 1) // n_strata
    for enforce_cap in (True, False):
        if len(picked) >= per_lang:
            break
        for c in ordered:
            if len(picked) >= per_lang:
                break
            if c.get("_used"):
                continue
            key = (c["model"], c["gender"])
            if enforce_cap and stratum_counts[key] >= cap:
                continue
            c["_used"] = True
            try:
                raw_y, raw_sr = sf.read(io.BytesIO(_http_get_bytes(c["src"], timeout=30)), dtype="float32")
            except Exception:
                continue
            proc = preprocess_clip(raw_y, raw_sr)
            if proc is None or _audio_sha256(proc) in exclude_hashes:
                continue
            idx = len(picked)
            out_name = f"{lang_code}_{c['model']}_val_{idx:03d}.wav"
            sf.write(out_dir / out_name, proc, SAMPLE_RATE, subtype="PCM_16")
            picked.append(
                (
                    ManifestRow(
                        path=f"AI/{out_name}",
                        label="ai",
                        language=lang_code,
                        source=f"indicsynth_{c['model']}_val",
                        gender=c["gender"],
                        condition="clean",
                    ),
                    proc,
                )
            )
            stratum_counts[key] += 1
    print(f"[val:{lang_code}] Saved {len(picked)} AI clips {dict(stratum_counts)}")
    return picked


def _load_val_dir(val_dir: Path) -> list[tuple[ManifestRow, np.ndarray]]:
    manifest = val_dir / "manifest.csv"
    items: list[tuple[ManifestRow, np.ndarray]] = []
    with manifest.open("r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            y, _ = sf.read(val_dir / r["path"], dtype="float32")
            items.append(
                (
                    ManifestRow(
                        path=r["path"],
                        label=r["label"],
                        language=r["language"],
                        source=r["source"],
                        gender=r.get("gender", "unknown"),
                        condition=r.get("condition", "clean"),
                    ),
                    y,
                )
            )
    return items


def fit_platt_from_scores(
    y_true: np.ndarray,
    raw_probs: np.ndarray,
    scoring_mode: str,
    metadata: dict[str, Any],
) -> PlattCalibrator:
    """Fit 2-parameter Platt calibrator ``sigma(scale * logit(p) + bias)``."""
    from sklearn.linear_model import LogisticRegression

    z = np.array([[logit(float(p))] for p in raw_probs], dtype=np.float64)
    clf = LogisticRegression(C=1.0, solver="lbfgs")
    clf.fit(z, y_true)
    # Guard against degenerate negative slope on tiny/noisy validation sets.
    scale = max(float(clf.coef_[0][0]), 0.1)
    bias = float(clf.intercept_[0])
    return PlattCalibrator(scale=round(scale, 6), bias=round(bias, 6), scoring_mode=scoring_mode, metadata=metadata)


def _eval_summary(label: str, y_true: np.ndarray, scores: np.ndarray) -> dict[str, Any]:
    eer, thr = compute_exact_eer(y_true, scores)
    auc = compute_roc_auc(y_true, scores)
    brier = compute_brier_score(y_true, scores)
    op = compute_confusion(y_true, scores, THRESH_SUS)
    print(
        f"  {label:30s} | EER={eer * 100:5.2f}% (thr={thr:.5f}) | AUC={auc:.4f} "
        f"| Brier={brier:.4f} | F1@0.60={op['f1']:.4f} (FAR={op['far'] * 100:.1f}%, FRR={op['frr'] * 100:.1f}%)"
    )
    return {"eer": eer, "eer_threshold": thr, "roc_auc": auc, "brier": brier, "at_0.60": op}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fit disjoint Platt calibrator for Hahlou.")
    parser.add_argument("--out", default="eval_audio_val", help="Validation audio directory.")
    parser.add_argument("--test-dir", default="eval_audio", help="Held-out test directory for overlap check.")
    parser.add_argument("--save", default=CALIBRATION_PATH, help="Output JSON calibration path.")
    parser.add_argument("--model", default=MODEL_PATH, help="Path to ONNX model.")
    parser.add_argument("--per-lang", type=int, default=16, help="Val clips per class per language.")
    parser.add_argument("--seed", type=int, default=2026, help="Validation sampling seed.")
    parser.add_argument("--reuse-existing", action="store_true", help="Reuse existing eval_audio_val/manifest.csv.")
    parser.add_argument(
        "--include-stress",
        action="store_true",
        default=True,
        help="Include clean + 15dB noise + 8k telephony validation views when fitting calibrator.",
    )
    args = parser.parse_args(argv)

    session, err = load_model(args.model)
    if session is None:
        raise SystemExit(f"ERROR: Could not load model ({args.model}): {err}")

    val_dir = Path(args.out)
    test_hashes = _load_existing_hashes(Path(args.test_dir))
    print(f"Loaded {len(test_hashes)} held-out test hashes for strict disjointness check.")

    if args.reuse_existing and (val_dir / "manifest.csv").is_file():
        items = _load_val_dir(val_dir)
    else:
        (val_dir / "human").mkdir(parents=True, exist_ok=True)
        (val_dir / "AI").mkdir(parents=True, exist_ok=True)
        items = []
        for idx, (lang_code, fleurs_cfg, synth_cfg) in enumerate(LANGUAGES):
            l_seed = args.seed + idx * 100
            items.extend(_fetch_fleurs_val_human(lang_code, fleurs_cfg, val_dir / "human", args.per_lang, test_hashes, l_seed))
            items.extend(_fetch_indicsynth_val_ai(lang_code, synth_cfg, val_dir / "AI", args.per_lang, test_hashes, l_seed))
        _write_manifest(val_dir / "manifest.csv", [m for m, _ in items])

    # Explicit disjointness assertion
    overlap = sum(1 for _, y in items if _audio_sha256(y) in test_hashes)
    if overlap > 0:
        raise SystemExit(f"ABORT: Found {overlap} overlapping clips between {val_dir} and {args.test_dir}!")
    print(f"Verified 0 overlapping audio hashes between {val_dir} ({len(items)} clips) and {args.test_dir}.")

    # Compare candidate scoring modes strictly on VAL split
    rng = np.random.default_rng(args.seed)
    val_views: list[tuple[str, int, np.ndarray]] = []
    for meta, y in items:
        lbl = 1 if meta.label == "ai" else 0
        val_views.append(("clean", lbl, y))
        if args.include_stress:
            val_views.append(("noise_15db", lbl, add_white_noise_snr(y, 15.0, rng)))
            val_views.append(("telephony_8k", lbl, simulate_telephony_8k(y)))

    mode_results: dict[str, dict[str, Any]] = {}
    for mode in ("robust_median_logit", "robust_mean_logit", "dual_view_logit"):
        print(f"\n=== Validation comparison: {mode} ===")
        raw_clean = []
        y_clean = []
        raw_all = []
        y_all = []
        regimes_all = []
        for cond, lbl, y in val_views:
            res = score_audio_robust(session, y, mode=mode, calibrator=None)
            raw_all.append(res.raw_prob_ai)
            y_all.append(lbl)
            regimes_all.append(res.regime)
            if cond == "clean":
                raw_clean.append(res.raw_prob_ai)
                y_clean.append(lbl)

        yc = np.array(y_clean, dtype=np.int32)
        rc = np.array(raw_clean, dtype=np.float64)
        ya = np.array(y_all, dtype=np.int32)
        ra = np.array(raw_all, dtype=np.float64)

        m_clean = _eval_summary("raw (val clean)", yc, rc)
        m_all = _eval_summary("raw (val clean+stress)", ya, ra)
        mode_results[mode] = {
            "yc": yc,
            "rc": rc,
            "ya": ya,
            "ra": ra,
            "regimes_all": regimes_all,
            "clean": m_clean,
            "all": m_all,
        }

    # Select winning mode purely on validation AUC across clean + stress (no test peeking!).
    best_mode = max(mode_results.keys(), key=lambda m: mode_results[m]["all"]["roc_auc"])
    print(f"\nSelected mode on VAL split (clean+stress ROC-AUC): {best_mode}")

    # Fit global Platt calibrator AND per-regime condition-aware calibrators strictly on VAL split.
    best_data = mode_results[best_mode]
    regimes_map: dict[str, dict[str, float]] = {}
    reg_arr = np.array(best_data["regimes_all"], dtype=object)
    for reg_name in ("wideband_clean", "narrowband_8k", "noisy_lt18db"):
        mask = reg_arr == reg_name
        y_reg = best_data["ya"][mask]
        r_reg = best_data["ra"][mask]
        if len(y_reg) >= 16 and len(set(int(v) for v in y_reg)) == 2:
            r_cal = fit_platt_from_scores(y_reg, r_reg, scoring_mode=best_mode, metadata={})
            regimes_map[reg_name] = {"scale": r_cal.scale, "bias": r_cal.bias}
            print(f"  Fitted regime '{reg_name}' (n={len(y_reg)}): scale={r_cal.scale}, bias={r_cal.bias}")

    base_cal = fit_platt_from_scores(
        best_data["ya"],
        best_data["ra"],
        scoring_mode=best_mode,
        metadata={
            "val_dir": str(val_dir),
            "val_n_clips": len(items),
            "val_n_views": int(len(best_data["ya"])),
            "test_dir_checked_zero_overlap": str(args.test_dir),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "val_clean_roc_auc": best_data["clean"]["roc_auc"],
            "val_all_roc_auc": best_data["all"]["roc_auc"],
            "condition_aware_regimes": list(regimes_map.keys()),
        },
    )
    cal = PlattCalibrator(
        scale=base_cal.scale,
        bias=base_cal.bias,
        scoring_mode=base_cal.scoring_mode,
        metadata=base_cal.metadata,
        regimes=regimes_map,
    )

    print(
        f"\nFitted Platt calibrator: global=(scale={cal.scale}, bias={cal.bias}), "
        f"regimes={len(cal.regimes)} (mode={cal.scoring_mode})"
    )
    cal_clean = np.array([cal.apply(float(p), regime="wideband_clean") for p in best_data["rc"]], dtype=np.float64)
    cal_all = np.array(
        [cal.apply(float(p), regime=str(rg)) for p, rg in zip(best_data["ra"], best_data["regimes_all"])],
        dtype=np.float64,
    )
    _eval_summary("calibrated (val clean)", best_data["yc"], cal_clean)
    _eval_summary("calibrated (val all)", best_data["ya"], cal_all)

    out_path = cal.save(args.save)
    print(f"\nSaved calibration artifact -> {out_path}")

    # Persist validation mode comparison for transparency
    val_summary_path = Path("eval_results") / "val_mode_selection.json"
    val_summary_path.parent.mkdir(parents=True, exist_ok=True)
    val_summary_path.write_text(
        json.dumps(
            {
                "selected_mode": best_mode,
                "calibration": {"scale": cal.scale, "bias": cal.bias, "metadata": cal.metadata},
                "modes": {
                    m: {"clean": d["clean"], "all": d["all"]} for m, d in mode_results.items()
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Saved validation selection report -> {val_summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
