# Hahlou

> **AI voice deepfake & scam-context shield for Hindi, Tamil, Telugu, and English.**
> Full-stack prototype combining an ONNX MobileNetV2 acoustic detector, SNR-gated robust scoring + disjoint Platt calibration, Indian code-mixed social-engineering context fusion, a **FastAPI** backend, an **Expo SDK 58** mobile app (with high-contrast Light & Dark themes), and a **Next.js 16** web dashboard.

![Python](https://img.shields.io/badge/python-3.12%20%7C%203.14-blue?logo=python&logoColor=white)
![Expo](https://img.shields.io/badge/expo-SDK%2058-000020?logo=expo)
![Next.js](https://img.shields.io/badge/next.js-16-black?logo=next.js)
![License](https://img.shields.io/badge/license-MIT-green)

---

## What Works in v1 (Honest Scope)

| Capability | Status | Details |
|---|---|---|
| **Audio clip deepfake detection** (`POST /analyze`) | Working | Accepts `WAV`, `FLAC`, `OGG`, `Opus`, `MP3` (`≥ 0.5 s`). Uses `robust_mean_logit` RMS-VAD sliding-window scoring + disjoint Platt calibration (`models/calibration.json`). |
| **Scam-context & fusion engine** (`POST /api/context/analyze`) | Working | Detects English + Hinglish / Tanglish / Tenglish OTP theft, authority impersonation, urgency, financial extortion, and remote-access tactics; fuses with acoustic risk & caller trust. |
| **Real-time browser mic streaming** (`WS /stream`) | Working | Web dashboard streams PCM via `AudioWorkletNode` over WebSocket. |
| **Expo SDK 58 Mobile App** (`mobile/`) | Working | 3-step intro & onboarding, local account profile, real native **Contacts** import (`expo-contacts`), Google Phone–style linear tabs (`Recents`, `Contacts`, `Keypad`, `Analyze`, `Settings`), live **`System / Light / Dark`** high-contrast themes, editable backend URL, and post-call report modal. |
| **Live cellular SIM call audio interception** | OS-blocked | Modern **Android & iOS block third-party apps from capturing live two-way cellular call audio**, even when set as the Default Phone App. In v1, detection activates only when you start an in-app **Protected Call** session or scan a clip. |
| **Replacing Google Phone dialer** | Phase 2 | Requires a standalone Android native build (`InCallService`, `CallScreeningService`, `ROLE_DIALER`) outside Expo Go. iOS does not allow replacing the cellular Phone app. |
| **Truecaller / Google Phone call-log import** | Restricted | Truecaller exposes no public import API. Google Phone call logs (`READ_CALL_LOG`) require a standalone Android Default Phone build. Phone contacts import directly via `expo-contacts`. |
| **M4A / AAC / WebM server decoding** | Not yet | Rejected cleanly with HTTP `415` until `ffmpeg`/decoder support is added. Live mic capture in Android Expo Go emits M4A/AAC; iOS Expo Go emits 16 kHz Linear PCM WAV via `expo-audio`. |
| **OTP verification & SMS dispatch** | Mocked | Auth, rate limiting, and resend cooldown work on `/api/otp/*`; SMS delivery is mocked and accounts in mobile v1 are stored locally via `AsyncStorage`. |

---

## Architecture

```mermaid
flowchart LR
    M["Mobile App (Expo SDK 58)"] --> API["FastAPI Backend (api/main.py)"]
    W["Web Dashboard (Next.js 16)"] --> API
    API --> IO["src/audio_io.py (PCM decode)"]
    IO --> SC["src/scoring.py (SNR-gate, bandpass, VAD windows)"]
    SC --> ONNX["models/hahlou.onnx + calibration.json"]
    API --> CTX["src/context_layer.py (Threat patterns)"]
    ONNX --> FUS["src/fusion_engine.py (Decision fusion)"]
    CTX --> FUS
    API --> DB["SQLite (default) / Postgres"]
```

---

## Benchmark Results (Held-Out Real Audio)

Evaluated on **disjoint real audio** (`N = 96`: `48` `google/fleurs` test human + `48` `vdivyasharma/IndicSynth` AI across Hindi, Tamil, and Telugu). Mode selection and 2-parameter Platt calibration (`scale=0.269406`, `bias=2.514902`) were fitted strictly on a separate `eval_audio_val/` split with **0 overlapping SHA-256 hashes** against `eval_audio/`.

| Condition | v0.1 EER (`first_3s`) | **v0.2 EER** (`robust_mean_logit`) | v0.1 → **v0.2 ROC-AUC** | v0.1 → **v0.2 F1 @0.60** | v0.1 → **v0.2 Brier** |
|---|---:|---:|---:|---:|---:|
| `clean` | 27.08% | **20.83%** | 0.7574 → **0.8481** | 0.0392 → **0.7748** | 0.4517 → **0.1982** |
| `mp3` | 25.00% | **20.83%** | 0.7852 → **0.8633** | 0.0000 → **0.7921** | 0.4741 → **0.1801** |
| `ogg_opus` (WhatsApp/VoIP) | 27.08% | **18.75%** | 0.7604 → **0.8459** | 0.0000 → **0.7778** | 0.4617 → **0.1943** |
| `telephony_8k` | 27.08% | **22.92%** | **0.8398** → 0.8242 | 0.0000 → **0.6500** | 0.4965 → **0.1840** |
| `noise_15db` | 50.00% | **31.25%** | 0.5343 → **0.7188** | 0.0000 → **0.2807** | 0.4968 → **0.2352** |
| `delayed_3s` (silent-intro test) | 49.17% | **29.17%** | 0.5074 → **0.8281** | 0.0000 → **0.7500** | 0.5000 → **0.1946** |

> **Honest limitations:** `N = 96` yields ~±9–10% 95% CIs; `xtts_v2` remains harder than `freevc24`; Hindi (`37.50%` clean EER) lags Telugu (`6.25%` clean EER); global Platt scaling raises `FAR @0.60` on clean audio (`41.7%`). See [`results.md`](results.md), [`eval_results/summary.md`](eval_results/summary.md), and [`eval_results/summary_v2.md`](eval_results/summary_v2.md) for full breakdowns.

---

## Project Structure

```text
Hahlou/
├── api/                 FastAPI server, SQLAlchemy models, Alembic migrations, OTP/user routes, tests
├── src/                 Audio decoding, features, ONNX model loader, robust scoring, calibration,
│                        context layer, fusion engine, benchmark & eval preparation scripts
├── mobile/              Expo SDK 58 (React Native 0.88) mobile app
│   ├── app/
│   │   ├── onboarding.tsx        3-step intro, local account, native contacts import
│   │   ├── call-detail.tsx       Post-call & scan report modal (score, transcript, audio ref)
│   │   └── (tabs)/               Recents, Contacts, Keypad, Analyze, Settings (+ hidden Monitor)
│   ├── components/      Shared editorial header, flat waveform, themed primitives
│   ├── context/         AsyncStorage-backed theme, account, trusted contacts, call reports, server URL
│   ├── constants/       High-contrast Light & Dark design tokens
│   └── services/        API client & SDK 58 expo-contacts wrapper
├── frontend/            Next.js 16 web dashboard (Live Detector, Telephony, Audit Logs, Telemetry)
├── models/              hahlou.onnx + calibration.json
├── eval_results/        Evaluation summaries & validation mode-selection report
└── results.md           Compact benchmark table & caveats
```

---

## Quick Start

> **Windows tip:** Keep the repository **outside OneDrive** (e.g., `C:\dev\Hahlou`). OneDrive Files On-Demand causes severe stalls across `node_modules/` and `venv/`.

### 1. Backend API (FastAPI)

```powershell
# From repo root
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
```

*(Note: CI runs on Python `3.12` with `numpy<2.0` for `librosa 0.10.x`. On Python `3.14`, use `librosa>=1.0` with `numpy>=2.0`.)*

Start the server on your LAN so physical phones can reach it:

```powershell
.\venv\Scripts\uvicorn.exe api.main:app --host 0.0.0.0 --port 8000
```

Verify: `http://127.0.0.1:8000/api/health` (`model_loaded: true`).

### 2. Mobile App (Expo Go — SDK 58)

Create `mobile/.env` pointing to your PC's Wi-Fi IP:

```env
EXPO_PUBLIC_API_URL=http://<YOUR_LAN_IP>:8000
EXPO_PUBLIC_API_KEY=dev-key-change-me
```

*(You can also edit the backend URL directly inside the app under **Settings → Backend server**.)*

```powershell
cd mobile
npm install
npx expo start --lan --port 8081
```

Open `exp://<YOUR_LAN_IP>:8081` in **Expo Go (SDK 58)** on the same Wi-Fi network.

### 3. Web Dashboard (Optional — Next.js 16)

Copy `.env.example` / configure `frontend/.env.local`:

```env
NEXT_PUBLIC_API_BASE=http://127.0.0.1:8000
NEXT_PUBLIC_API_KEY=dev-key-change-me
```

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`.

---

## Verification & Reproducibility

```powershell
# Backend & core checks
.\venv\Scripts\python.exe -m pytest src api -q
.\venv\Scripts\python.exe -m flake8 src api
.\venv\Scripts\python.exe -m mypy

# Mobile & web TypeScript checks
cd mobile; npx expo install --check; npx tsc --noEmit
cd ..\frontend; npx tsc --noEmit
```

Reproduce the disjoint evaluation and calibration artifacts:

```powershell
.\venv\Scripts\python.exe -m src.prepare_eval --per-lang 16 --run-benchmark
.\venv\Scripts\python.exe -m src.calibrate_model --per-lang 16 --out eval_audio_val --save models/calibration.json --include-stress
.\venv\Scripts\python.exe -m src.benchmark --manifest eval_audio\manifest.csv --codecs clean,mp3,ogg_opus,ogg_vorbis --mode robust_mean_logit --calibration models\calibration.json --model models\hahlou.onnx --output-json eval_results\v2_clean_codec.json --output-md eval_results\v2_clean_codec.md
```

---

## Roadmap (Phase 2)

1. **Android Default Dialer module** (`modules/hahlou-telecom/` via Expo Dev Build): `ROLE_DIALER`, `InCallService`, `CallScreeningService`, and `TelecomManager.placeCall()`.
2. **Real live call audio pipeline**: Either conditional call forwarding to a cloud telephony relay (Twilio / Exotel / Plivo / SIP → `/stream`, works on Android & iOS) or in-app VoIP (WebRTC / LiveKit) paired with lightweight streaming STT (`sherpa-onnx` INT8).
3. **Production auth & backend**: Real OTP/JWT auth, Postgres deployment, server-side `M4A`/`AAC` decoding, and encrypted recording storage with explicit consent controls.
4. **Model v0.3**: Expand held-out evaluation (`--per-lang 32+` plus in-the-wild recordings) and retrain targeting `xtts_v2` and Hindi performance.

---

## Security & License

- **Security:** See [SECURITY.md](SECURITY.md)
- **License:** MIT — see [LICENSE](LICENSE)
