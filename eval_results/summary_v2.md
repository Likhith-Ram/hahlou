# Hahlou v0.2 Benchmark Summary (Noise-Adaptive Log-Odds + Disjoint Calibration)

- **Model:** `models/hahlou.onnx` (9.6 MB fine-tuned MobileNetV2, **unchanged weights**)
- **Scoring mode:** `robust_mean_logit` (selected strictly on disjoint `eval_audio_val/`, clean+stress ROC-AUC `0.7282` / clean `0.8433`)
- **Calibration artifact:** `models/calibration.json` (`scale=0.269406`, `bias=2.514902`, fitted strictly on `eval_audio_val/`, **0 overlapping SHA-256 hashes** with `eval_audio/`)
- **Held-out test set:** `eval_audio/` (`N = 96`: 48 `google/fleurs` test human + 48 `vdivyasharma/IndicSynth` AI across `hi`/`ta`/`te`, balanced gender & `freevc24`/`xtts_v2`)

## 1. Clean & Codec Robustness (v0.2)

| Slice | N (Human / AI) | EER (95% CI) | ROC-AUC | PR-AUC | F1 @0.60 | FAR / FRR @0.60 | Brier | p95 ms | RTF |
|-------|----------------|--------------|---------|--------|----------|-----------------|-------|--------|-----|
| `clean:robust_mean_logit` | 96 (48 / 48) | 20.83% (12.50–31.25%) | 0.8481 | 0.8358 | 0.7748 | 41.7% / 10.4% | 0.1982 | 135.38 | 0.0112 |
| `mp3:robust_mean_logit` | 96 (48 / 48) | 20.83% (12.50–29.17%) | 0.8633 | 0.8374 | 0.7921 | 27.1% / 16.7% | 0.1801 | 144.21 | 0.0113 |
| `ogg_opus:robust_mean_logit` | 96 (48 / 48) | 18.75% (12.50–29.17%) | 0.8459 | 0.8187 | 0.7778 | 37.5% / 12.5% | 0.1943 | 673.02 | 0.0232 |
| `ogg_vorbis:robust_mean_logit` | 96 (48 / 48) | 20.83% (13.49–31.25%) | 0.8537 | 0.8321 | 0.7778 | 37.5% / 12.5% | 0.1932 | 844.07 | 0.0397 |

## 2. Stress Tests (v0.2)

| Condition | N (Human / AI) | EER (95% CI) | ROC-AUC | PR-AUC | F1 @0.60 | FAR / FRR @0.60 | Brier | p95 ms | RTF |
|-----------|----------------|--------------|---------|--------|----------|-----------------|-------|--------|-----|
| `noise_15db` | 96 (48 / 48) | 31.25% (22.92–41.67%) | 0.7188 | 0.7278 | 0.2807 | 2.1% / 83.3% | 0.2352 | 1012.56 | 0.0474 |
| `telephony_8k` | 96 (48 / 48) | 22.92% (14.58–33.33%) | 0.8242 | 0.8005 | 0.6500 | 12.5% / 45.8% | 0.1840 | 674.19 | 0.0275 |
| `delayed_3s` | 96 (48 / 48) | 29.17% (18.75–37.50%) | 0.8281 | 0.8250 | 0.7500 | 35.4% / 18.8% | 0.1946 | 919.86 | 0.0376 |

## 3. Clean Operating Points & Language Breakdown (v0.2)

| Threshold | Accuracy | Precision | Recall | F1 | FAR | FRR |
|-----------|----------|-----------|--------|----|-----|-----|
| `0.40` (`UNCERTAIN`) | 0.6042 | 0.5595 | 0.9792 | 0.7121 | 77.1% | 2.1% |
| `0.60` (`SUSPICIOUS`) | 0.7396 | 0.6825 | 0.8958 | 0.7748 | 41.7% | 10.4% |
| `0.67` (test exact EER) | 0.7917 | 0.7917 | 0.7917 | 0.7917 | 20.8% | 20.8% |
| `0.80` (`HIGH RISK`) | 0.6875 | 0.9091 | 0.4167 | 0.5714 | 4.2% | 58.3% |

| Language | N (Human / AI) | EER | ROC-AUC | PR-AUC | F1 @0.60 | FAR / FRR @0.60 |
|----------|----------------|-----|---------|--------|----------|-----------------|
| `hi` (Hindi) | 32 (16 / 16) | 37.50% | 0.7305 | 0.6914 | 0.7500 | 56.2% / 6.2% |
| `ta` (Tamil) | 32 (16 / 16) | 25.00% | 0.8281 | 0.8637 | 0.7273 | 31.2% / 25.0% |
| `te` (Telugu) | 32 (16 / 16) | 6.25% | 0.9961 | 0.9963 | 0.8421 | 37.5% / 0.0% |

## 4. Mean Calibrated Probability by Source (Clean)

- `fleurs_test` (Human, n=48): `0.5396`
- `indicsynth_xtts_v2` (AI, n=24): `0.6930`
- `indicsynth_freevc24` (AI, n=24): `0.8045`
