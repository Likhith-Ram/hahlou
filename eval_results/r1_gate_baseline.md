# Hahlou v1 Baseline vs R1 Production Gate

- **Profile:** `production`
- **Decision:** **`NO-GO`**
- **Records evaluated:** `672`
- **Generated:** `2027-01-02T16:15:38.329019+00:00`

## Gate Checks

| Gate | Status | Actual | Target |
|---|---|---|---|
| Clean EER | **FAIL** | 20.83% | <= 4.5% |
| Clean ROC-AUC | **FAIL** | 0.8481 | >= 0.985 |
| Clean Brier | **FAIL** | 0.1982 | <= 0.06 |
| Clean FAR @0.60 | **FAIL (NO-GO)** | 41.67% | <= 2.5% |
| Clean FAR @0.80 | **FAIL** | 4.17% | <= 0.5% |
| Telephony 8k EER | **FAIL** | 22.92% | <= 7.5% |
| Telephony FRR @0.60 | **FAIL** | 45.83% | <= 10% |
| ogg_opus EER | **FAIL** | 18.75% | <= 6.5% |
| Noise 15 dB EER | **FAIL** | 31.25% | <= 10% |
| Noise 15 dB FRR @0.60 | **FAIL (NO-GO)** | 83.33% | <= 15% |
| Delayed 3s EER | **FAIL** | 29.17% | <= 6.5% |
| Worst-slice FAR @0.60 (clean) | **FAIL (NO-GO)** | 41.67% | <= 3% |
| Clean Max Per-Lang EER | **FAIL** | 37.50% | <= 6.5% |
| Clean Per-Lang EER Gap | **FAIL** | 31.25% | <= 3% |
| Telephony Max Per-Lang EER | **FAIL** | 31.25% | <= 10% |
| Worst-slice Latency p95 | **FAIL (NO-GO)** | 193.30 ms | <= 100 ms |
| Worst-slice RTF | **PASS** | 0.01 | <= 0.03 |

## Condition Slices

| Condition | N | EER (95% CI) | ROC-AUC | Brier | FAR@0.60 | FRR@0.60 | FAR@0.80 | p95 ms | RTF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `clean` | 96 | 20.83% (12.5–31.2%) | 0.8481 | 0.1982 | 41.7% | 10.4% | 4.2% | 114.0 | 0.0096 |
| `delayed_3s` | 96 | 29.17% (18.8–39.6%) | 0.8281 | 0.1946 | 35.4% | 18.8% | 2.1% | 193.3 | 0.0113 |
| `mp3` | 96 | 20.83% (12.5–31.2%) | 0.8633 | 0.1801 | 27.1% | 16.7% | 4.2% | 138.4 | 0.0105 |
| `noise_15db` | 96 | 31.25% (22.9–41.7%) | 0.7188 | 0.2352 | 2.1% | 83.3% | 0.0% | 141.0 | 0.0117 |
| `ogg_opus` | 96 | 18.75% (12.5–29.2%) | 0.8459 | 0.1943 | 37.5% | 12.5% | 4.2% | 143.7 | 0.0099 |
| `ogg_vorbis` | 96 | 20.83% (12.5–31.2%) | 0.8537 | 0.1932 | 37.5% | 12.5% | 4.2% | 136.0 | 0.0100 |
| `telephony_8k` | 96 | 22.92% (13.5–33.3%) | 0.8242 | 0.1840 | 12.5% | 45.8% | 0.0% | 152.1 | 0.0119 |

## Per-Language Breakdown

| Slice | N | EER | ROC-AUC | FAR@0.60 | FRR@0.60 |
|---|---:|---:|---:|---:|---:|
| `clean:hi` | 32 | 37.50% | 0.7305 | 56.2% | 6.2% |
| `clean:ta` | 32 | 25.00% | 0.8281 | 31.2% | 25.0% |
| `clean:te` | 32 | 6.25% | 0.9961 | 37.5% | 0.0% |
| `telephony_8k:hi` | 32 | 25.00% | 0.8242 | 6.2% | 56.2% |
| `telephony_8k:ta` | 32 | 25.00% | 0.8047 | 0.0% | 75.0% |
| `telephony_8k:te` | 32 | 31.25% | 0.8281 | 31.2% | 6.2% |
