"""
src/r1_eval_gate.py — R1 Go/No-Go release gate evaluator & 3-regime calibrator.

Evaluates predictions from v1 ONNX benchmarks (``eval_results/v2_*.json``),
Kaggle/Colab SSL teacher runs, or distilled student INT8 ONNX models against
every quantitative gate in Section 4.2 of ``docs/v2/R1_MODEL_RESEARCH_PLAN.md``.

Also provides ``fit_condition_aware_calibrator()``, an L2-regularized 3-regime
Platt scaler (``wideband_clean``, ``narrowband_8k``, ``noisy_lt18db``) compatible
with ``src.scoring.PlattCalibrator`` and ``models/calibration.json``.

CLI usage::

    python -m src.r1_eval_gate \\
        --benchmark-json eval_results/v2_clean_codec.json eval_results/v2_telephony_8k.json \\
                         eval_results/v2_noise_15db.json eval_results/v2_delayed_3s.json \\
        --profile production \\
        --out eval_results/r1_gate_baseline.md
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression

from src.benchmark import (
    compute_brier_score,
    compute_confusion,
    compute_exact_eer,
    compute_roc_auc,
    stratified_bootstrap_ci,
)
from src.config import THRESH_HIGH, THRESH_SUS
from src.scoring import PlattCalibrator, logit

REGIMES: tuple[str, ...] = ("wideband_clean", "narrowband_8k", "noisy_lt18db")


@dataclass(frozen=True)
class PredictionRecord:
    """Normalized prediction record used across benchmark & SSL gate checks."""

    path: str
    label: int
    condition: str
    score: float
    language: str = "unknown"
    source: str = "unknown"
    generator: str = "unknown"
    total_ms: Optional[float] = None
    rtf: Optional[float] = None
    regime: str = "wideband_clean"
    is_copy_synth: bool = False
    is_unseen_generator: bool = False


@dataclass(frozen=True)
class GateCheck:
    """Single Go/No-Go criterion outcome."""

    name: str
    status: str  # "PASS" | "FAIL" | "SKIPPED"
    actual: str
    target: str
    critical_nogo: bool = False


@dataclass
class GateReport:
    """Full R1 release gate evaluation result."""

    profile: str
    overall_status: str  # "GO" | "NO-GO"
    checks: list[GateCheck] = field(default_factory=list)
    slices: dict[str, dict[str, Any]] = field(default_factory=dict)
    languages: dict[str, dict[str, Any]] = field(default_factory=dict)
    n_records: int = 0
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_markdown(self, title: str = "Hahlou R1 Go/No-Go Gate Report") -> str:
        lines: list[str] = [
            f"# {title}",
            "",
            f"- **Profile:** `{self.profile}`",
            f"- **Decision:** **`{self.overall_status}`**",
            f"- **Records evaluated:** `{self.n_records}`",
            f"- **Generated:** `{self.created_at}`",
            "",
            "## Gate Checks",
            "",
            "| Gate | Status | Actual | Target |",
            "|---|---|---|---|",
        ]
        for c in self.checks:
            tag = f"{c.status} (NO-GO)" if (c.status == "FAIL" and c.critical_nogo) else c.status
            lines.append(f"| {c.name} | **{tag}** | {c.actual} | {c.target} |")

        if self.slices:
            lines.extend([
                "",
                "## Condition Slices",
                "",
                "| Condition | N | EER (95% CI) | ROC-AUC | Brier | FAR@0.60 | FRR@0.60 | FAR@0.80 | p95 ms | RTF |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ])
            for cond, s in sorted(self.slices.items()):
                ci_lo, ci_hi = s["eer_ci95"]
                p95 = f"{s['p95_ms']:.1f}" if s.get("p95_ms") is not None else "—"
                rtf = f"{s['rtf']:.4f}" if s.get("rtf") is not None else "—"
                lines.append(
                    f"| `{cond}` | {s['n']} | {s['eer_pct']:.2f}% ({ci_lo:.1f}–{ci_hi:.1f}%) "
                    f"| {s['roc_auc']:.4f} | {s['brier']:.4f} | {s['far_060_pct']:.1f}% "
                    f"| {s['frr_060_pct']:.1f}% | {s['far_080_pct']:.1f}% | {p95} | {rtf} |"
                )

        if self.languages:
            lines.extend([
                "",
                "## Per-Language Breakdown",
                "",
                "| Slice | N | EER | ROC-AUC | FAR@0.60 | FRR@0.60 |",
                "|---|---:|---:|---:|---:|---:|",
            ])
            for key, s in sorted(self.languages.items()):
                lines.append(
                    f"| `{key}` | {s['n']} | {s['eer_pct']:.2f}% | {s['roc_auc']:.4f} "
                    f"| {s['far_060_pct']:.1f}% | {s['frr_060_pct']:.1f}% |"
                )
        return "\n".join(lines) + "\n"


def _infer_generator(source: str, explicit: str = "") -> str:
    if explicit and explicit != "unknown":
        return explicit
    low = source.lower()
    for known in ("xtts_v2", "freevc24", "cosyvoice", "openvoice", "indicf5", "rasa", "copy_synth"):
        if known in low:
            return known
    return "human" if ("fleurs" in low or "indicvoices" in low or "common" in low) else "unknown"


def _infer_regime_from_condition(condition: str) -> str:
    low = condition.lower()
    if any(k in low for k in ("telephony", "g711", "amr_nb", "narrowband")):
        return "narrowband_8k"
    if any(k in low for k in ("noise", "noisy", "plc")):
        return "noisy_lt18db"
    return "wideband_clean"


def _normalize_label(raw: Any) -> int:
    if isinstance(raw, (int, np.integer)):
        return 1 if int(raw) > 0 else 0
    s = str(raw).strip().lower()
    if s in ("1", "ai", "fake", "spoof", "synthetic"):
        return 1
    if s in ("0", "human", "real", "bonafide"):
        return 0
    raise ValueError(f"Unrecognized label value: {raw!r}")


def load_records_from_benchmark_json(path: str | Path) -> list[PredictionRecord]:
    """Load per-clip prediction records from ``src.benchmark`` JSON output."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out: list[PredictionRecord] = []
    for rec in data.get("records", []):
        source = str(rec.get("source") or "unknown")
        cond = str(rec.get("codec") or rec.get("condition") or "clean")
        if cond in ("", "unknown", "clean") and rec.get("path"):
            p_low = str(rec["path"]).lower()
            for key in (
                "telephony_8k",
                "noise_15db",
                "delayed_3s",
                "g711_mulaw_8k",
                "g711_alaw_8k",
                "plc_burst",
                "reverb",
            ):
                if key in p_low:
                    cond = key
                    break
        out.append(
            PredictionRecord(
                path=str(rec.get("path", "")),
                label=_normalize_label(rec.get("label", 0)),
                condition=cond,
                score=float(rec["prob_ai"]),
                language=str(rec.get("language") or "unknown"),
                source=source,
                generator=_infer_generator(source, str(rec.get("generator") or "")),
                total_ms=float(rec["total_ms"]) if rec.get("total_ms") is not None else None,
                rtf=float(rec["rtf"]) if rec.get("rtf") is not None else None,
                regime=str(rec.get("regime") or _infer_regime_from_condition(cond)),
                is_copy_synth=("copy_synth" in source.lower()),
                is_unseen_generator=bool(rec.get("is_unseen_generator", False)),
            )
        )
    return out


def load_records_from_file(path: str | Path) -> list[PredictionRecord]:
    """Load prediction records from JSON (list or ``{records: [...]}``) or CSV."""
    p = Path(path)
    if p.suffix.lower() == ".csv":
        rows: list[PredictionRecord] = []
        with p.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                source = str(r.get("source") or "unknown")
                cond = str(r.get("condition") or r.get("codec") or "clean")
                rows.append(
                    PredictionRecord(
                        path=str(r.get("path", "")),
                        label=_normalize_label(r["label"]),
                        condition=cond,
                        score=float(r.get("score") or r.get("prob_ai") or 0.0),
                        language=str(r.get("language") or "unknown"),
                        source=source,
                        generator=_infer_generator(source, str(r.get("generator") or "")),
                        total_ms=float(r["total_ms"]) if r.get("total_ms") else None,
                        rtf=float(r["rtf"]) if r.get("rtf") else None,
                        regime=str(r.get("regime") or _infer_regime_from_condition(cond)),
                        is_copy_synth=str(r.get("is_copy_synth", "")).lower() in ("1", "true", "yes")
                        or ("copy_synth" in source.lower()),
                        is_unseen_generator=str(r.get("is_unseen_generator", "")).lower()
                        in ("1", "true", "yes"),
                    )
                )
        return rows

    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "records" in data and data["records"]:
        if "prob_ai" in data["records"][0]:
            return load_records_from_benchmark_json(p)
        items = data["records"]
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError(f"Unsupported prediction JSON layout in {p}.")

    out: list[PredictionRecord] = []
    for item in items:
        source = str(item.get("source") or "unknown")
        cond = str(item.get("condition") or item.get("codec") or "clean")
        out.append(
            PredictionRecord(
                path=str(item.get("path", "")),
                label=_normalize_label(item["label"]),
                condition=cond,
                score=float(item.get("score", item.get("prob_ai", 0.0))),
                language=str(item.get("language") or "unknown"),
                source=source,
                generator=_infer_generator(source, str(item.get("generator") or "")),
                total_ms=float(item["total_ms"]) if item.get("total_ms") is not None else None,
                rtf=float(item["rtf"]) if item.get("rtf") is not None else None,
                regime=str(item.get("regime") or _infer_regime_from_condition(cond)),
                is_copy_synth=bool(item.get("is_copy_synth", False)) or ("copy_synth" in source.lower()),
                is_unseen_generator=bool(item.get("is_unseen_generator", False)),
            )
        )
    return out


# ── Slice metrics & Go/No-Go gate rules ───────────────────────────────────


_GATE_PROFILES: dict[str, dict[str, float]] = {
    "teacher": {
        "clean_eer": 3.0,
        "clean_roc_auc": 0.985,
        "telephony_eer": 6.0,
        "telephony_frr_060": 10.0,
        "codec_eer": 5.0,
        "noise_eer": 8.0,
        "noise_frr_060": 15.0,
        "delayed_eer": 5.0,
        "lang_clean_max_eer": 5.0,
        "lang_tel_max_eer": 9.0,
        "lang_gap_max": 4.0,
        "unseen_gen_eer": 7.0,
        "clean_far_060": 2.0,
        "clean_far_080": 0.5,
        "clean_brier": 0.06,
        "copy_synth_max_eer": 12.0,
        "any_far_060_collapse": 3.0,
        "p95_ms": math.inf,
        "rtf": math.inf,
        "quant_eer_delta": math.inf,
    },
    "production": {
        "clean_eer": 4.5,
        "clean_roc_auc": 0.985,
        "telephony_eer": 7.5,
        "telephony_frr_060": 10.0,
        "codec_eer": 6.5,
        "noise_eer": 10.0,
        "noise_frr_060": 15.0,
        "delayed_eer": 6.5,
        "lang_clean_max_eer": 6.5,
        "lang_tel_max_eer": 10.0,
        "lang_gap_max": 3.0,
        "unseen_gen_eer": 8.5,
        "clean_far_060": 2.5,
        "clean_far_080": 0.5,
        "clean_brier": 0.06,
        "copy_synth_max_eer": 12.0,
        "any_far_060_collapse": 3.0,
        "p95_ms": 100.0,
        "rtf": 0.03,
        "quant_eer_delta": 0.8,
    },
}


def _compute_slice_metrics(
    recs: Sequence[PredictionRecord],
    n_bootstrap: int = 300,
    seed: int = 42,
) -> Optional[dict[str, Any]]:
    y_true = np.array([r.label for r in recs], dtype=np.int32)
    y_score = np.array([r.score for r in recs], dtype=np.float64)
    if len(y_true) < 2 or len(np.unique(y_true)) < 2:
        return None
    eer, eer_thr = compute_exact_eer(y_true, y_score)
    ci = stratified_bootstrap_ci(
        y_true, y_score, lambda yt, ys: compute_exact_eer(yt, ys)[0], n_boot=n_bootstrap, seed=seed
    )
    ci_lo, ci_hi = ci if ci is not None else (eer, eer)
    auc = compute_roc_auc(y_true, y_score)
    brier = compute_brier_score(y_true, y_score)
    op60 = compute_confusion(y_true, y_score, THRESH_SUS)
    op80 = compute_confusion(y_true, y_score, THRESH_HIGH)
    times = [r.total_ms for r in recs if r.total_ms is not None and math.isfinite(r.total_ms)]
    rtfs = [r.rtf for r in recs if r.rtf is not None and math.isfinite(r.rtf)]
    return {
        "n": int(len(y_true)),
        "n_pos": int(np.sum(y_true == 1)),
        "n_neg": int(np.sum(y_true == 0)),
        "eer_pct": round(eer * 100.0, 2),
        "eer_threshold": round(eer_thr, 6),
        "eer_ci95": [round(ci_lo * 100.0, 2), round(ci_hi * 100.0, 2)],
        "roc_auc": round(auc, 4),
        "brier": round(brier, 4),
        "far_060_pct": round(float(op60["far"]) * 100.0, 2),
        "frr_060_pct": round(float(op60["frr"]) * 100.0, 2),
        "far_080_pct": round(float(op80["far"]) * 100.0, 2),
        "frr_080_pct": round(float(op80["frr"]) * 100.0, 2),
        "p95_ms": round(float(np.percentile(times, 95)), 2) if times else None,
        "rtf": round(float(np.mean(rtfs)), 4) if rtfs else None,
    }


def evaluate_r1_gates(
    records: Sequence[PredictionRecord],
    profile: str = "production",
    fp32_records: Optional[Sequence[PredictionRecord]] = None,
    n_bootstrap: int = 300,
) -> GateReport:
    """Evaluate prediction records against R1 Go/No-Go release criteria."""
    if profile not in _GATE_PROFILES:
        raise ValueError(f"Unknown profile '{profile}'. Expected 'teacher' or 'production'.")
    cfg = _GATE_PROFILES[profile]

    by_cond: dict[str, list[PredictionRecord]] = {}
    for r in records:
        by_cond.setdefault(r.condition, []).append(r)

    slices: dict[str, dict[str, Any]] = {}
    for cond, grp in by_cond.items():
        m = _compute_slice_metrics(grp, n_bootstrap=n_bootstrap)
        if m is not None:
            slices[cond] = m

    checks: list[GateCheck] = []

    def add_max(
        name: str,
        val: Optional[float],
        limit: float,
        unit: str = "%",
        nogo: bool = False,
        digits: int = 2,
    ) -> None:
        if val is None or not math.isfinite(limit):
            checks.append(GateCheck(name, "SKIPPED", "n/a", f"<= {limit:g}{unit}", nogo))
            return
        status = "PASS" if val <= limit else "FAIL"
        checks.append(GateCheck(name, status, f"{val:.{digits}f}{unit}", f"<= {limit:g}{unit}", nogo))

    def add_min(name: str, val: Optional[float], limit: float, nogo: bool = False) -> None:
        if val is None or not math.isfinite(limit):
            checks.append(GateCheck(name, "SKIPPED", "n/a", f">= {limit:g}", nogo))
            return
        status = "PASS" if val >= limit else "FAIL"
        checks.append(GateCheck(name, status, f"{val:.4f}", f">= {limit:g}", nogo))

    clean = slices.get("clean")
    add_max("Clean EER", clean["eer_pct"] if clean else None, cfg["clean_eer"])
    add_min("Clean ROC-AUC", clean["roc_auc"] if clean else None, cfg["clean_roc_auc"])
    add_max("Clean Brier", clean["brier"] if clean else None, cfg["clean_brier"], unit="", digits=4)
    add_max("Clean FAR @0.60", clean["far_060_pct"] if clean else None, cfg["clean_far_060"], nogo=True)
    add_max("Clean FAR @0.80", clean["far_080_pct"] if clean else None, cfg["clean_far_080"])

    tel = slices.get("telephony_8k") or slices.get("g711_mulaw_8k")
    add_max("Telephony 8k EER", tel["eer_pct"] if tel else None, cfg["telephony_eer"])
    add_max("Telephony FRR @0.60", tel["frr_060_pct"] if tel else None, cfg["telephony_frr_060"])

    for codec_key in ("ogg_opus", "aac_m4a"):
        if codec_key in slices:
            add_max(f"{codec_key} EER", slices[codec_key]["eer_pct"], cfg["codec_eer"])

    noise = slices.get("noise_15db")
    add_max("Noise 15 dB EER", noise["eer_pct"] if noise else None, cfg["noise_eer"])
    add_max("Noise 15 dB FRR @0.60", noise["frr_060_pct"] if noise else None, cfg["noise_frr_060"], nogo=True)

    delayed = slices.get("delayed_3s")
    add_max("Delayed 3s EER", delayed["eer_pct"] if delayed else None, cfg["delayed_eer"])

    # Calibration collapse check across every evaluated condition.
    if slices:
        worst_cond, worst_slice = max(slices.items(), key=lambda kv: kv[1]["far_060_pct"])
        add_max(
            f"Worst-slice FAR @0.60 ({worst_cond})",
            worst_slice["far_060_pct"],
            cfg["any_far_060_collapse"],
            nogo=True,
        )

    # Per-language fairness gates on clean & telephony slices.
    languages: dict[str, dict[str, Any]] = {}
    for target_cond, limit, label in (
        ("clean", cfg["lang_clean_max_eer"], "Clean"),
        ("telephony_8k", cfg["lang_tel_max_eer"], "Telephony"),
    ):
        cond_recs = by_cond.get(target_cond, [])
        lang_eers: list[float] = []
        for lang in sorted({r.language for r in cond_recs if r.language != "unknown"}):
            m = _compute_slice_metrics([r for r in cond_recs if r.language == lang], n_bootstrap=100)
            if m is not None:
                languages[f"{target_cond}:{lang}"] = m
                lang_eers.append(m["eer_pct"])
        if lang_eers:
            add_max(f"{label} Max Per-Lang EER", max(lang_eers), limit)
            if target_cond == "clean" and len(lang_eers) >= 2:
                add_max("Clean Per-Lang EER Gap", max(lang_eers) - min(lang_eers), cfg["lang_gap_max"])

    # Copy-synthesis shortcut check (real human=0 vs copy-synthesized human=1).
    copy_recs = [r for r in records if r.condition == "clean" and (r.is_copy_synth or r.label == 0)]
    if any(r.is_copy_synth for r in copy_recs) and any(r.label == 0 and not r.is_copy_synth for r in copy_recs):
        cs_pair = [
            PredictionRecord(
                path=r.path,
                label=1 if r.is_copy_synth else 0,
                condition="copy_synth",
                score=r.score,
                language=r.language,
                source=r.source,
            )
            for r in copy_recs
        ]
        cs_metrics = _compute_slice_metrics(cs_pair, n_bootstrap=100)
        if cs_metrics is not None:
            add_max("Copy-Synth Shortcut EER", cs_metrics["eer_pct"], cfg["copy_synth_max_eer"], nogo=True)

    # Unseen generator check (human=0 vs unseen AI=1 on clean).
    unseen_ai = [r for r in by_cond.get("clean", []) if r.is_unseen_generator and r.label == 1]
    clean_humans = [r for r in by_cond.get("clean", []) if r.label == 0]
    if unseen_ai and clean_humans:
        ug_metrics = _compute_slice_metrics(clean_humans + unseen_ai, n_bootstrap=100)
        if ug_metrics is not None:
            add_max("Unseen Generator EER", ug_metrics["eer_pct"], cfg["unseen_gen_eer"])

    # Latency & RTF checks (production profile).
    p95_vals = [s["p95_ms"] for s in slices.values() if s.get("p95_ms") is not None]
    rtf_vals = [s["rtf"] for s in slices.values() if s.get("rtf") is not None]
    if math.isfinite(cfg["p95_ms"]):
        add_max("Worst-slice Latency p95", max(p95_vals) if p95_vals else None, cfg["p95_ms"], " ms", nogo=True)
        add_max("Worst-slice RTF", max(rtf_vals) if rtf_vals else None, cfg["rtf"], "")

    # Quantization INT8 vs FP32 regression delta.
    if fp32_records and math.isfinite(cfg["quant_eer_delta"]):
        fp32_by_cond: dict[str, list[PredictionRecord]] = {}
        for r in fp32_records:
            fp32_by_cond.setdefault(r.condition, []).append(r)
        deltas: list[float] = []
        for cond, q_m in slices.items():
            f_m = _compute_slice_metrics(fp32_by_cond.get(cond, []), n_bootstrap=50)
            if f_m is not None:
                deltas.append(q_m["eer_pct"] - f_m["eer_pct"])
        if deltas:
            add_max("INT8 vs FP32 Max EER Delta", max(deltas), cfg["quant_eer_delta"])

    has_fail = any(c.status == "FAIL" for c in checks)
    return GateReport(
        profile=profile,
        overall_status="NO-GO" if has_fail else "GO",
        checks=checks,
        slices=slices,
        languages=languages,
        n_records=len(records),
    )


# ── L2-Regularized 3-Regime Condition-Aware Platt Calibrator ──────────────


def _fit_platt_pair(
    raw_probs: Sequence[float],
    labels: Sequence[int],
    c_reg: float = 1.0,
) -> tuple[float, float]:
    """Fit ``sigmoid(a * logit(p) + b)`` with L2 regularization and positive slope guard."""
    x = np.array([[logit(float(p))] for p in raw_probs], dtype=np.float64)
    y = np.array(labels, dtype=np.int32)
    clf = LogisticRegression(C=c_reg, solver="lbfgs", max_iter=1000)
    clf.fit(x, y)
    scale = float(clf.coef_[0][0])
    bias = float(clf.intercept_[0])
    if not (math.isfinite(scale) and math.isfinite(bias)) or scale <= 0.05:
        raise ValueError(f"Degenerate Platt fit (scale={scale:.4f}, bias={bias:.4f}).")
    return round(scale, 6), round(bias, 6)


def fit_condition_aware_calibrator(
    raw_probs: Sequence[float],
    labels: Sequence[int],
    regimes: Sequence[str],
    scoring_mode: str = "ssl_v2",
    min_regime_samples: int = 24,
    c_reg: float = 1.0,
    metadata: Optional[dict[str, Any]] = None,
) -> PlattCalibrator:
    """
    Fit global + per-regime Platt parameters strictly on held-out validation logits.

    Falls back cleanly to the global ``(scale, bias)`` whenever a regime lacks
    sufficient samples, lacks both classes, or yields a non-positive slope.
    """
    if not (len(raw_probs) == len(labels) == len(regimes)) or len(raw_probs) < 4:
        raise ValueError("raw_probs, labels, and regimes must have equal length >= 4.")

    global_scale, global_bias = _fit_platt_pair(raw_probs, labels, c_reg=c_reg)
    fitted_regimes: dict[str, dict[str, float]] = {}
    regime_stats: dict[str, dict[str, Any]] = {}

    for regime in sorted(set(regimes)):
        idx = [i for i, r in enumerate(regimes) if r == regime]
        r_probs = [raw_probs[i] for i in idx]
        r_labels = [labels[i] for i in idx]
        n_classes = len(set(r_labels))
        if len(idx) < min_regime_samples or n_classes < 2:
            regime_stats[regime] = {"n": len(idx), "fallback": "global"}
            continue
        try:
            rs, rb = _fit_platt_pair(r_probs, r_labels, c_reg=c_reg)
            fitted_regimes[regime] = {"scale": rs, "bias": rb}
            regime_stats[regime] = {"n": len(idx), "scale": rs, "bias": rb, "fallback": None}
        except ValueError as exc:
            regime_stats[regime] = {"n": len(idx), "fallback": f"global ({exc})"}

    meta = dict(metadata or {})
    meta.update({
        "calibration_type": "condition_aware_platt_l2",
        "c_reg": c_reg,
        "min_regime_samples": min_regime_samples,
        "regimes_fitted": regime_stats,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return PlattCalibrator(
        scale=global_scale,
        bias=global_bias,
        scoring_mode=scoring_mode,
        metadata=meta,
        regimes=fitted_regimes,
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Evaluate predictions against Hahlou R1 Go/No-Go gates.")
    p.add_argument(
        "--inputs",
        nargs="+",
        required=True,
        help="One or more benchmark JSON files or prediction CSV/JSON files.",
    )
    p.add_argument("--fp32-inputs", nargs="*", default=[], help="Optional FP32 baseline files for INT8 delta.")
    p.add_argument("--profile", choices=["teacher", "production"], default="production")
    p.add_argument("--title", default="Hahlou R1 Go/No-Go Gate Report")
    p.add_argument("--out", default=None, help="Optional Markdown report output path.")
    p.add_argument("--out-json", default=None, help="Optional JSON report output path.")
    p.add_argument("--bootstrap", type=int, default=300)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    all_records: list[PredictionRecord] = []
    for path in args.inputs:
        all_records.extend(load_records_from_file(path))
    fp32_records: list[PredictionRecord] = []
    for path in args.fp32_inputs:
        fp32_records.extend(load_records_from_file(path))

    report = evaluate_r1_gates(
        all_records,
        profile=args.profile,
        fp32_records=fp32_records or None,
        n_bootstrap=args.bootstrap,
    )
    md = report.to_markdown(title=args.title)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
    if args.out_json:
        jp = Path(args.out_json)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
