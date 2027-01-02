# Hahlou v2 Model Research Plan

**Deliverable:** Milestone R1 (`SPEC.md`)  
**Scope:** Strictly research and architectural design to replace Hahlou's v1 `models/hahlou.onnx` (MobileNetV2) + AI4Bharat Rasa-era baseline with a larger-scale, telephony- and noise-resilient multilingual voice anti-spoofing architecture. Zero application source files in `c:\dev\Hahlou` were modified.

---

## 1. v1 Failure & Bottleneck Diagnosis (Grounded in Repository)

Hahlou v1 uses a single 9.6 MB (`9,597,482` bytes) Keras-exported MobileNetV2 2D-CNN (`models/hahlou.onnx`, input `'keras_tensor'` shape `[batch, 128, 94, 1]`, output `'output_0'` shape `[batch, 1]`), originally trained on synthetic / AI4Bharat Rasa-era speech (`src/config.py`, `src/model.py`, `SPEC.md`). While v0.2 introduced training-free noise-adaptive DSP and disjoint Platt calibration (`src/scoring.py`, `src/calibrate_model.py`), the underlying acoustic backbone remains unchanged between v0.1 and v0.2.

### 1.1 Architectural & Feature Extraction Bottlenecks

1. **Per-Window Min-Max Log-Mel Normalization Destroys Channel & Energy Cues (`src/features.py`)**
   - `_mel_to_tensor()` computes a 128-band log-Mel spectrogram (`SAMPLE_RATE=16_000`, `N_FFT=1_024`, `HOP_LENGTH=512`, `src/config.py`), converts power to dB with `librosa.power_to_db(mel, ref=np.max)`, and applies per-window min-max scaling `(mel_db - lo) / (hi - lo)` to `[0, 1]`.
   - **Failure impact:** Dividing every 3.0 s window independently by its own `(hi - lo)` dynamic range discards absolute spectral energy, loudness contour, and sub-band SNR. In quiet or noisy segments, low-energy background noise is linearly stretched across `[0, 1]`, amplifying stationary noise floors and erasing subtle vocoder attenuation cues.
2. **Rigid 94-Frame (3.0 s) 2D-CNN Input & Missing Phase / Glottal Modeling (`src/config.py`, `src/features.py`, `src/model.py`)**
   - `_pad_or_trim()` forces every window to `48,000` samples (`3.0 s`), producing `T = 94` frames (`128 x 94 x 1`).
   - MobileNetV2 depthwise-separable 2D convolutions treat time-frequency spectrograms as natural images, discarding phase spectra, fine-grained pitch-periodicity / micro-tremor, and long-range prosodic consistency beyond 3.0 s.
3. **Training-Time vs. Inference-Time Pipeline Divergence (`src/pipeline.py` vs. `src/scoring.py` & `api/main.py`)**
   - Batch `/analyze` calls `score_audio_robust()` (`src/scoring.py`), which applies `estimate_snr_db()` (`20 * log10(p90_rms / p15_rms)`), conditionally triggers `adaptive_denoise()` (`spectral_gate()` + 4th-order Butterworth `speech_core_bandpass()` 80–4000 Hz when SNR `< 18.0 dB`), and pools window logits via `robust_mean_logit`.
   - Live WebSocket `/stream` (`api/main.py`) feeds `StreamPipeline.write()` (`src/pipeline.py`), which runs `preprocess_audio_array()` **without** `adaptive_denoise()`, applies `PlattCalibrator` externally per window in `api/main.py`, and updates `RiskEngine` (`src/risk_engine.py`). Thus batch and streaming paths score noisy audio inconsistently.

### 1.2 Quantitative Failure Analysis Across Benchmark Slices (`results.md`, `eval_results/summary_v2.md`, `eval_results/summary.md`)

On the held-out `eval_audio/` benchmark (`N = 96`: `48` `google/fleurs` test human + `48` `vdivyasharma/IndicSynth` AI across `hi`/`ta`/`te`, balanced across gender and `freevc24`/`xtts_v2`, prepared by `src/prepare_eval.py`):

| Condition / Slice | v0.1 EER (`first_3s`) | v0.2 EER (`robust_mean_logit`) | v0.2 ROC-AUC | v0.2 FAR / FRR @0.60 | v0.2 p95 ms / RTF | Primary Root Cause |
|---|---:|---:|---:|---:|---:|---|
| `clean` | 27.08% | **20.83%** (12.50–31.25%) | 0.8481 | 41.7% / 10.4% | 135.38 / 0.0112 | Global Platt intercept bias + MobileNetV2 capacity ceiling |
| `telephony_8k` | 27.08% | **22.92%** (14.58–33.33%) | 0.8242 | 12.5% / 45.8% | 674.19 / 0.0275 | 4–8 kHz cutoff wipes high-freq artifacts; negative logit shift causes 45.8% FRR |
| `noise_15db` | 50.00% | **31.25%** (22.92–41.67%) | 0.7188 | 2.1% / 83.3% | 1012.56 / 0.0474 | Min-max mel stretches 15 dB noise; STFT gating distorts synthesis cues |
| `delayed_3s` | 49.17% | **29.17%** (18.75–37.50%) | 0.8281 | 35.4% / 18.8% | 919.86 / 0.0376 | Ambient lead-in (`rms=0.002 < 0.005`) partial overlap + window dilution |
| Telugu (`te`, clean) | 18.75% | **6.25%** | 0.9961 | 37.5% / 0.0% | — | High separability of `te` FLEURS vs. IndicSynth, yet still 37.5% FAR |
| Tamil (`ta`, clean) | 25.00% | **25.00%** | 0.8281 | 31.2% / 25.0% | — | Unseen speaker/phonetic mismatch; DSP/calibration yields 0 EER gain |
| Hindi (`hi`, clean) | 43.75% | **37.50%** | 0.7305 | 56.2% / 6.2% | — | Severe human false alarms (56.2% FAR) & low separation |

1. **`telephony_8k` Degradation (22.92% EER, 45.8% FRR@0.60, AUC drop 0.8398 -> 0.8242):**
   - `simulate_telephony_8k()` (`src/prepare_eval.py`) resamples `16 kHz -> 8 kHz -> 16 kHz`, imposing a hard Nyquist bandlimit at 4 kHz. Because `models/hahlou.onnx` relies heavily on upper-band mel bins (`4–8 kHz`) where Rasa/VITS/neural vocoders exhibit phase-smoothing or checkerboard artifacts, bandlimiting collapses raw AI logits downward (`val_all_roc_auc = 0.728154`, `eval_results/val_mode_selection.json`).
   - Notice also that `telephony_8k` latency jumps from `135.38 ms` p95 (`clean`) to `674.19 ms` p95 (`RTF 0.0275`) because `score_audio_robust` triggers `adaptive_denoise` or multi-window CPU STFT/inference overhead.
2. **`noise_15db` Collapse (31.25% EER, 83.3% FRR@0.60, 1012.56 ms p95):**
   - At 15 dB white Gaussian noise, v0.1 collapsed to chance (`50.00%` EER, `0.5343` AUC). In v0.2, `estimate_snr_db()` drops below `18.0 dB`, triggering `spectral_gate()` + `speech_core_bandpass()` (`80–4000 Hz`). While AUC recovers to `0.7188`, `spectral_gate()` introduces musical-noise artifacts and erases subtle vocoder cues, pushing raw logits negative so **83.3% of AI clips fall below `0.60`** (`FAR 2.1% / FRR 83.3%`), while p95 latency exceeds 1 second (`1012.56 ms`).
3. **`delayed_3s` Lead-In Vulnerability (49.17% -> 29.17% EER):**
   - `prepend_lead_in()` (`src/prepare_eval.py`) prepends 3.5 s of `0.002` RMS room noise. v0.1 `first_3s` scored purely ambient noise (`49.17%` EER). v0.2 skips silent windows (`VAD_RMS_THRESHOLD = 0.005`), recovering AUC to `0.8281`, yet EER remains `29.17%` (worse than `clean` `20.83%`) because boundary windows straddling the `3.5 s` onset mix ambient noise with partial speech, diluting `mean_logit` and skewing per-window min-max mel scaling.
4. **Generator Generalization Gap (`xtts_v2` 0.6930 vs. `freevc24` 0.8045):**
   - On `clean` audio (`eval_results/summary_v2.md`), mean calibrated `P(AI)` is `0.5396` (`fleurs_test`), `0.6930` (`indicsynth_xtts_v2`), and `0.8045` (`indicsynth_freevc24`). In v0.1 (`eval_results/summary.md`), raw `xtts_v2` mean probability (`0.038411`) was nearly indistinguishable from `fleurs_test` human (`0.037492`), confirming the v1 backbone overfitted to older VITS/Rasa-like vocoder artifacts and fails to separate modern autoregressive/flow-based zero-shot TTS (`XTTS-v2`) from real speech.
5. **Severe Language Disparities (Hindi 37.50% EER / 56.2% FAR vs. Telugu 6.25% EER):**
   - Across `N=32` per language (`clean`), Hindi exhibits `37.50%` EER (`AUC 0.7305`, `56.2% FAR@0.60`), Tamil `25.00%` EER (`AUC 0.8281`), and Telugu `6.25%` EER (`AUC 0.9961`). This reflects phonetic, prosodic, and speaker-pool imbalance in v1 training data plus differing acoustic-channel characteristics across FLEURS language subsets.
6. **Global Platt Intercept Bias (`models/calibration.json` -> 41.7% Clean FAR@0.60):**
   - `src/calibrate_model.py` fits a single global `PlattCalibrator(scale=0.269406, bias=2.514902)` pooled over `288` mixed validation views (`clean` + `noise_15db` + `telephony_8k`). Because noisy/telephony raw probabilities collapse toward `1e-4`–`1e-3` (`eer_threshold = 7.9e-5` on `val clean+stress` in `eval_results/val_mode_selection.json`), fitting a single large positive intercept (`bias=+2.514902`) shifts **all** probabilities upward. Consequently, clean human speech averages `0.5396`, causing **41.7% False Alarm Rate** on clean calls at `THRESH_SUS=0.60`, while simultaneously causing **83.3% False Reject Rate** on `noise_15db` (`45.8%` FRR on `telephony_8k`). A single 2-parameter global scalar cannot align distributions across heterogeneous SNR/codec regimes.
7. **`google/fleurs` vs. `IndicSynth` Channel Confounding (`results.md`, `src/prepare_eval.py`):**
   - Pairing human speech exclusively from `google/fleurs` with AI speech exclusively from `vdivyasharma/IndicSynth` leaves residual recording-environment and microphone/codec differences between the two corpora despite identical RMS normalization and silence trimming. Training or evaluating solely on disjoint single-source class pairings risks learning dataset-channel shortcuts rather than true synthesis artifacts.

---

## 2. v2 Architecture & Research Roadmap

To scale Hahlou from a brittle 9.6 MB spectrogram CNN to a production-grade multilingual call-defense engine, v2 separates **Teacher/Server Frontier Research** (high accuracy, open-set generalization) from **Distilled Production Serving** (low latency, quantized ONNX/TensorRT).

### 2.1 Self-Supervised Speech Front-Ends + Anti-Spoofing Back-Ends

Replace fixed 128-bin min-max log-mel + MobileNetV2 with raw-waveform self-supervised learning (SSL) speech foundation models paired with specialized spectro-temporal anti-spoofing back-ends:

1. **SSL Front-Ends (Waveform-Level, Multi-Layer Weighted Sum):**
   - **Candidate A (Primary Multilingual Baseline):** `Wav2Vec 2.0 XLS-R (300M)` (`facebook/wav2vec2-xls-r-300m`, Babu et al., Interspeech 2022, arXiv:2111.09296) — pretrained on 436k hours across 128 languages including Indian languages; proven standard in W2V2-AASIST (Tak et al., Odyssey 2022, arXiv:2202.12233).
   - **Candidate B (Noise & Multi-Speaker Robustness):** `WavLM Large` (Chen et al., IEEE JSTSP 2022, arXiv:2110.13900) — pretrained with masked speech denoising and multi-speaker overlap simulation, directly addressing Hahlou's `noise_15db` and real-call background interference failures.
   - **Candidate C (Indic Specialization):** `IndicWav2Vec` (`AI4Bharat/IndicWav2Vec`, Javed et al., AAAI 2022) — pretrained on Dhwani across 40 Indian languages; test both standalone and ensemble/adapter fusion with XLS-R/WavLM to close the Hindi (`37.50%` EER) and Tamil (`25.00%` EER) gap.
   - *Design choice:* Extract learnable weighted sums across **all** transformer hidden layers (not only the final layer), because lower/middle SSL layers preserve acoustic/vocoder micro-artifacts that upper semantic layers discard. Replace `librosa` min-max mel normalization with utterance/chunk-level zero-mean unit-variance raw waveform normalization (or learnable Sinc/conv front-ends).
2. **Anti-Spoofing Back-End Architectures (Evaluate 4 Families):**
   - **W2V2/WavLM + AASIST / AASIST2:** Integrated Spectro-Temporal Graph Attention Networks (Jung et al., ICASSP 2022, arXiv:2110.01200) and **AASIST2** (Zhang et al., arXiv:2309.08279), which uses multi-scale Res2Net blocks and duration-robust graph pooling to prevent collapse on short/partial-speech windows (addressing `delayed_3s` boundary chunks).
   - **W2V2/WavLM + Nes2Net:** Nested Res2Net (`arXiv:2504.05657`, IEEE TIFS) processes high-dimensional SSL embeddings directly without lossy dimensionality-reduction bottlenecks, cutting back-end parameters while improving cross-dataset generalization.
   - **W2V2/WavLM + Conformer-TCM:** Conformer with Temporal-Channel Modeling (`XLSR-Conformer + TCM`, Truong et al., Interspeech 2024, arXiv:2406.17376), capturing both local conv vocoder discontinuities and global temporal-channel correlations across variable-length streams.
   - **RawBMamba (End-to-End Non-SSL / Hybrid Check):** Bidirectional State-Space Model on raw waveforms (`arXiv:2406.06086`, Interspeech 2024) as a fast linear-complexity candidate for direct streaming or student architecture comparison.

### 2.2 Telephony, Codec & Channel Augmentation Pipeline

Eliminate reliance on brittle post-hoc `spectral_gate()` + `80–4000 Hz` bandpass (`src/scoring.py`) by baking realistic telecom degradations directly into training and validation:

1. **RawBoost Online Waveform Augmentation:** Apply Linear/Non-linear Convolutive Noise (LnL), Impulsive Signal-Dependent Additive Noise (ISD), and Stationary Signal-Independent Noise (SSI) (Tak et al., ICASSP 2022, arXiv:2111.04433) dynamically during training.
2. **Real PSTN / VoIP Codec & Bandwidth Simulation (Training & Eval):**
   - Narrowband telephony: `8 kHz` resampling + `G.711` (mu-law / A-law) + `AMR-NB` (`4.75–12.2 kbps`).
   - Wideband VoLTE / VoIP: `16 kHz` `AMR-WB`, `Opus` (`6–32 kbps` VBR/CBR), `Speex`, `AAC-LC`/`M4A` (matching Android hardware `MediaRecorder` output), and neural audio codecs (`EnCodec`/`DAC`, per ASVspoof 5 findings, arXiv:2502.08857).
   - Packet Loss Concealment (PLC) & jitter bursts: random `20–60 ms` frame drops with zero-fill / repetition / comfort-noise substitution, plus random `0.5–4.0 s` ambient lead-ins (`delayed_3s` resilience) and RIR reverberation.
3. **Unified Frontend Between Batch & Streaming:** Ensure `StreamPipeline` (`src/pipeline.py`) and batch scoring share the exact same causal preprocessing and calibration path, replacing `VAD_RMS_THRESHOLD = 0.005` with an energy + zero-crossing / neural VAD so boundary windows (`delayed_3s`) do not dilute speech scores.

### 2.3 Multi-Generator & Multi-Domain Indic Dataset Curation

Eliminate the `google/fleurs` (human) vs. `IndicSynth` (AI) channel shortcut and the `xtts_v2` / Hindi / Tamil weaknesses:

1. **Multi-Source Human Speech (No Single-Corpus Shortcut):**
   - Combine `google/fleurs`, `AI4Bharat/IndicVoices` (spontaneous & conversational speech across Indian dialects/background conditions), `CommonVoice` (`hi`/`ta`/`te`/`en`), and **codec-matched real conversational telephone speech** (e.g., Indic conversational corpora + recorded mobile mic/VoIP speech).
2. **Multi-Generator Synthetic Speech (Closed + Open-Set Split):**
   - Move beyond AI4Bharat Rasa/VITS-only baselines: train on diverse synthesis families including `IndicSynth` (`freevc24`, `xtts_v2`), `AI4Bharat Rasa` (`arXiv:2407.14056`), `IndicF5` / flow-matching / diffusion TTS, zero-shot voice cloning (`CosyVoice`, `OpenVoice`, `MaskGCT`, `Seed-TTS`-class / `Bark`), modern neural vocoders (`HiFi-GAN`, `BigVGAN`, `Vocos`), and **partial-fake** stitched utterances (`ADD 2022/2023` style human+AI spliced segments).
   - Hold out **completely unseen generator families** (e.g., hold out `xtts_v2` or diffusion/flow TTS from specific training folds) to measure genuine open-set generalization.
3. **Balanced Linguistic & Code-Mixed Coverage:**
   - Equalized speaker-disjoint splits across **Hindi (`hi`), Tamil (`ta`), Telugu (`te`), Indian English (`en-IN`), and Hinglish/Tanglish/Tenglish code-mixed speech** (matching `CallContextAnalyzer` in `src/context_layer.py`).
   - Strict speaker-level and source-level disjointness between `train`, `val`, and `eval` (verified by SHA-256 + speaker ID + corpus origin checks, extending `src/calibrate_model.py`), plus **same-source human vs. vocoded-human (copy-synthesis)** pairs so the model cannot cheat via corpus channel differences.

### 2.4 Condition-Aware Calibration & Domain Generalization

Fix the global Platt intercept bias (`scale=0.269406, bias=2.514902` -> 41.7% clean FAR vs. 83.3% noisy FRR):

1. **Domain-Adversarial / Contrastive Representation Learning:** Add a Gradient Reversal Layer (GRL) auxiliary head predicting `(codec_type, snr_bucket, language)` or apply Regularization-Assisted Contrastive Learning (RACL, Cheng et al., arXiv:2604.26465) so spoof embeddings are invariant to language and telephony channel.
2. **Condition-Aware Calibration (Multi-Regime Temperature / Platt Scaling):**
   - Replace single global Platt scaling (`models/calibration.json`) with a lightweight **condition-conditioned calibrator** conditioned on estimated SNR (`estimate_snr_db`) and bandwidth/spectral roll-off (`8 kHz` narrowband vs. `16 kHz` wideband vs. noisy `<18 dB`):
     `P(AI | z, c) = sigmoid(a_c * z + b_c)`, where `c in {wideband_clean, narrowband_8k, noisy_lt18db}`
   - Fit `(a_c, b_c)` via temperature/logistic calibration on held-out validation splits per condition, enforcing target operating constraints (e.g., clean FAR <= 2% at `THRESH_SUS=0.60`, high-risk FAR <= 0.5% at `THRESH_HIGH=0.80`) rather than pooling across incompatible logit distributions.

### 2.5 Production Inference Scaling (Distillation, Quantization & Serving)

300M-parameter SSL teachers (XLS-R / WavLM) cannot run at `<100 ms` p95 on CPU or mobile devices directly (`~500–1500 ms` per 3 s window on CPU). v2 bridges accuracy and latency via a **Teacher-Student + Serving** pipeline:

1. **Two-Stage Knowledge Distillation (`DistillW2V2` Pattern + Logit/Hidden Matching):**
   - Distill the `WavLM-Large / XLS-R + Nes2Net/AASIST2` teacher ensemble into:
     - **Server Streaming Student (~8–25M params):** Causal **Conformer-TCM** or **ECAPA-TDNN / Light-Res2Net** (or `DistillW2V2`-style causal transformer, Fu et al., arXiv:2303.09278) operating on chunked `1.0 s`–`2.0 s` streaming windows with `250–500 ms` lookahead, distilling intermediate hidden states (MSE/cosine) + soft teacher logits (KL divergence) + clean-to-telephony consistency loss.
     - **On-Device Mobile Student (<5 MB INT8):** Compact **MobileNetV3 / Light-CNN / Scalable AASIST** (`arXiv:2507.11777`) for preliminary client-side screening via `onnxruntime-react-native` once native prebuild is enabled.
2. **Quantization & Batched Inference (`models/hahlou_v2.onnx`):**
   - Export student models to ONNX (`opset >= 17`) with **INT8 Quantization-Aware Training (QAT)** or calibrated static PTQ (`onnxruntime.quantization`), verifying `<0.5%` EER regression vs. FP32.
   - Replace sequential single-window CPU calls inside `ThreadPoolExecutor(max_workers=4)` (`api/main.py`) with **dynamic micro-batching** or **TensorRT / ONNX Runtime GPU/CPU EP** + decoupled ffmpeg/PyAV decoding (`m4a`/`aac`/`opus`) for `<100 ms` p95 and `RTF <= 0.03` on batch and `<150 ms` per hop on `/stream`.

---

## 3. Curated Primary Sources & Chinese Team Iterations / Failures

All citations below are verified primary publications, official challenge overviews, and technical reports.

### 3.1 Foundational Anti-Spoofing, SSL & Indic Speech Literature

1. **Wav2Vec 2.0 XLS-R + AASIST + RawBoost:** Hemlata Tak, Massimiliano Todisco, Xin Wang, Jee-weon Jung, Junichi Yamagishi, and Nicholas Evans, *"Automatic Speaker Verification Spoofing and Deepfake Detection Using Wav2Vec 2.0 and Data Augmentation"*, **Odyssey 2022** ([arXiv:2202.12233](https://arxiv.org/abs/2202.12233)). Demonstrated up to ~90% relative EER reduction on ASVspoof 2021 LA/DF by fine-tuning XLS-R (300M) with AASIST and RawBoost.
2. **XLS-R Pretraining:** Arun Babu, Changhan Wang, Andros Tjandra, Kushal Lakhotia, Qiantong Xu, Naman Goyal, Kritika Singh, Patrick von Platen, Yatharth Saraf, Juan Pino, Alexei Baevski, Alexis Conneau, and Michael Auli, *"XLS-R: Self-supervised Cross-lingual Speech Representation Learning at Scale"*, **Interspeech 2022** ([arXiv:2111.09296](https://arxiv.org/abs/2111.09296)). 436k hours across 128 languages.
3. **WavLM:** Sanyuan Chen, Chengyi Wang, Zhengyang Chen, Yu Wu, Shujie Liu, Zhuo Chen, Jinyu Li, Naoyuki Kanda, Takuya Yoshioka, Xiong Xiao, Jian Wu, Long Zhou, Shuo Ren, Yanmin Qian, Yao Qian, Michael Zeng, Xiangzhan Yu, and Furu Wei (Microsoft Research & SJTU), *"WavLM: Large-Scale Self-Supervised Pre-Training for Full Stack Speech Processing"*, **IEEE JSTSP 2022** ([arXiv:2110.13900](https://arxiv.org/abs/2110.13900)). Masked speech denoising pretraining yields superior robustness in noisy/multi-talker conditions.
4. **AASIST:** Jee-weon Jung, Hee-Soo Heo, Hemlata Tak, Hye-jin Shim, Joon Son Chung, Bong-Jin Lee, Ha-Jin Yu, and Nicholas W. D. Evans, *"AASIST: Audio Anti-Spoofing Using Integrated Spectro-Temporal Graph Attention Networks"*, **IEEE ICASSP 2022** ([arXiv:2110.01200](https://arxiv.org/abs/2110.01200)).
5. **RawBoost:** Hemlata Tak, Madhu R. Kamble, Jose Patino, Massimiliano Todisco, and Nicholas W. D. Evans, *"RawBoost: A Raw Data Boosting and Augmentation Method applied to Automatic Speaker Verification Anti-Spoofing"*, **IEEE ICASSP 2022** ([arXiv:2111.04433](https://arxiv.org/abs/2111.04433)).
6. **Conformer-TCM:** Duc-Tuan Truong, Ruijie Tao, Tuan Nguyen, Hieu-Thi Luong, Kong Aik Lee, and Eng Siong Chng, *"Temporal-Channel Modeling in Multi-head Self-Attention for Synthetic Speech Detection"*, **Interspeech 2024** ([arXiv:2406.17376](https://arxiv.org/abs/2406.17376)).
7. **Nes2Net:** *"Nes2Net: A Lightweight Nested Architecture for Foundation Model Driven Speech Anti-spoofing"*, **IEEE TIFS** ([arXiv:2504.05657](https://arxiv.org/abs/2504.05657)). Avoids dimensionality-reduction loss on SSL embeddings.
8. **RawBMamba:** *"RawBMamba: End-to-End Bidirectional State Space Model for Audio Deepfake Detection"*, **Interspeech 2024** ([arXiv:2406.06086](https://arxiv.org/abs/2406.06086)).
9. **Scalable AASIST:** Ivan Viakhirev, Daniil Sirota, Aleksandr Smirnov, and Kirill Borodin, *"Towards Scalable AASIST: Refining Graph Attention for Speech Deepfake Detection"*, **Interspeech 2025 / preprint** ([arXiv:2507.11777](https://arxiv.org/abs/2507.11777)). Replaces heavy learned graph pooling with magnitude/mean node aggregation for lower inference cost.
10. **ASVspoof 5 (Telephony, Codecs & Neural Codecs):** Xin Wang, Hector Delgado, Hemlata Tak, Junichi Yamagishi, et al., *"ASVspoof 5: Design, Collection and Validation of Resources for Spoofing, Deepfake, and Adversarial Attack Detection Using Crowdsourced Speech"* ([arXiv:2502.08857](https://arxiv.org/abs/2502.08857)) and *"ASVspoof 5: Crowdsourced Speech Data, Deepfakes, and Adversarial Attacks at Scale"* ([arXiv:2408.08739](https://arxiv.org/abs/2408.08739)). Establishes how Opus, AMR, Speex, MP3, 8 kHz downsampling, and neural codecs (`EnCodec`) degrade standard detectors.
11. **Indic Speech Benchmarks & TTS:**
    - Tahir Javed et al. (AI4Bharat), *"Towards Building ASR Systems for the Next Billion Users"* (**AAAI 2022**, `IndicWav2Vec`).
    - Praveen Srinivasa Varadhan, Ashwin Sankar, Giri Raju, and Mitesh M. Khapra (AI4Bharat), *"Rasa: Building Expressive Speech Synthesis Systems for Indian Languages in Low-resource Settings"*, **Interspeech 2024** ([arXiv:2407.14056](https://arxiv.org/abs/2407.14056)).
    - Divya V. Sharma, Vijval Ekbote, and Anubha Gupta, *"IndicSynth: A Large-Scale Multilingual Synthetic Speech Dataset for Low-Resource Indian Languages"*, **ACL 2025** ([https://aclanthology.org/2025.acl-long.1070/](https://aclanthology.org/2025.acl-long.1070/)).

### 3.2 Chinese Teams' Architecture Iterations, Production Constraints & Documented Failures

Chinese academic labs (CASIA, USTC-NERCSLIP, Tsinghua, SJTU, NWPU) and industrial speech/security teams (Tencent Youtu / Tencent Cloud Xiaowei, Ant Group / Alibaba, ByteDance, iFlytek, NetEase Games AI Lab) have driven the largest real-world benchmarks for call-screening, low-quality telephony, and voice-defense pipelines. Across multiple iterations (ADD 2022 -> ADD 2023 / DADA 2023 -> AT-ADD & industrial deployments), they documented six recurring failure patterns and architectural pivots:

| Team / Initiative | Primary Verifiable Reference | Iteration Trajectory | Concrete Failure Mode Encountered & Mitigation Adopted |
|---|---|---|---|
| **CASIA & Tsinghua (ADD 2022 -> ADD 2023 Organizers)** | Jiangyan Yi, Ruibo Fu, Jianhua Tao, et al., *"ADD 2022: the First Audio Deep Synthesis Detection Challenge"*, **IEEE ICASSP 2022** ([arXiv:2202.08433](https://arxiv.org/abs/2202.08433)); Jiangyan Yi, Jianhua Tao, Ruibo Fu, et al., *"ADD 2023: the Second Audio Deepfake Detection Challenge"*, **DADA@IJCAI 2023** ([arXiv:2305.13774](https://arxiv.org/abs/2305.13774)) | **v1** Clean ASVspoof-style binary real/fake -> **v2** ADD 2022 Track 1 (Low-Quality / noisy & compressed) + Track 2 (Partially Fake) -> **v3** ADD 2023 Manipulation Region Location (RL) + Algorithm Recognition (AR) | **Failures:** (1) Models trained on studio audio latched onto narrow high-frequency bands or silence cues and collapsed completely under background noise, room reverberation, and telephony compression; (2) A single monolithic classifier failed to generalize across unseen TTS/VC vocoders; (3) Utterance-level binary pooling failed when short synthetic phrases were spliced inside genuine speech (partial-fake dilution). **Pivot:** Explicit noise/telephony tracks, frame-level boundary localization, and open-set attribution. |
| **USTC-NERCSLIP (USTC / iFlytek ecosystem)** | Haochen Wu, Zhuhai Li, Luzhen Xu, Zhenhua Ling, Wu Guo, et al., *"The USTC-NERCSLIP System for the Track 1.2 of Audio Deepfake Detection (ADD 2023) Challenge"*, **DADA@IJCAI 2023** (CEUR-WS / USTC) | Hand-crafted LFCC/CQCC + ResNet/LCNN -> Wav2Vec 2.0 front-end + AASIST back-end + multi-level noise & vocoder re-synthesis | **Failures:** Clean-trained spectral models suffered catastrophic domain shift against real-world noise and unseen neural vocoders in two-round Fake Game evaluations. **Pivot:** Replaced hand-crafted features with `wav2vec 2.0 + AASIST` and introduced **multi-vocoder copy-synthesis** + multi-environment noise augmentation, reaching `12.45%` WEER across two-round evaluations. |
| **CASIA IOA (Short-Utterance Anti-Spoofing)** | Yuxiang Zhang, Jingze Lu, Zengqiang Shang, Wenchao Wang, and Pengyuan Zhang, *"Improving Short Utterance Anti-Spoofing with AASIST2"*, **Preprint / IOA CAS** ([arXiv:2309.08279](https://arxiv.org/abs/2309.08279)) | Standard AASIST (fixed/longer context) -> **AASIST2** (multi-scale Res2Net + duration-robust graph attention) | **Failure:** Standard AASIST degraded sharply on short speech segments (`1–2 s`, analogous to quick call greetings or VAD-segmented hops in Hahlou's `delayed_3s` and `/stream`). **Pivot:** Multi-scale receptive fields + improved graph pooling preserved discriminability on short utterances without lengthening latency windows. |
| **Tencent Cloud Xiaowei & Tencent Youtu Lab** | Yanzhe Fu, Yueteng Kang, Songjun Cao, and Long Ma, *"DistillW2V2: A Small and Streaming Wav2vec 2.0 Based ASR Model"* ([arXiv:2303.09278](https://arxiv.org/abs/2303.09278)); Bo Cheng, Songjun Cao, Xiaoming Zhang, et al., *"Diffusion Reconstruction towards Generalizable Audio Deepfake Detection"* ([arXiv:2604.26465](https://arxiv.org/abs/2604.26465)) | Full bidirectional Wav2Vec 2.0 -> **DistillW2V2** causal streaming student; Standard binary cross-entropy -> Diffusion hard-sample reconstruction + **RACL** contrastive regularization | **Failures:** (1) Full Wav2Vec 2.0's bidirectional self-attention cannot run causally in live call streaming and exceeds edge/server compute budgets; (2) Standard binary classifiers overfit to easy known vocoders and fail on hard unseen cross-domain samples. **Pivot:** Two-stage MSE hidden + output distillation achieved **8x speedup and 12x smaller footprint** at `480 ms` streaming latency; diffusion hard-sample generation + RACL tightened decision boundaries on unseen domains. |
| **Ant Group (FinTech / Alipay Anti-Spoofing)** | *"AT-ADD: A Benchmark and Challenge for Robust and All-Type Audio Deepfake Detection"*, **ACM MM Challenge / arXiv** ([arXiv:2608.23437](https://arxiv.org/abs/2608.23437)) | Speech-only clean anti-spoofing -> Latent Space Augmentation (LSA) & replay-aware dual-attribute (`ReplayFactor`) + AT-ADD robust all-type detection | **Failures:** In live payment/call screening, channel distortions, microphone/loudspeaker replay, non-speech background audio, and short call utterances caused high false-positive friction or missed replay/voice-conversion samples. **Pivot:** Latent-space augmentation and explicit channel/replay robustness benchmarking. |
| **ByteDance (Multilingual Zero-Shot Era)** | *"SpeechFake: A Large-Scale Multilingual Speech Deepfake Dataset Incorporating Cutting-Edge Generation Methods"* ([arXiv:2507.21463](https://arxiv.org/abs/2507.21463)) | English/Mandarin narrow-generator training -> 46-language, 40-generator (>3M clips, >3,000h) multi-paradigm training | **Failure:** Detectors trained on legacy Tacotron/VITS pipelines failed abruptly against zero-shot LLM/flow/diffusion voice synthesis across non-English languages (exact mirror of Hahlou's `xtts_v2` and Hindi failures). **Pivot:** Massive generator-diverse and cross-lingual corpus curation. |
| **NetEase Games AI Lab & SJTU** | Haoyue Zhan, Yang Zhang, Xinyuan Yu, *"The NeteaseGames System for Fake Audio Generation Task of 2023 ADD Challenge"*, **DADA@IJCAI 2023** (CEUR-WS); SJTU codec/attribution studies | Legacy vocoder generation/detection -> FastPitch + BERT prosody-guided synthesis; SJTU telephony codec artifact analysis | **Failure:** Prosody-aware TTS and lossy telephony codecs (`AMR`/`G.711`) strip naive spectral cues and defeat discriminators tuned only to robotic prosody or clean high-frequency artifacts. **Pivot:** Force detectors to inspect deep SSL structural representations and simulate lossy telephony channels end-to-end. |

**Direct Translation to Hahlou v2:** Hahlou v1 is currently stuck at the exact "Pre-ADD 2022" stage Chinese teams abandoned in 2022: a small spectrogram CNN trained on clean narrow-generator data, evaluated with global thresholds. Adopting **WavLM/XLS-R + Nes2Net/AASIST2/Conformer-TCM**, **RawBoost + real G.711/AMR/Opus/AAC augmentation**, **copy-synthesis + multi-generator Indic curation**, **condition-aware calibration**, and **DistillW2V2-style causal student distillation + INT8 ONNX** directly avoids repeating those documented failures.

---

## 4. Structured Experiment Matrix & Go/No-Go Gates

### 4.1 Phased Research & Experiment Matrix

| Phase | Experiment ID | Front-End / Back-End | Training Data & Augmentation | Calibration / Serving | Primary Ablation Question |
|---|---|---|---|---|---|
| **P0: Eval Hygiene** | `E0-EvalSet` | Existing `hahlou.onnx` (control) | Expand held-out `eval_audio/` from `N=96` to `N >= 600` (`150/lang` across `hi`, `ta`, `te`, `en-IN` + code-mixed; add `IndicVoices` human, copy-synthesized human, `CosyVoice`/`OpenVoice`/`IndicF5` unseen AI, real AMR-NB/AMR-WB/Opus/AAC/PLC) | Existing global Platt (`models/calibration.json`) | Tightens 95% EER CI from `±10%` to `±2–3%` and removes `fleurs`-vs-`IndicSynth` channel confounding |
| **P1: SSL Teacher Sweep** | `E1-XLS-R-AASIST2`<br>`E1-WavLM-AASIST2`<br>`E1-WavLM-Nes2Net`<br>`E1-IndicW2V-Fusion`<br>`E1-ConformerTCM` | `XLS-R 300M` / `WavLM Large` / `IndicWav2Vec` weighted layer sum + `AASIST2` / `Nes2Net` / `Conformer-TCM` | Multi-source Indic + `SpeechFake`/`IndicSynth`/`Rasa` + RawBoost + online `8 kHz` G.711/AMR-NB/Opus/AAC + `0–30 dB` noise + `0–4 s` random lead-in | Validation per-condition Platt scaling (FP32 GPU) | Which SSL + back-end best closes `hi` (`37.5%`), `ta` (`25.0%`), `noise_15db` (`31.25%`), and `telephony_8k` (`22.92%`)? |
| **P2: Channel & Open-Set Hardening** | `E2-CopySynth-GRL`<br>`E2-ConditionCal` | Winning P1 teacher + GRL `(codec, snr, lang)` head or RACL contrastive loss | Add neural-vocoder copy-synthesis on `IndicVoices`/`FLEURS` human clips; leave-one-generator-out (`xtts_v2`, flow-TTS) | 3-regime condition-aware calibrator (`wideband_clean`, `narrowband_8k`, `noisy_lt18db`) | Does copy-synthesis + GRL prevent dataset shortcuts and drop `clean FAR@0.60` from `41.7%` to `<= 2.0%`? |
| **P3: Streaming & Distillation** | `E3-Distill-Conformer`<br>`E3-Distill-ECAPA`<br>`E3-RawBMamba` | Causal `1.0 s`/`2.0 s` streaming student (`Conformer-TCM` / `ECAPA-TDNN` / `RawBMamba`) | Distill P2 teacher hidden + soft logits on clean + telephony/noise pairs; unify `StreamPipeline` & batch DSP | ONNX FP32 -> **INT8 QAT/PTQ** (`onnxruntime` CPU/TensorRT) | Can a `<25M` param streaming student retain `<= +1.5%` EER delta vs. teacher within `<100 ms` p95? |
| **P4: Edge & Shadow Eval** | `E4-Mobile-INT8`<br>`E4-Shadow-Prod` | `<5 MB` INT8 mobile pre-filter (`Scalable-AASIST` / `MobileNetV3`) + Server P3 model | Shadow replay on recorded real VoIP/cellular call samples (`m4a`/`opus`/`wav`) | End-to-end `/analyze` + `/stream` + `DecisionFusionEngine` | Verify real-device RTF, memory `<150 MB`, and zero regression on `CallContextAnalyzer` fusion |

### 4.2 Quantitative Go/No-Go Release Gates

A candidate v2 model **cannot** replace `models/hahlou.onnx` unless **all** hard gates pass on the expanded speaker- and generator-disjoint held-out benchmark (`N >= 600`):

| Metric / Slice | v1 (`v0.2`) Baseline | P1/P2 Teacher Target (Go Gate) | P3 Distilled INT8 Production Gate |
|---|---:|---:|---:|
| **`clean` Overall EER** | 20.83% | `<= 3.0%` | **`<= 4.5%`** (ROC-AUC `>= 0.985`) |
| **`telephony_8k` (G.711/AMR-NB) EER** | 22.92% | `<= 6.0%` | **`<= 7.5%`** (FRR@0.60 `<= 10.0%`) |
| **`ogg_opus` / `aac_m4a` EER** | 18.75% (Opus) | `<= 5.0%` | **`<= 6.5%`** |
| **`noise_15db` (real + white noise) EER** | 31.25% | `<= 8.0%` | **`<= 10.0%`** (FRR@0.60 `<= 15.0%`) |
| **`delayed_3s` / Partial-Fake EER** | 29.17% | `<= 5.0%` | **`<= 6.5%`** |
| **Per-Language Max EER (`hi`, `ta`, `te`, `en-IN`)** | 37.50% (`hi`) | `<= 5.0%` clean / `<= 9.0%` tel | **`<= 6.5%` clean / `<= 10.0%` tel** (gap `<= 3%`) |
| **Unseen Generator EER (leave-one-out)** | `xtts_v2` 0.693 mean | `<= 7.0%` | **`<= 8.5%`** |
| **Calibration: Clean FAR @ `0.60` / `0.80`** | 41.7% / 4.2% | `<= 2.0%` / `<= 0.5%` | **`<= 2.5%` / `<= 0.5%`**, Brier `<= 0.06` |
| **Production Latency (`p95` 3 s clip / `RTF`)** | 135–1013 ms / 0.047 | — (teacher offline/GPU) | **`<= 100 ms` p95** (`clean` & `noisy`), **`RTF <= 0.03`** |
| **Quantization Regression (INT8 vs. FP32)** | N/A | N/A | **`<= +0.8%` absolute EER** across all slices |

**No-Go Triggers (Automatic Halt & Re-scope):**
1. **Channel Shortcut Detected:** Copy-synthesized human vs. real human EER exceeds `12%` (indicates model is still classifying corpus/mic channel rather than synthesis artifacts).
2. **Calibration Collapse:** Any condition slice exhibits `FAR > 3.0%` at `THRESH_SUS=0.60` or `FRR > 15.0%` at `15 dB` noise (blocks production rollout due to unacceptable false alerts or silent misses).
3. **Latency Budget Breach:** Server CPU/GPU `p95 > 100 ms` or streaming hop processing time exceeds `50%` of hop interval (`> 500 ms` for `1.0 s` hop) under `4` concurrent streams.
