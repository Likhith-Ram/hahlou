"""
notebooks/r1_kaggle_build_and_train.py — Self-contained Kaggle GPU runner for Hahlou R1.

Pushed directly via ``kaggle kernels push`` with ``enable_gpu: true`` and
``dataset_sources: ["likhithramgampala/hahlou-r1-eval-audio"]``.

Workflow:
  1. Fails fast if CUDA GPU is not attached.
  2. Installs ``ffmpeg`` (if available via apt) + ``onnx`` / ``onnxruntime``.
  3. Clones ``Likhith-Ram/hahlou`` branch ``feat/hahlou-v2`` and locates
     ``eval_audio/`` + ``eval_audio_val/`` under ``/kaggle/input``.
  4. Builds a strictly disjoint balanced training set (``hi``, ``ta``, ``te``)
     from ``google/fleurs`` **train** split + ``vdivyasharma/IndicSynth`` shifted
     offsets away from BOTH ``eval_audio`` (test) and ``eval_audio_val`` (val),
     deduplicated by SHA-256 and audited via ``verify_disjoint_manifests()``.
  5. Runs two GPU teacher sweeps + distillation + INT8 ONNX export via
     ``notebooks/r1_train_ssl_teacher.py``:
       - ``microsoft/wavlm-base-plus`` + ``nes2net`` + GRL + distill + ONNX
       - ``facebook/wav2vec2-xls-r-300m`` + ``conformer_tcm`` + GRL + distill + ONNX
  6. Copies compact artifacts (gate reports, summaries, calibrations, ONNX)
     directly into ``/kaggle/working/`` for ``kaggle kernels output``.
"""

from __future__ import annotations

import io
import json
import os
import random
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

# Offset anchors >= 3% away from BOTH:
#   test (prepare_eval.py):   (0.04, 0.22, 0.40, 0.58, 0.76, 0.92)
#   val  (calibrate_model.py): (0.12, 0.30, 0.47, 0.65, 0.83, 0.97)
# First 3 hit freevc24 (0-50%), last 3 hit xtts_v2 (55-100%).
TRAIN_INDICSYNTH_FRACS: tuple[float, ...] = (0.17, 0.35, 0.52, 0.61, 0.71, 0.87)
TRAIN_PER_LANG: int = int(os.environ.get("HAHLOU_TRAIN_PER_LANG", "80"))
REPO_URL: str = "https://github.com/Likhith-Ram/hahlou.git"
REPO_BRANCH: str = "feat/hahlou-v2"


def run_cmd(cmd: list[str], cwd: Path | None = None, check: bool = True) -> int:
    print(f"\n>>> {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc.returncode


def ensure_gpu_and_deps() -> None:
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError(
            "CUDA GPU is NOT available in this Kaggle kernel! "
            "Ensure enable_gpu=true and GPU quota is available."
        )
    print(
        f"[Kaggle R1] GPU: {torch.cuda.get_device_name(0)} "
        f"| VRAM: {torch.cuda.get_device_properties(0).total_memory / (1024 ** 3):.2f} GB "
        f"| torch: {torch.__version__}",
        flush=True,
    )
    # Install onnx + onnxruntime (and ffmpeg if apt works in Kaggle container).
    run_cmd([sys.executable, "-m", "pip", "install", "-q", "onnx", "onnxruntime", "soundfile", "librosa"])
    if shutil.which("ffmpeg") is None and shutil.which("apt-get") is not None:
        rc = run_cmd(["apt-get", "-qq", "update"], check=False)
        if rc == 0:
            run_cmd(["apt-get", "-qq", "install", "-y", "ffmpeg"], check=False)
    print(f"[Kaggle R1] ffmpeg available: {shutil.which('ffmpeg') is not None}", flush=True)


def locate_eval_dirs(input_root: Path) -> tuple[Path, Path]:
    eval_dir = None
    val_dir = None
    for manifest in input_root.rglob("manifest.csv"):
        parent = manifest.parent
        if parent.name == "eval_audio":
            eval_dir = parent
        elif parent.name == "eval_audio_val":
            val_dir = parent
    if eval_dir is None or val_dir is None:
        raise FileNotFoundError(
            f"Could not find eval_audio and eval_audio_val under {input_root}"
        )
    print(f"[Kaggle R1] Found eval={eval_dir} | val={val_dir}", flush=True)
    return eval_dir, val_dir


def build_disjoint_train_set(
    train_dir: Path,
    eval_dir: Path,
    val_dir: Path,
    per_lang: int,
    seed: int = 2027,
) -> Path:
    import soundfile as sf
    from huggingface_hub import hf_hub_download

    from src.config import SAMPLE_RATE
    from src.prepare_eval import (
        FLEURS_BASE_URL,
        HF_ROWS_URL,
        HF_SIZE_URL,
        LANGUAGES,
        _http_get_bytes,
        _http_get_json,
        preprocess_clip,
        select_stratified_candidates,
    )
    from src.prepare_eval_v2 import (
        ManifestV2Row,
        audio_sha256,
        file_audio_sha256,
        read_manifest,
        write_manifest_v2,
    )

    # Collect SHA-256 hashes from BOTH val and test to guarantee zero leakage.
    exclude_hashes: set[str] = set()
    for split_dir in (eval_dir, val_dir):
        for r in read_manifest(split_dir / "manifest.csv"):
            wav_path = split_dir / r.path
            if wav_path.is_file():
                exclude_hashes.add(file_audio_sha256(wav_path))
    print(f"[TrainBuild] Excluding {len(exclude_hashes)} existing val/test audio hashes.", flush=True)

    human_dir = train_dir / "human"
    ai_dir = train_dir / "AI"
    human_dir.mkdir(parents=True, exist_ok=True)
    ai_dir.mkdir(parents=True, exist_ok=True)
    all_rows: list[ManifestV2Row] = []

    for lang_idx, (lang_code, fleurs_cfg, synth_cfg) in enumerate(LANGUAGES):
        lang_seed = seed + lang_idx * 101

        # 1) FLEURS train split (disjoint from dev/test by dataset design).
        print(f"[TrainBuild:{lang_code}] Fetching FLEURS train.tsv ({fleurs_cfg})...", flush=True)
        tsv_path = hf_hub_download("google/fleurs", f"data/{fleurs_cfg}/train.tsv", repo_type="dataset")
        meta_by_name: dict[str, tuple[str, str]] = {}
        pool: list[dict[str, Any]] = []
        with open(tsv_path, encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split("\t")
                if len(parts) < 7:
                    continue
                fname = parts[1].strip()
                try:
                    n_samp = int(parts[5])
                except ValueError:
                    n_samp = 0
                if n_samp < int(SAMPLE_RATE * 3.5):
                    continue
                gender = parts[6].strip().lower()
                spk = f"fleurs_tr_{lang_code}_{parts[0].strip()}"
                meta_by_name[fname] = (gender, spk)
                pool.append({"filename": fname, "gender": gender})

        oversample = min(len(pool), int(per_lang * 2.5) + 20)
        targets = {
            x["filename"]
            for x in select_stratified_candidates(pool, oversample, key_fn=lambda x: x["gender"], seed=lang_seed)
        }
        per_gender_cap = (per_lang + 1) // 2
        gender_counts: dict[str, int] = defaultdict(int)
        human_picked = 0
        tar_url = f"{FLEURS_BASE_URL}/data/{fleurs_cfg}/audio/train.tar.gz"
        print(f"[TrainBuild:{lang_code}] Streaming FLEURS train.tar.gz for {per_lang} clips...", flush=True)
        req = urllib.request.Request(tar_url, headers={"User-Agent": "HahlouR1Train/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            with tarfile.open(fileobj=resp, mode="r|gz") as tf:
                seen = 0
                for member in tf:
                    if not member.isfile():
                        continue
                    base = Path(member.name).name
                    if base not in targets:
                        continue
                    seen += 1
                    gender, spk = meta_by_name.get(base, ("unknown", ""))
                    if gender_counts[gender] >= per_gender_cap and seen < len(targets) - 4:
                        continue
                    fobj = tf.extractfile(member)
                    if fobj is None:
                        continue
                    try:
                        y, sr = sf.read(io.BytesIO(fobj.read()), dtype="float32")
                    except Exception:
                        continue
                    proc = preprocess_clip(y, sr, min_duration_s=3.0, max_duration_s=8.0)
                    if proc is None:
                        continue
                    digest = audio_sha256(proc)
                    if digest in exclude_hashes:
                        continue
                    exclude_hashes.add(digest)
                    rel = f"human/{lang_code}_fleurs_tr_{human_picked:03d}.wav"
                    sf.write(train_dir / rel, proc, SAMPLE_RATE, subtype="PCM_16")
                    all_rows.append(
                        ManifestV2Row(
                            path=rel,
                            label="human",
                            language=lang_code,
                            source="fleurs_train",
                            gender=gender,
                            condition="clean",
                            generator="human",
                            speaker_id=spk,
                            sha256=digest,
                        )
                    )
                    gender_counts[gender] += 1
                    human_picked += 1
                    if human_picked >= per_lang:
                        break
        print(f"[TrainBuild:{lang_code}] Saved {human_picked} human clips ({dict(gender_counts)}).", flush=True)

        # 2) IndicSynth AI clips from train-only shifted offsets.
        size_url = (
            f"{HF_SIZE_URL}?dataset={urllib.parse.quote('vdivyasharma/IndicSynth')}"
            f"&config={urllib.parse.quote(synth_cfg)}"
        )
        size_data = _http_get_json(size_url, timeout=45)
        num_rows = next(
            s["num_rows"] for s in size_data["size"]["splits"] if s["split"] == "train"
        )
        eff_len = max(36, (per_lang // 2) + 8)
        rng = random.Random(lang_seed)
        cands: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for frac in TRAIN_INDICSYNTH_FRACS:
            offset = int(max(0.0, min(0.98, frac + rng.uniform(-0.006, 0.006))) * max(num_rows - eff_len, 0))
            url = (
                f"{HF_ROWS_URL}?dataset={urllib.parse.quote('vdivyasharma/IndicSynth')}"
                f"&config={urllib.parse.quote(synth_cfg)}"
                f"&split=train&offset={offset}&length={eff_len}"
            )
            time.sleep(0.5)
            data = _http_get_json(url, timeout=60)
            for item in data.get("rows", []):
                row = item.get("row", {})
                audio_list = row.get("audio") or []
                if not audio_list or not audio_list[0].get("src"):
                    continue
                src_url = audio_list[0]["src"]
                if src_url in seen_urls:
                    continue
                seen_urls.add(src_url)
                model = str(row.get("Generative Model") or "unknown").strip().lower()
                gender = str(row.get("Gender") or "unknown").strip().lower()
                spk = str(row.get("Target Speaker ID") or row.get("Source Speaker_ID") or "").strip()
                cands.append({"src": src_url, "model": model, "gender": gender, "speaker": spk})

        ordered = select_stratified_candidates(
            cands, len(cands), key_fn=lambda x: (x["model"], x["gender"]), seed=lang_seed
        )
        n_strata = max(len({(c["model"], c["gender"]) for c in ordered}), 1)
        cap_per_stratum = (per_lang + n_strata - 1) // n_strata
        strata_cnt: dict[tuple[str, str], int] = defaultdict(int)
        ai_picked = 0
        used_idx: set[int] = set()
        for enforce_cap in (True, False):
            if ai_picked >= per_lang:
                break
            for idx, c in enumerate(ordered):
                if ai_picked >= per_lang:
                    break
                if idx in used_idx:
                    continue
                key = (c["model"], c["gender"])
                if enforce_cap and strata_cnt[key] >= cap_per_stratum:
                    continue
                try:
                    raw = _http_get_bytes(c["src"], timeout=30, retries=3)
                    y, sr = sf.read(io.BytesIO(raw), dtype="float32")
                except Exception:
                    used_idx.add(idx)
                    continue
                proc = preprocess_clip(y, sr, min_duration_s=3.0, max_duration_s=8.0)
                used_idx.add(idx)
                if proc is None:
                    continue
                digest = audio_sha256(proc)
                if digest in exclude_hashes:
                    continue
                exclude_hashes.add(digest)
                gen_tag = "xtts_v2" if "xtts" in c["model"] else ("freevc24" if "freevc" in c["model"] else c["model"])
                rel = f"AI/{lang_code}_{gen_tag}_tr_{ai_picked:03d}.wav"
                sf.write(train_dir / rel, proc, SAMPLE_RATE, subtype="PCM_16")
                all_rows.append(
                    ManifestV2Row(
                        path=rel,
                        label="ai",
                        language=lang_code,
                        source=f"indicsynth_{gen_tag}_train",
                        gender=c["gender"],
                        condition="clean",
                        generator=gen_tag,
                        speaker_id=f"is_tr_{lang_code}_{c['speaker']}" if c["speaker"] else "",
                        sha256=digest,
                    )
                )
                strata_cnt[key] += 1
                ai_picked += 1
        print(f"[TrainBuild:{lang_code}] Saved {ai_picked} AI clips ({dict(strata_cnt)}).", flush=True)

    manifest_path = write_manifest_v2(train_dir / "manifest_v2.csv", all_rows)
    print(f"[TrainBuild] Total train rows: {len(all_rows)} -> {manifest_path}", flush=True)
    return manifest_path


def main() -> int:
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    ensure_gpu_and_deps()

    working = Path("/kaggle/working")
    repo_dir = working / "hahlou"
    if not repo_dir.exists():
        run_cmd(["git", "clone", "--depth", "1", "-b", REPO_BRANCH, REPO_URL, str(repo_dir)])
    os.chdir(repo_dir)
    sys.path.insert(0, str(repo_dir))
    run_cmd(["git", "log", "-n", "2", "--oneline"], cwd=repo_dir)

    eval_dir, val_dir = locate_eval_dirs(Path("/kaggle/input"))
    train_dir = working / "r1_train_data"
    build_disjoint_train_set(train_dir, eval_dir, val_dir, per_lang=TRAIN_PER_LANG)

    # Hard disjointness check before any training starts.
    run_cmd(
        [sys.executable, "-m", "src.prepare_eval_v2", "--verify-disjoint", str(train_dir), str(val_dir), str(eval_dir)],
        cwd=repo_dir,
    )

    p_ffmpeg = "0.20" if shutil.which("ffmpeg") else "0.0"
    runs = [
        {
            "name": "r1_wavlm_base_plus_nes2net",
            "model_id": "microsoft/wavlm-base-plus",
            "head": "nes2net",
            "epochs_warmup": "3",
            "epochs_finetune": "8",
            "unfreeze_layers": "4",
            "batch_size": "8",
        },
        {
            "name": "r1_xlsr_300m_conformer_tcm",
            "model_id": "facebook/wav2vec2-xls-r-300m",
            "head": "conformer_tcm",
            "epochs_warmup": "3",
            "epochs_finetune": "8",
            "unfreeze_layers": "6",
            "batch_size": "8",
        },
    ]

    out_export = working / "r1_outputs"
    out_export.mkdir(parents=True, exist_ok=True)
    combined: dict[str, Any] = {}

    for cfg in runs:
        run_out = working / "artifacts" / cfg["name"]
        cmd = [
            sys.executable,
            "notebooks/r1_train_ssl_teacher.py",
            "--train-dir", str(train_dir),
            "--val-dir", str(val_dir),
            "--test-dir", str(eval_dir),
            "--model-id", cfg["model_id"],
            "--head", cfg["head"],
            "--use-grl",
            "--p-ffmpeg-codec", p_ffmpeg,
            "--epochs-warmup", cfg["epochs_warmup"],
            "--epochs-finetune", cfg["epochs_finetune"],
            "--unfreeze-layers", cfg["unfreeze_layers"],
            "--batch-size", cfg["batch_size"],
            "--distill",
            "--distill-epochs", "12",
            "--export-onnx",
            "--out-dir", str(run_out),
        ]
        run_cmd(cmd, cwd=repo_dir)

        dst = out_export / cfg["name"]
        dst.mkdir(parents=True, exist_ok=True)
        for fname in (
            "leakage_audit.json",
            "r1_run_summary.json",
            "calibration_v2.json",
            "student_calibration_v2.json",
            "teacher_gate_report.md",
            "production_gate_report.md",
            "hahlou_v2.onnx",
            "hahlou_v2_int8.onnx",
        ):
            src_f = run_out / fname
            if src_f.is_file():
                shutil.copy2(src_f, dst / fname)
        summary_f = run_out / "r1_run_summary.json"
        if summary_f.is_file():
            combined[cfg["name"]] = json.loads(summary_f.read_text(encoding="utf-8"))

    (out_export / "r1_combined_summary.json").write_text(json.dumps(combined, indent=2), encoding="utf-8")
    print(f"\n[Kaggle R1] All sweeps finished! Exported artifacts -> {out_export}", flush=True)
    for k, v in combined.items():
        print(
            f"  {k}: teacher={v.get('teacher_decision')} prod={v.get('production_decision')} "
            f"best_val_macro_eer={v.get('best_val_macro_eer')}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
