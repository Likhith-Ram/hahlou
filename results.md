# Hahlou — Benchmark Results

> **Evaluation metric:** Equal Error Rate (EER, lower is better) + ROC-AUC (higher is better) on **real held-out audio** (`N = 96`: 48 `google/fleurs` test human + 48 `vdivyasharma/IndicSynth` AI across Hindi, Tamil, and Telugu, balanced by gender and generator `freevc24`/`xtts_v2`).
> Preprocessing is identical for both classes: mono, 16 kHz, 16-bit PCM WAV, silence-trimmed (`top_db=30`), ≥ 3.0 s, RMS normalized to `0.1`.
> **No test-set leakage:** v0.2 mode selection and Platt calibration (`models/calibration.json`) were fitted strictly on a disjoint `eval_audio_val/` split (`google/fleurs` `dev` + shifted `IndicSynth` offsets; **0 overlapping SHA-256 audio hashes** with `eval_audio/`).

## Headline Before vs. After (Same `hahlou.onnx` Weights)

| Condition | v0.1 EER (`first_3s`) | **v0.2 EER** (`robust_mean_logit`) | v0.1 → **v0.2 ROC-AUC** | v0.1 → **v0.2 F1 @0.60** | v0.1 → **v0.2 Brier** | v0.2 RTF |
|---|---:|---:|---:|---:|---:|---:|
| `clean` | 27.08% | **20.83%** (12.50–31.25%) | 0.7574 → **0.8481** | 0.0392 → **0.7748** | 0.4517 → **0.1982** | 0.0112 |
| `mp3` | 25.00% | **20.83%** (12.50–29.17%) | 0.7852 → **0.8633** | 0.0000 → **0.7921** | 0.4741 → **0.1801** | 0.0113 |
| `ogg_opus` (WhatsApp/VoIP) | 27.08% | **18.75%** (12.50–29.17%) | 0.7604 → **0.8459** | 0.0000 → **0.7778** | 0.4617 → **0.1943** | 0.0232 |
| `telephony_8k` | 27.08% | **22.92%** (14.58–33.33%) | **0.8398** → 0.8242 | 0.0000 → **0.6500** | 0.4965 → **0.1840** | 0.0275 |
| `noise_15db` | 50.00% | **31.25%** (22.92–41.67%) | 0.5343 → **0.7188** | 0.0000 → **0.2807** | 0.4968 → **0.2352** | 0.0474 |
| `delayed_3s` (`first_3s` bypass test) | 49.17% | **29.17%** (18.75–37.50%) | 0.5074 → **0.8281** | 0.0000 → **0.7500** | 0.5000 → **0.1946** | 0.0376 |

*What changed in v0.2:* RMS-VAD sliding-window log-odds pooling (`robust_mean_logit`) + training-free SNR-gated STFT spectral gating and `80–4000 Hz` speech-core bandpass ([`src/scoring.py`](src/scoring.py)) + disjoint 2-parameter Platt calibration (`scale=0.2694`, `bias=2.5149`, [`src/calibrate_model.py`](src/calibrate_model.py)).

## By Language (`clean`, v0.1 → v0.2)

| Language | N (Human / AI) | v0.1 EER → **v0.2 EER** | v0.1 → **v0.2 ROC-AUC** | v0.2 F1 @0.60 | v0.2 FAR / FRR @0.60 |
|---|---:|---:|---:|---:|---|
| Telugu (`te`) | 32 (16 / 16) | 18.75% → **6.25%** | 0.8887 → **0.9961** | 0.8421 | 37.5% / 0.0% |
| Tamil (`ta`) | 32 (16 / 16) | 25.00% → 25.00% | 0.8281 → 0.8281 | 0.7273 | 31.2% / 25.0% |
| Hindi (`hi`) | 32 (16 / 16) | 43.75% → **37.50%** | 0.5547 → **0.7305** | 0.7500 | 56.2% / 6.2% |

## Key Findings & Honest Limitations

- **Operating-point trade-off (`clean`):** Global Platt calibration lifted `F1 @0.60` from `0.039` to `0.775`, but `FAR @0.60` is high (`41.7%`; `mean_prob` is `0.54` human / `0.69` `xtts_v2` / `0.80` `freevc24`) because a single intercept averages clean and lower-scoring noisy/telephony logits. At `0.80` (`HIGH RISK`), precision is **90.9%** with **4.2% FAR** (`41.7%` recall). Test exact EER threshold is **`0.670`**, matching validation clean EER threshold **`0.686`**.
- **Sample size & cross-dataset caveat:** `N = 96` yields ~±9–10% 95% CIs, and pairing `google/fleurs` (human) with `IndicSynth` (AI) can introduce residual channel differences. Re-run with `--per-lang 32` (`N = 192`) for tighter CIs and add in-the-wild recordings before claiming production readiness.
- **Generator & language gap:** `xtts_v2` remains harder than `freevc24` (mean `0.693` vs. `0.805`), and Hindi (`37.5%` EER) lags Telugu (`6.25%` EER) — both require targeted retraining in the next model version.
- **Full reports:** [`eval_results/summary.md`](eval_results/summary.md) (v0.1, all 17 rows), [`eval_results/summary_v2.md`](eval_results/summary_v2.md) (v0.2), [`eval_results/val_mode_selection.json`](eval_results/val_mode_selection.json), and `eval_results/*.json`.

## Reproducing

```powershell
.\venv\Scripts\python.exe -m src.prepare_eval --per-lang 16 --run-benchmark
.\venv\Scripts\python.exe -m src.calibrate_model --per-lang 16 --out eval_audio_val --save models/calibration.json
.\venv\Scripts\python.exe -m src.benchmark --manifest eval_audio\manifest.csv --codecs clean,mp3,ogg_opus,ogg_vorbis --mode robust_mean_logit --calibration models\calibration.json --output-json eval_results\v2_clean_codec.json
```
