# Hahlou

AI voice deepfake and scam-context detection for **Hindi, Tamil, Telugu, and English** — built with FastAPI, ONNX Runtime, Expo SDK 58, and Next.js 16.

![Python](https://img.shields.io/badge/python-3.12%20%7C%203.14-blue)
![Expo](https://img.shields.io/badge/expo-SDK%2058-000020)
![Next.js](https://img.shields.io/badge/next.js-16-black)
![License](https://img.shields.io/badge/license-MIT-green)

## Overview

- **Acoustic detection (`POST /analyze`):** MobileNetV2 ONNX (`models/hahlou.onnx`) with SNR-gated bandpass/spectral denoising, RMS-VAD sliding-window log-odds pooling, and disjoint Platt calibration (`models/calibration.json`). Accepts `WAV`, `FLAC`, `OGG`, `Opus`, `MP3` (`≥ 0.5 s`).
- **Context & fusion (`POST /api/context/analyze`):** Detects English and Indian code-mixed (Hinglish, Tanglish, Tenglish) OTP theft, impersonation, urgency, and remote-access cues; fuses with voice risk and caller trust.
- **Clients:**
  - **Mobile (`mobile/`):** Expo SDK 58 app with onboarding, native Contacts import, `Recents`, `Contacts`, `Keypad`, `Analyze`, `Settings`, post-call reports, and Light/Dark themes.
  - **Web (`frontend/`):** Next.js 16 dashboard with live `AudioWorkletNode` WebSocket streaming (`/stream`).

> **Scope note:** Android and iOS block third-party apps from capturing live cellular SIM audio (even as Default Phone App). Live detection activates inside in-app **Protected Call** sessions or on uploaded clips. OTP SMS delivery is mocked in v1, mobile accounts are local (`AsyncStorage`), and `M4A`/`AAC` decoding is not yet enabled on the server.

## Benchmarks

Held-out real audio (`N = 96`: `48` `google/fleurs` test human + `48` `vdivyasharma/IndicSynth` AI across `hi`, `ta`, `te`). Mode selection and Platt scaling (`scale=0.269406`, `bias=2.514902`) were fitted on a strictly disjoint `eval_audio_val/` split (**0 overlapping SHA-256 hashes**).

| Condition | v0.1 EER (`first_3s`) | **v0.2 EER** (`robust_mean_logit`) | v0.1 → **v0.2 AUC** | v0.1 → **v0.2 F1 @0.60** |
|---|---:|---:|---:|---:|
| `clean` | 27.08% | **20.83%** | 0.7574 → **0.8481** | 0.0392 → **0.7748** |
| `mp3` | 25.00% | **20.83%** | 0.7852 → **0.8633** | 0.0000 → **0.7921** |
| `ogg_opus` | 27.08% | **18.75%** | 0.7604 → **0.8459** | 0.0000 → **0.7778** |
| `telephony_8k` | 27.08% | **22.92%** | **0.8398** → 0.8242 | 0.0000 → **0.6500** |
| `noise_15db` | 50.00% | **31.25%** | 0.5343 → **0.7188** | 0.0000 → **0.2807** |
| `delayed_3s` | 49.17% | **29.17%** | 0.5074 → **0.8281** | 0.0000 → **0.7500** |

See [`results.md`](results.md) and [`eval_results/summary_v2.md`](eval_results/summary_v2.md) for per-language breakdowns, CIs, and limitations (`xtts_v2` and Hindi lag behind `freevc24` and Telugu; `N = 96`).

## Installation

> Keep the repo **outside OneDrive** on Windows (e.g., `C:\dev\Hahlou`) to avoid Files On-Demand stalls in `node_modules/` and `venv/`.

### Backend (FastAPI)

```powershell
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
.\venv\Scripts\uvicorn.exe api.main:app --host 0.0.0.0 --port 8000
```

*Python `3.12` uses `numpy<2.0` (`librosa 0.10.x`); Python `3.14` requires `librosa>=1.0` with `numpy>=2.0`.*  
Health check: `http://127.0.0.1:8000/api/health`

### Mobile (Expo Go — SDK 58)

```env
# mobile/.env
EXPO_PUBLIC_API_URL=http://<YOUR_LAN_IP>:8000
EXPO_PUBLIC_API_KEY=dev-key-change-me
```

```powershell
cd mobile
npm install
npx expo start --lan --port 8081
```

Open `exp://<YOUR_LAN_IP>:8081` in **Expo Go (SDK 58)**. The backend URL can also be updated in **Settings → Backend server**.

### Web Dashboard (optional)

```env
# frontend/.env.local
NEXT_PUBLIC_API_BASE=http://127.0.0.1:8000
NEXT_PUBLIC_API_KEY=dev-key-change-me
```

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`.

## Checks & Reproducibility

```powershell
.\venv\Scripts\python.exe -m pytest src api -q
.\venv\Scripts\python.exe -m flake8 src api
.\venv\Scripts\python.exe -m mypy
cd mobile; npx expo install --check; npx tsc --noEmit
cd ..\frontend; npx tsc --noEmit
```

Regenerate held-out audio, calibration, and v0.2 reports:

```powershell
.\venv\Scripts\python.exe -m src.prepare_eval --per-lang 16 --run-benchmark
.\venv\Scripts\python.exe -m src.calibrate_model --per-lang 16 --out eval_audio_val --save models/calibration.json --include-stress
.\venv\Scripts\python.exe -m src.benchmark --manifest eval_audio\manifest.csv --codecs clean,mp3,ogg_opus,ogg_vorbis --mode robust_mean_logit --calibration models\calibration.json --model models\hahlou.onnx --output-json eval_results\v2_clean_codec.json --output-md eval_results\v2_clean_codec.md
```

## Layout

```text
api/            FastAPI routes, ORM models, migrations, security tests
src/            Audio I/O, ONNX inference, robust scoring, calibration, context/fusion, eval
mobile/         Expo SDK 58 app (onboarding, Recents, Contacts, Keypad, Analyze, Settings)
frontend/       Next.js 16 web dashboard
models/         hahlou.onnx + calibration.json
eval_results/   Evaluation reports & validation selection JSON
```

## License

MIT — see [LICENSE](LICENSE) and [SECURITY.md](SECURITY.md).
