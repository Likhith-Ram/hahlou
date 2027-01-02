"""Unit tests for src/r1_eval_gate.py."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from src.r1_eval_gate import (
    PredictionRecord,
    evaluate_r1_gates,
    fit_condition_aware_calibrator,
    load_records_from_file,
    main as gate_main,
)


def _synthetic_records(
    ai_score: float = 0.92,
    human_score: float = 0.08,
    n_per_lang: int = 12,
    total_ms: float = 45.0,
    rtf: float = 0.015,
    include_copy_synth: bool = False,
    include_unseen: bool = False,
) -> list[PredictionRecord]:
    recs: list[PredictionRecord] = []
    for cond in ("clean", "telephony_8k", "noise_15db", "delayed_3s", "ogg_opus"):
        for lang in ("hi", "ta", "te"):
            for i in range(n_per_lang):
                recs.append(
                    PredictionRecord(
                        path=f"{cond}/h_{lang}_{i}.wav",
                        label=0,
                        condition=cond,
                        score=human_score,
                        language=lang,
                        source="fleurs_test",
                        generator="human",
                        total_ms=total_ms,
                        rtf=rtf,
                    )
                )
                recs.append(
                    PredictionRecord(
                        path=f"{cond}/a_{lang}_{i}.wav",
                        label=1,
                        condition=cond,
                        score=ai_score,
                        language=lang,
                        source="indicsynth_xtts_v2" if i % 2 == 0 else "indicsynth_freevc24",
                        generator="xtts_v2" if i % 2 == 0 else "freevc24",
                        total_ms=total_ms,
                        rtf=rtf,
                        is_unseen_generator=(include_unseen and i % 2 == 0),
                    )
                )
    if include_copy_synth:
        for i in range(8):
            recs.append(
                PredictionRecord(
                    path=f"clean/cs_{i}.wav",
                    label=1,
                    condition="clean",
                    score=0.90,
                    language="hi",
                    source="copy_synth_vocos",
                    generator="copy_synth",
                    is_copy_synth=True,
                )
            )
    return recs


def test_evaluate_r1_gates_passes_strong_model() -> None:
    recs = _synthetic_records(include_copy_synth=True, include_unseen=True)
    rep = evaluate_r1_gates(recs, profile="production", fp32_records=recs, n_bootstrap=30)
    assert rep.overall_status == "GO"
    md = rep.to_markdown(title="Test Pass Report")
    assert "`GO`" in md and "Clean EER" in md and "Copy-Synth Shortcut EER" in md


def test_evaluate_r1_gates_flags_noisy_and_latency_nogo() -> None:
    recs = _synthetic_records(ai_score=0.45, human_score=0.72, total_ms=250.0, rtf=0.09)
    rep = evaluate_r1_gates(recs, profile="production", n_bootstrap=20)
    assert rep.overall_status == "NO-GO"
    failed_nogo = [c.name for c in rep.checks if c.status == "FAIL" and c.critical_nogo]
    assert any("FAR" in n for n in failed_nogo)
    assert any("Latency" in n for n in failed_nogo)
    with pytest.raises(ValueError, match="Unknown profile"):
        evaluate_r1_gates(recs, profile="bogus")


def test_fit_condition_aware_calibrator_separates_regimes() -> None:
    rng = np.random.default_rng(42)
    probs: list[float] = []
    labels: list[int] = []
    regimes: list[str] = []
    # Wideband clean well-centered; narrowband shifted low; tiny regime falls back.
    for _ in range(40):
        probs.append(float(np.clip(rng.normal(0.15, 0.04), 0.01, 0.99)))
        labels.append(0)
        regimes.append("wideband_clean")
        probs.append(float(np.clip(rng.normal(0.85, 0.04), 0.01, 0.99)))
        labels.append(1)
        regimes.append("wideband_clean")

        probs.append(float(np.clip(rng.normal(0.02, 0.008), 0.001, 0.99)))
        labels.append(0)
        regimes.append("narrowband_8k")
        probs.append(float(np.clip(rng.normal(0.18, 0.04), 0.001, 0.99)))
        labels.append(1)
        regimes.append("narrowband_8k")

    for i in range(4):
        probs.append(0.1 if i % 2 == 0 else 0.9)
        labels.append(i % 2)
        regimes.append("noisy_lt18db")

    cal = fit_condition_aware_calibrator(probs, labels, regimes, min_regime_samples=24)
    assert "wideband_clean" in cal.regimes
    assert "narrowband_8k" in cal.regimes
    assert "noisy_lt18db" not in cal.regimes  # fell back to global
    # Narrowband low raw AI prob (0.18) should be lifted strongly above human (0.02).
    assert cal.apply(0.18, regime="narrowband_8k") > 0.70
    assert cal.apply(0.02, regime="narrowband_8k") < 0.30


def test_load_records_json_and_csv_and_cli(tmp_path: Path) -> None:
    bench_json = tmp_path / "bench.json"
    bench_json.write_text(
        json.dumps({
            "records": [
                {"path": "a.wav", "codec": "clean", "label": 0, "language": "hi", "source": "fleurs_test", "prob_ai": 0.1, "total_ms": 30.0, "rtf": 0.01},
                {"path": "b.wav", "codec": "clean", "label": 1, "language": "hi", "source": "indicsynth_xtts_v2", "prob_ai": 0.9, "total_ms": 32.0, "rtf": 0.01},
                {"path": "eval_audio_stress/telephony_8k/t.wav", "codec": "clean", "label": 1, "language": "hi", "source": "indicsynth_xtts_v2", "prob_ai": 0.85, "total_ms": 33.0, "rtf": 0.01},
            ]
        }),
        encoding="utf-8",
    )
    csv_path = tmp_path / "preds.csv"
    csv_path.write_text(
        "path,label,condition,score,language,source\n"
        "c.wav,human,telephony_8k,0.12,ta,fleurs_test\n"
        "d.wav,ai,telephony_8k,0.88,ta,indicsynth_freevc24\n",
        encoding="utf-8",
    )
    loaded = load_records_from_file(bench_json)
    assert len(loaded) == 3
    assert loaded[2].condition == "telephony_8k"
    assert loaded[2].regime == "narrowband_8k"
    assert len(load_records_from_file(csv_path)) == 2

    out_md = tmp_path / "gate.md"
    out_json = tmp_path / "gate.json"
    rc = gate_main([
        "--inputs", str(bench_json), str(csv_path),
        "--profile", "teacher",
        "--out", str(out_md),
        "--out-json", str(out_json),
        "--bootstrap", "20",
    ])
    assert rc == 0 and out_md.is_file() and out_json.is_file()
