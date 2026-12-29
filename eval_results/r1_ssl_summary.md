# Hahlou R1 SSL Teacher Benchmark (Kaggle GPU)

## `microsoft/wavlm-base-plus`
| Slice | SSL EER | v1 EER | ROC-AUC | Brier |
|---|---:|---:|---:|---:|
| `clean` | 8.33% | 20.83% | 0.9852 | 0.1044 |
| `telephony_8k` | 8.33% | 22.92% | 0.9878 | 0.1045 |
| `noise_15db` | 10.42% | 31.25% | 0.9661 | 0.1386 |
| `delayed_3s` | 8.33% | 29.17% | 0.9848 | 0.1974 |
| `clean:hi` | 0.00% | 37.50% | 1.0000 | — |
| `clean:ta` | 3.12% | 25.00% | 0.9766 | — |
| `clean:te` | 0.00% | 6.25% | 1.0000 | — |
