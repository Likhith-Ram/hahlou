# R4: Native Call Screening Review & Local Automated Test Report

**Branch**: `feat/hahlou-v2` (HEAD `b7378442b9fb664dd9c2b807bc1570a2c2097de8`, tag `v1.0.0`)
**Workspace**: `c:\dev\Hahlou` (strictly read-only; zero files modified)
**Reviewer Role**: Native Call-Screening Reviewer & Tester (Milestone R4)

---

## 1. Executive Summary

Hahlou currently has **no native OS call-screening, call-directory, or live cellular-call interception implementation** on either Android or iOS. The mobile app (`mobile/`) is an Expo SDK 58 managed workflow with no `mobile/android/` or `mobile/ios/` native directories and no telephony Expo config plugins (`mobile/app.json`, `mobile/package.json`).

Instead, the repository implements:
1. **Manual foreground 15-second call check** (`mobile/app/(tabs)/monitor.tsx`) using `expo-audio` (`useAudioRecorder`) on iOS (3-second `.wav` chunks posted to `POST /analyze`) and manual caller-phrase text entry (`POST /api/context/analyze`) on Android/Web.
2. **Standard OS dialer handoffs** (`Linking.openURL('tel:...')`) in `Recents` (`mobile/app/(tabs)/index.tsx`), `Contacts` (`mobile/app/(tabs)/contacts.tsx`), and `Keypad` (`mobile/app/(tabs)/keypad.tsx`), which hand calls off to the device dialer with no screening.
3. **Local contact directory & allowlist** (`mobile/services/contacts.ts` via `expo-contacts`, `mobile/context/AppContext.tsx` `trustedPhones` in `AsyncStorage`).
4. **Backend audio, streaming, context, and fusion engines** (`api/main.py`, `src/pipeline.py`, `src/risk_engine.py`, `src/context_layer.py`, `src/fusion_engine.py`, `src/scoring.py`) plus unused ORM scaffolding for `TelephonySession` and `AuditEvent` (`api/models/models.py`).
5. **Static web simulator** (`frontend/src/components/CallSimulator.tsx`) with hardcoded UI states and no live backend connection.

All local automated checks executed directly against the repository passed (`172 passed` across `src` and `api`, `0` `flake8` issues, `0` `mypy` issues across 24 source files, `tsc --noEmit` exit `0`, `npx expo install --check` exit `0`), and `git status` / `git diff --stat` confirm all uncommitted `mobile/` files remain bit-for-bit untouched.

---

## 2. Repository Inventory: Mechanisms Present vs. Absent

### 2.1 Mobile Configuration & Native Surface (`mobile/`)

| File Path | Role / Mechanism Present | Native Call-Screening Status |
|---|---|---|
| `mobile/app.json` | Expo SDK 58 config (`name: "Hahlou"`, `scheme: "hahlou"`, `android.permissions: ["RECORD_AUDIO"]`, `ios.infoPlist.NSMicrophoneUsageDescription`, plugins `expo-router`, `expo-splash-screen`, `expo-audio`). | **Absent**: No Android `CallScreeningService`, `InCallService`, `ConnectionService`, `READ_CALL_LOG`, `READ_PHONE_STATE`, `ANSWER_PHONE_CALLS`, or `ROLE_CALL_SCREENING`; no iOS `CallKit`, `CXCallDirectoryProvider`, or `IdentityLookup` entitlements/plugins. |
| `mobile/package.json` | Expo SDK 58 (`expo ~58.1.5`, `expo-audio ~58.0.12`, `expo-contacts ~58.0.12`, `expo-document-picker ~58.0.5`, `expo-linking ~58.0.18`, `react-native 0.88.2`, `react-native-svg 15.16.0`). | **Absent**: No native call-screening bridges (e.g., `react-native-callkeep` or custom JSI/TurboModule), no `onnxruntime-react-native`, no WebRTC/SIP client SDK. |
| `mobile/android/`, `mobile/ios/` | Checked via `Get-ChildItem -Path mobile/android, mobile/ios` -> **0 directories**. | **Absent**: No prebuild native Android/iOS projects exist in the repo. |
| `mobile/app/(tabs)/_layout.tsx` | 5 visible tabs (`index` Recents, `contacts` Contacts, `keypad` Keypad, `analyze` Check, `settings` Settings); `monitor` hidden (`href: null, tabBarStyle: { display: 'none' }`), `history` hidden (`href: null`). | `monitor` is hidden from primary navigation and not reachable from `Recents` or `Keypad`. |
| `mobile/app/(tabs)/monitor.tsx` | Foreground 15-second "Protected call check" (`CHECK_WINDOW_SEC = 15`, `CHUNK_DURATION_MS = 3000`). On iOS, loops `useAudioRecorder` to capture 3s `.wav` (`IOSOutputFormat.LINEARPCM`, 16 kHz mono) and uploads to `POST /analyze`. On Android/Web, skips audio capture and offers manual phrase input -> `POST /api/context/analyze`. | **Foreground-only simulation**: Does not intercept cellular calls, does not capture SIM uplink/downlink audio, and does not connect to `WS /stream`. |
| `mobile/app/(tabs)/contacts.tsx` | Loads device contacts (`fetchDeviceContacts`), filters `All`/`Trusted`, toggles local `trustedPhones` (`toggleTrustedPhone`), row press opens `/(tabs)/monitor`, phone icon calls `Linking.openURL('tel:' + item.phone)`. | `tel:` bypasses screening entirely; row tap opens `monitor.tsx` without placing an actual call. |
| `mobile/app/(tabs)/keypad.tsx` | Numeric dialer (`*`, `0`/`+`, `#`), live local contact match pill via `normalizePhone`, green Call button triggers `Linking.openURL('tel:' + clean)`. | **No screening hook**: No pre-call check or `CallScreeningService` handoff; hands directly to OS dialer. |
| `mobile/app/(tabs)/index.tsx` | `RecentsScreen` merging local `callSessions` and backend `getHistory(50, 0)`, search bar, `All`/`Calls`/`Scans`/`Flagged` filters, `tel:` action button on call rows, row press opens `/call-detail`. | Read-only log & OS `tel:` handoff; cannot log OS cellular calls not initiated through `monitor.tsx`. |
| `mobile/app/(tabs)/analyze.tsx` | Offline voice-note check (`expo-document-picker` -> `POST /analyze`), client-side `.m4a`/`.aac`/`.webm` rejection, local `Alert`s for "Flag & block" / "Warn trusted contact", demo "Secondary OTP check" (`sendCallerOtp` -> `POST /api/otp/send`). | Offline clip checker only; "Flag & block" does not write to any OS blocklist (`CallScreeningService` / `CXCallDirectoryProvider`). |
| `mobile/app/call-detail.tsx` | Post-call & scan detail modal reading `LocalCallSession` from `AppContext` or route params (`title`, `subtitle`, `score`, `tier`, `verdict`, `timestamp`). | Displays local transcript, last chunk `audioUri`, and guidance; notes `"Live speech-to-text connects in Phase 2"`. |
| `mobile/services/contacts.ts` | `fetchDeviceContacts(requestIfNeeded)` wrapping `expo-contacts` `Contact.getAllDetails` (`limit: 500`, `GIVEN_NAME`, `FAMILY_NAME`, `PHONES`). | Reads local phonebook only; no `CallLog` access and no caller-ID sync to backend. |
| `mobile/services/api.ts` | REST client for `POST /analyze` (`detectAudio`), `POST /api/context/analyze` (`analyzeContext`), `POST /api/otp/send` (`sendCallerOtp`), `GET /api/history`, `DELETE /api/history`, `GET /api/stats`, `GET /api/health`. | **No WebSocket `/stream` client** implemented in `mobile/services/api.ts`. Auth uses static `X-API-Key` (`EXPO_PUBLIC_API_KEY`, fallback `'dev-key-change-me'` in `__DEV__`). |
| `mobile/context/AppContext.tsx` | `AsyncStorage` (`hahlou.appState.v1`) persisting `themeMode`, `hasSeenOnboarding`, `user`, `trustedPhones`, `callSessions` (capped at 100), `backendUrlOverride`. | `trustedPhones` is purely local; never synced to backend `/api/users/{user_id}/contacts` or sent in inference requests. |

### 2.2 Backend, ML Pipeline & Web Simulator (`src/`, `api/`, `frontend/`)

| File Path | Role / Mechanism Present | Notes / Gaps |
|---|---|---|
| `src/pipeline.py` | `StreamPipeline` with doubling `float32` PCM buffer (`_read_pos`/`_write_pos`), 3.0s window / 1.0s hop (`48_000` / `16_000` samples @ 16 kHz), RMS VAD gate (`VAD_RMS_THRESHOLD = 0.005`), `preprocess_audio_array`, `run_inference`, `classify`. | Does not run `adaptive_denoise` or `PlattCalibrator` internally. |
| `src/scoring.py` | `score_audio_robust` (`robust_median_logit`, `robust_mean_logit`, `dual_view_logit`), `estimate_snr_db`, `adaptive_denoise` (`spectral_gate` + `speech_core_bandpass` when SNR < 18.0 dB), `PlattCalibrator`. | Used by batch `POST /analyze`, not by `StreamPipeline`. |
| `src/risk_engine.py` | `RiskEngine` stateful hysteresis (`GREEN`, `AMBER` at `>= 0.5055` for 2 consecutive windows, `RED` at `> 0.80` for 3 consecutive windows, `deque(maxlen=5)`). | Used only in `WS /stream`; unused by `POST /analyze` and `monitor.tsx`. |
| `src/context_layer.py` | `CallContextAnalyzer` & `CallContextTracker` with 6 regex `ThreatPattern`s (English + Hinglish/Tanglish/Tenglish) and 4 `_SYNERGY_RULES`. | `ThreatCategory.SUSPICIOUS_LINKS` enum declared (line 25) with no pattern in `THREAT_PATTERNS`. |
| `src/fusion_engine.py` | `DecisionFusionEngine.fuse(prob_ai, context, is_silence, caller_is_trusted)` producing `FusedAssessment` (`MONITOR` / `CHALLENGE` / `INTERVENE`, `evidence_chips`, `user_guidance`). | `caller_is_trusted` is never supplied by any API endpoint in `api/main.py` or `mobile/services/api.ts`. |
| `api/main.py` | `POST /analyze`, `POST /api/context/analyze`, `WS /stream` (first-text-message API-key auth, 1 MB binary / 16 KB text cap, `StreamPipeline` + `PlattCalibrator` + `RiskEngine` + `CallContextTracker` + `DecisionFusionEngine`), history/stats/health. | Rejects `.m4a`, `.aac`, `.webm`, `.weba` with `415`. Rate limiter (`30 req / 60s`) applied only to `/analyze` by `request.client.host`. |
| `api/models/models.py` | SQLAlchemy ORM models: `User`, `TrustedContact`, `TelephonySession` (`SessionStatus`), `AudioScan` (`Verdict`), `AuditEvent` (`ActionTriggered`). | `TelephonySession` and `AuditEvent` have migrations (`api/alembic/versions/e828a0f0f6cc_initial_migration.py`) but **zero** repositories or API routes. |
| `frontend/src/components/CallSimulator.tsx` | Next.js mock call UI (`activeCall: null | 'genuine' | 'scam'`) with hardcoded `RiskGauge` scores (`92` / `12`). | Purely visual mock; no WebSocket `/stream` or API calls. |

---

## 3. Concrete Bugs & Implementation Gaps

1. **Zero Native Telephony / OS Call-Screening Hooks (`mobile/app.json`, `mobile/package.json`)**
   - Neither `mobile/android/` nor `mobile/ios/` exists.
   - Placing or receiving a cellular call via `tel:` (`index.tsx`, `contacts.tsx`, `keypad.tsx`) hands control to the native OS dialer, which runs with **zero** Hahlou screening (`CallScreeningService` / `InCallService` on Android; `CXCallDirectoryProvider` / `IdentityLookup` on iOS).
   - No real-time speech-to-text (STT) pipeline exists on mobile or backend to feed `CallContextAnalyzer` during calls; `monitor.tsx` relies on the user manually typing what the caller is saying.

2. **Android & Web Audio Capture Completely Disabled in `monitor.tsx` + Server `415` Mismatch**
   - In `mobile/app/(tabs)/monitor.tsx` (`WAV_RECORDING_OPTIONS`, lines 41–64), Android is configured to record `.m4a` (`outputFormat: 'mpeg4'`, `audioEncoder: 'aac'`), and Web uses `audio/webm`.
   - Both `api/main.py` (`POST /analyze`, lines 397–405) and `src/audio_io.py` (line 65) explicitly reject `.m4a`, `.aac`, `.webm`, and `.weba` with HTTP `415 Unsupported Media Type` due to lack of `ffmpeg`/AAC decoding.
   - Instead of recording WAV/PCM on Android or adding server-side AAC/WebM decoding, `monitor.tsx` `startCallSession()` (lines 318–323) exits early on `Platform.OS === 'android' || Platform.OS === 'web'`, silently disabling all acoustic deepfake detection on Android and Web.

3. **iOS `recordLoop` Drops Audio Between 3s Chunks & Bypasses Streaming Pipeline (`monitor.tsx`, `api/main.py`)**
   - On iOS, `monitor.tsx` `recordLoop()` (lines 242–288) runs `prepareToRecordAsync()` -> `record()` -> `setTimeout(3000)` -> `stop()` in a sequential `while` loop, uploading discrete 3s `.wav` files via HTTP `POST /analyze` instead of streaming 16 kHz `float32` PCM frames to `WS /stream`.
   - Consequences:
     - Audio occurring during `recorder.stop()`, file finalization, HTTP upload, and `prepareToRecordAsync()` is lost between chunks.
     - No overlapping 1.0s sliding-window hops (`StreamPipeline` uses 3.0s window / 1.0s hop).
     - `RiskEngine` sustained-escalation hysteresis (`AMBER` >= 2 windows, `RED` > 0.80 for 3 windows) is bypassed; each 3s HTTP response overwrites `latestScore` and `latestAssessment`.
     - `CallContextTracker` multi-turn accumulation across the call is bypassed (`monitor.tsx` passes the full `TextInput` string statelessly to `POST /analyze` or `POST /api/context/analyze`).

4. **15-Second Check Window Never Auto-Stops (`monitor.tsx`)**
   - `monitor.tsx` sets `CHECK_WINDOW_SEC = 15` and displays `"Checks the first 15 seconds automatically"`, but `timerRef = setInterval(...)` (lines 303–305) increments `elapsedSec` indefinitely with no check to stop `recordLoop()` or complete the session at `elapsedSec === 15`. Recording and `/analyze` polling continue indefinitely until the user manually taps `End call` / `End & report` or navigates away.

5. **WebSocket `/stream` Returns Uncalibrated `verdict` / `risk_band` Alongside Calibrated `prob_ai` (`api/main.py`, `src/pipeline.py`)**
   - In `src/pipeline.py` (`StreamPipeline._process_window`, lines 257–269), `classify(prob_ai)` computes `verdict`, `risk_band`, and `risk_css` from the **uncalibrated** model probability `raw_prob` (and without `adaptive_denoise` from `src/scoring.py`).
   - In `api/main.py` (`/stream`, lines 800–817), `cal.apply(raw_prob)` computes the calibrated `latest_prob_ai`, feeds `latest_prob_ai` into `engine.ingest(...)` and `fusion.fuse(...)`, and sends `"prob_ai": latest_prob_ai` — **but** sends `"verdict": r.verdict`, `"risk_band": r.risk_band`, and `"risk_css": r.risk_css` from the uncalibrated `WindowResult` `r`. Clients reading `verdict` vs. `prob_ai` on `/stream` receive contradictory results whenever `models/calibration.json` (`scale=0.269406, bias=2.514902`) shifts the probability across thresholds.
   - Additionally, `StreamPipeline` does not invoke `adaptive_denoise` (`src/scoring.py`), whereas batch `POST /analyze` (`score_audio_robust`) applies SNR-gated spectral gating + 80–4000 Hz bandpass when SNR < 18 dB.

6. **`trustedPhones` Allowlist Disconnected from Backend Fusion (`AppContext.tsx`, `api.ts`, `api/main.py`, `src/fusion_engine.py`)**
   - `DecisionFusionEngine.fuse()` (`src/fusion_engine.py`, lines 96, 134–143) supports `caller_is_trusted: Optional[bool]` (`+0.08` risk for unknown callers; `* 0.85` attenuation for trusted contacts; `"Trusted Contact"` / `"Unknown Caller"` evidence chips).
   - However, `api/main.py` (`/analyze`, `/api/context/analyze`, `/stream`) and `mobile/services/api.ts` (`detectAudio`, `analyzeContext`) never accept or forward `caller_is_trusted` or `caller_phone`, and `AppContext.trustedPhones` is never synced to `/api/users/{user_id}/contacts`.
   - Furthermore, `normalizePhone` (`mobile/context/AppContext.tsx` line 59: `raw.replace(/[^\d+]/g, '').replace(/^\+?91(?=\d{10}$)/, '')`) only strips Indian `+91` prefixes and fails to normalize `0`-prefixed domestic trunk numbers or non-Indian country codes.

7. **`TelephonySession` and `AuditEvent` Unimplemented at Runtime (`api/models/models.py`, `api/main.py`)**
   - `TelephonySession` (`SessionStatus`) and `AuditEvent` (`ActionTriggered`) exist in `api/models/models.py` and in Alembic migration `e828a0f0f6cc`, and `AudioScan.session_id` references `telephony_sessions.id`.
   - In practice, `ScanRepository.create_scan` is always called with `session_id=None` in `api/main.py` (line 461), `/stream` persists nothing at all, and there are no endpoints or repositories for `TelephonySession` or `AuditEvent`.

8. **Dead `SUSPICIOUS_LINKS` Category & Missing Chip Label (`src/context_layer.py`, `src/fusion_engine.py`)**
   - `ThreatCategory.SUSPICIOUS_LINKS` (`src/context_layer.py` line 25) has no matching `ThreatPattern` in `THREAT_PATTERNS` (lines 38–126), so URL/phishing links in transcripts are never detected.
   - `_CATEGORY_CHIP_LABELS` (`src/fusion_engine.py` lines 48–54) omits `EMERGENCY_IMPERSONATION` and `SUSPICIOUS_LINKS`, falling back to raw title-casing (`"Emergency Impersonation"`).

9. **UI/Contract Inconsistencies Across Screening Flows**
   - **Reachability**: `monitor.tsx` is only linked from `contacts.tsx` row taps; `keypad.tsx` and `index.tsx` have no way to start a protected call check.
   - **Threshold mismatch**: `monitor.tsx` triggers `isFlaggedAi` at `latestScore >= 75` or `latestProbAi >= 0.65` (line 182), while `call-detail.tsx` fallback tiering uses `score >= 80` for `INTERVENE` (line 45).
   - **Schema drift**: `api/schemas.py` defines `DetectionResult.probability` and `HistoryEntry.id: int`, whereas `api/main.py` returns `prob_ai` on `/analyze` and UUID `str` IDs on `/api/history`.
   - **Docstring vs. threshold mismatch in `RiskEngine` (`src/risk_engine.py`)**: Docstring states `Amber` in `[0.50, 0.75]` and `Red` `> 0.75`, whereas code uses `_AMBER_THRESHOLD = config.EER_THRESHOLD` (`0.5055`) and `_RED_THRESHOLD = config.THRESH_HIGH` (`0.80`).

---

## 4. Local Automated Test Execution (Verbatim Results)

All commands were executed directly in `c:\dev\Hahlou` (and `c:\dev\Hahlou\mobile` for TypeScript/Expo checks) on `feat/hahlou-v2`. Note that `setup.cfg` sets `testpaths = src`, so `src api` must be passed explicitly to include `api/test_main.py`.

### 4.1 Summary Table

| # | Scope | Command Executed | Exit Code | Outcome / Counts |
|---|---|---|---|---|
| 1 | Streaming pipeline & audio preprocessing | `.\venv\Scripts\python.exe -m pytest src/test_pipeline.py -v` | `0` | `50 passed in 4.11s` |
| 2 | Stateful hysteresis risk engine | `.\venv\Scripts\python.exe -m pytest src/test_risk_engine.py -v` | `0` | `32 passed in 2.43s` |
| 3 | Context threat intelligence, fusion & VAD gate | `.\venv\Scripts\python.exe -m pytest src/test_context_layer.py -v` | `0` | `9 passed in 0.22s` |
| 4 | SNR-gated denoise, log-odds pooling & Platt calibration | `.\venv\Scripts\python.exe -m pytest src/test_scoring.py -v` | `0` | `6 passed in 2.45s` |
| 5 | FastAPI endpoints (`/analyze`, `/api/context/analyze`, `/api/otp/*`, `WS /stream`) | `.\venv\Scripts\python.exe -m pytest api/test_main.py -v` | `0` | `20 passed in 7.26s` |
| 6 | Full Python unit + API integration suite | `.\venv\Scripts\python.exe -m pytest src api -v` | `0` | `172 passed in 8.06s` |
| 7 | Python lint (`flake8`) | `.\venv\Scripts\python.exe -m flake8 src api` | `0` | `0 issues (`FLAKE8_EXIT=0`)` |
| 8 | Python static typecheck (`mypy`) | `.\venv\Scripts\python.exe -m mypy src` | `0` | `Success: no issues found in 24 source files` (`MYPY_EXIT=0`) |
| 9 | Mobile TypeScript check (`mobile/`) | `npx tsc --noEmit` | `0` | `0 errors (`TSC_EXIT=0`)` |
| 10 | Mobile Expo SDK 58 dependency check (`mobile/`) | `npx expo install --check` | `0` | `Dependencies are up to date` (`EXPO_EXIT=0`) |

### 4.2 Verbatim Command Outputs

#### Command 1 — `.\venv\Scripts\python.exe -m pytest src/test_pipeline.py -v` (Exit code: `0`)
```text
============================= test session starts =============================
platform win32 -- Python 3.14.5, pytest-9.2.0, pluggy-1.7.0 -- C:\dev\Hahlou\venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\dev\Hahlou
configfile: setup.cfg
plugins: anyio-4.16.0, huggingface_hub-2.8.0, platformdirs-4.16.0, cov-7.1.0
collecting ... collected 50 items

src/test_pipeline.py::TestDecodeAudioBytes::test_correct_length PASSED   [  2%]
src/test_pipeline.py::TestDecodeAudioBytes::test_invalid_bytes_raises_runtime_error PASSED [  4%]
src/test_pipeline.py::TestDecodeAudioBytes::test_returns_float32 PASSED  [  6%]
src/test_pipeline.py::TestDecodeAudioBytes::test_values_in_minus_one_to_one PASSED [  8%]
src/test_pipeline.py::TestPreprocessAudio::test_duration_returned_for_exact_clip PASSED [ 10%]
src/test_pipeline.py::TestPreprocessAudio::test_duration_returned_for_short_clip PASSED [ 12%]
src/test_pipeline.py::TestPreprocessAudio::test_exactly_min_duration_accepted PASSED [ 14%]
src/test_pipeline.py::TestPreprocessAudio::test_long_clip_trimmed_to_same_time_steps_as_reference PASSED [ 16%]
src/test_pipeline.py::TestPreprocessAudio::test_mel_norm_in_zero_to_one PASSED [ 18%]
src/test_pipeline.py::TestPreprocessAudio::test_mel_norm_is_2d_with_n_mels_rows PASSED [ 20%]
src/test_pipeline.py::TestPreprocessAudio::test_mel_tensor_dtype_float32 PASSED [ 22%]
src/test_pipeline.py::TestPreprocessAudio::test_mel_tensor_in_zero_to_one PASSED [ 24%]
src/test_pipeline.py::TestPreprocessAudio::test_mel_tensor_is_4d_batch_one PASSED [ 26%]
src/test_pipeline.py::TestPreprocessAudio::test_pipeline_is_deterministic PASSED [ 28%]
src/test_pipeline.py::TestPreprocessAudio::test_short_clip_padded_to_same_time_steps_as_reference PASSED [ 30%]
src/test_pipeline.py::TestPreprocessAudio::test_silent_clip_produces_no_nans PASSED [ 32%]
src/test_pipeline.py::TestPreprocessAudio::test_too_short_raises_value_error PASSED [ 34%]
src/test_pipeline.py::TestRunInference::test_flat_output_shape_handled PASSED [ 36%]
src/test_pipeline.py::TestRunInference::test_mock_model_output_forwarded PASSED [ 38%]
src/test_pipeline.py::TestRunInference::test_no_model_returns_float_in_unit_interval PASSED [ 40%]
src/test_pipeline.py::TestRunInference::test_output_clamped_above_one PASSED [ 42%]
src/test_pipeline.py::TestRunInference::test_output_clamped_below_zero PASSED [ 44%]
src/test_pipeline.py::TestClassify::test_all_four_css_classes_reachable PASSED [ 46%]
src/test_pipeline.py::TestClassify::test_high_risk_at_080 PASSED         [ 48%]
src/test_pipeline.py::TestClassify::test_high_risk_at_099 PASSED         [ 50%]
src/test_pipeline.py::TestClassify::test_low_risk_at_020 PASSED          [ 52%]
src/test_pipeline.py::TestClassify::test_one_probability PASSED          [ 54%]
src/test_pipeline.py::TestClassify::test_returns_three_values PASSED     [ 56%]
src/test_pipeline.py::TestClassify::test_suspicious_at_060 PASSED        [ 58%]
src/test_pipeline.py::TestClassify::test_suspicious_at_079 PASSED        [ 60%]
src/test_pipeline.py::TestClassify::test_uncertain_at_040 PASSED         [ 62%]
src/test_pipeline.py::TestClassify::test_uncertain_at_059 PASSED         [ 64%]
src/test_pipeline.py::TestClassify::test_uncertain_verdict_does_not_contain_ai_generated PASSED [ 66%]
src/test_pipeline.py::TestClassify::test_zero_probability PASSED         [ 68%]
src/test_pipeline.py::TestEndToEnd::test_ai_verdict_high_risk PASSED     [ 70%]
src/test_pipeline.py::TestEndToEnd::test_human_verdict_low_risk PASSED   [ 72%]
src/test_pipeline.py::TestStreamPipeline::test_10s_in_half_second_chunks PASSED [ 74%]
src/test_pipeline.py::TestStreamPipeline::test_exactly_one_window PASSED [ 76%]
src/test_pipeline.py::TestStreamPipeline::test_less_than_one_window_produces_no_results PASSED [ 78%]
src/test_pipeline.py::TestStreamPipeline::test_mock_prob_forwarded PASSED [ 80%]
src/test_pipeline.py::TestStreamPipeline::test_multiple_writes_accumulate PASSED [ 82%]
src/test_pipeline.py::TestStreamPipeline::test_no_session_runs_fallback PASSED [ 84%]
src/test_pipeline.py::TestStreamPipeline::test_reset_clears_state PASSED [ 86%]
src/test_pipeline.py::TestStreamPipeline::test_result_fields_populated PASSED [ 88%]
src/test_pipeline.py::TestStreamPipeline::test_total_windows_property PASSED [ 90%]
src/test_pipeline.py::TestStreamPipeline::test_window_indices_sequential PASSED [ 92%]
src/test_pipeline.py::TestPreprocessAudioArray::test_duration_correct PASSED [ 94%]
src/test_pipeline.py::TestPreprocessAudioArray::test_matches_batch_path_for_3s PASSED [ 96%]
src/test_pipeline.py::TestPreprocessAudioArray::test_output_shapes PASSED [ 98%]
src/test_pipeline.py::TestPreprocessAudioArray::test_silent_input_no_nans PASSED [100%]

============================= 50 passed in 4.11s ==============================
```

#### Command 2 — `.\venv\Scripts\python.exe -m pytest src/test_risk_engine.py -v` (Exit code: `0`)
```text
============================= test session starts =============================
platform win32 -- Python 3.14.5, pytest-9.2.0, pluggy-1.7.0 -- C:\dev\Hahlou\venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\dev\Hahlou
configfile: setup.cfg
plugins: anyio-4.16.0, huggingface_hub-2.8.0, platformdirs-4.16.0, cov-7.1.0
collecting ... collected 32 items

src/test_risk_engine.py::TestRiskEngineGreen::test_empty_engine_is_green PASSED [  3%]
src/test_risk_engine.py::TestRiskEngineGreen::test_low_probabilities_stay_green PASSED [  6%]
src/test_risk_engine.py::TestRiskEngineGreen::test_single_prob_below_threshold_is_green PASSED [  9%]
src/test_risk_engine.py::TestRiskEngineSingleSpike::test_single_high_spike_stays_green PASSED [ 12%]
src/test_risk_engine.py::TestRiskEngineSingleSpike::test_single_spike_after_low_values_stays_green PASSED [ 15%]
src/test_risk_engine.py::TestRiskEngineSingleSpike::test_spike_sandwich_no_red PASSED [ 18%]
src/test_risk_engine.py::TestRiskEngineSingleSpike::test_two_high_spikes_separated_by_low PASSED [ 21%]
src/test_risk_engine.py::TestRiskEngineAmber::test_amber_breaks_on_low_value PASSED [ 25%]
src/test_risk_engine.py::TestRiskEngineAmber::test_exactly_050_counts_toward_amber PASSED [ 28%]
src/test_risk_engine.py::TestRiskEngineAmber::test_three_moderate_values_still_amber PASSED [ 31%]
src/test_risk_engine.py::TestRiskEngineAmber::test_two_consecutive_above_050_triggers_amber PASSED [ 34%]
src/test_risk_engine.py::TestRiskEngineRed::test_076_three_times_triggers_red PASSED [ 37%]
src/test_risk_engine.py::TestRiskEngineRed::test_exactly_above_075_boundary PASSED [ 40%]
src/test_risk_engine.py::TestRiskEngineRed::test_red_breaks_on_low_value PASSED [ 43%]
src/test_risk_engine.py::TestRiskEngineRed::test_red_takes_priority_over_amber PASSED [ 46%]
src/test_risk_engine.py::TestRiskEngineRed::test_sustained_high_stays_red PASSED [ 50%]
src/test_risk_engine.py::TestRiskEngineRed::test_three_consecutive_above_075_triggers_red PASSED [ 53%]
src/test_risk_engine.py::TestRiskEngineConfidence::test_confidence_bounded_zero_one PASSED [ 56%]
src/test_risk_engine.py::TestRiskEngineConfidence::test_confidence_is_mean_of_history PASSED [ 59%]
src/test_risk_engine.py::TestRiskEngineConfidence::test_history_limited_to_window_size PASSED [ 62%]
src/test_risk_engine.py::TestRiskEngineReset::test_post_reset_can_re_escalate PASSED [ 65%]
src/test_risk_engine.py::TestRiskEngineReset::test_reset_clears_level_to_green PASSED [ 68%]
src/test_risk_engine.py::TestRiskEngineReset::test_reset_zeroes_confidence PASSED [ 71%]
src/test_risk_engine.py::TestRiskEngineReset::test_reset_zeroes_consecutive_counters PASSED [ 75%]
src/test_risk_engine.py::TestRiskEngineReset::test_reset_zeroes_window_count PASSED [ 78%]
src/test_risk_engine.py::TestRiskEngineEdgeCases::test_alternating_amber_red_boundary PASSED [ 81%]
src/test_risk_engine.py::TestRiskEngineEdgeCases::test_clamping_above_one PASSED [ 84%]
src/test_risk_engine.py::TestRiskEngineEdgeCases::test_clamping_below_zero PASSED [ 87%]
src/test_risk_engine.py::TestRiskEngineEdgeCases::test_gradual_escalation PASSED [ 90%]
src/test_risk_engine.py::TestRiskEngineEdgeCases::test_risk_state_is_frozen PASSED [ 93%]
src/test_risk_engine.py::TestRiskEngineEdgeCases::test_window_count_tracks_total PASSED [ 96%]
src/test_risk_engine.py::TestRiskEngineIntegrationWithStreamPipeline::test_stream_to_engine_flow PASSED [100%]

============================= 32 passed in 2.43s ==============================
```

#### Command 3 — `.\venv\Scripts\python.exe -m pytest src/test_context_layer.py -v` (Exit code: `0`)
```text
============================= test session starts =============================
platform win32 -- Python 3.14.5, pytest-9.2.0, pluggy-1.7.0 -- C:\dev\Hahlou\venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\dev\Hahlou
configfile: setup.cfg
plugins: anyio-4.16.0, huggingface_hub-2.8.0, platformdirs-4.16.0, cov-7.1.0
collecting ... collected 9 items

src/test_context_layer.py::TestContextAndFusion::test_authentic_conversation PASSED [ 11%]
src/test_context_layer.py::TestContextAndFusion::test_caller_aware_fusion_trusted_vs_unknown PASSED [ 22%]
src/test_context_layer.py::TestContextAndFusion::test_empty_and_normal_text PASSED [ 33%]
src/test_context_layer.py::TestContextAndFusion::test_indian_codemixed_hinglish_scam PASSED [ 44%]
src/test_context_layer.py::TestContextAndFusion::test_scam_tactic_even_with_human_voice PASSED [ 55%]
src/test_context_layer.py::TestContextAndFusion::test_silence_input PASSED [ 66%]
src/test_context_layer.py::TestContextAndFusion::test_stream_pipeline_vad_silence_gate PASSED [ 77%]
src/test_context_layer.py::TestContextAndFusion::test_synthetic_voice_without_threat_context PASSED [ 88%]
src/test_context_layer.py::TestContextAndFusion::test_tracker_accumulates_turns PASSED [100%]

============================== 9 passed in 0.22s ==============================
```

#### Command 4 — `.\venv\Scripts\python.exe -m pytest src/test_scoring.py -v` (Exit code: `0`)
```text
============================= test session starts =============================
platform win32 -- Python 3.14.5, pytest-9.2.0, pluggy-1.7.0 -- C:\dev\Hahlou\venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\dev\Hahlou
configfile: setup.cfg
plugins: anyio-4.16.0, huggingface_hub-2.8.0, platformdirs-4.16.0, cov-7.1.0
collecting ... collected 6 items

src/test_scoring.py::TestScoringPrimitives::test_dsp_transforms_preserve_length_and_trigger_on_noisy PASSED [ 16%]
src/test_scoring.py::TestScoringPrimitives::test_estimate_snr_separates_clean_speechlike_from_noisy PASSED [ 33%]
src/test_scoring.py::TestScoringPrimitives::test_logit_sigmoid_roundtrip_and_bounds PASSED [ 50%]
src/test_scoring.py::TestScoringPrimitives::test_platt_calibrator_save_load_apply PASSED [ 66%]
src/test_scoring.py::TestScoringPrimitives::test_pool_logits_prefers_log_odds_over_outlier_probability PASSED [ 83%]
src/test_scoring.py::TestScoringPrimitives::test_score_audio_robust_skips_silent_lead_in_and_rejects_nan PASSED [100%]

============================== 6 passed in 2.45s ==============================
```

#### Command 5 — `.\venv\Scripts\python.exe -m pytest api/test_main.py -v` (Exit code: `0`)
```text
============================= test session starts =============================
platform win32 -- Python 3.14.5, pytest-9.2.0, pluggy-1.7.0 -- C:\dev\Hahlou\venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\dev\Hahlou
configfile: setup.cfg
plugins: anyio-4.16.0, huggingface_hub-2.8.0, platformdirs-4.16.0, cov-7.1.0
collecting ... collected 20 items

api/test_main.py::test_health_no_auth PASSED                             [  5%]
api/test_main.py::test_analyze_requires_auth PASSED                      [ 10%]
api/test_main.py::test_stats_requires_auth PASSED                        [ 15%]
api/test_main.py::test_history_requires_auth PASSED                      [ 20%]
api/test_main.py::test_wrong_key_rejected PASSED                         [ 25%]
api/test_main.py::test_analyze_authenticated PASSED                      [ 30%]
api/test_main.py::test_analyze_upload_too_large PASSED                   [ 35%]
api/test_main.py::test_analyze_bad_extension PASSED                      [ 40%]
api/test_main.py::test_context_analyze_endpoint_otp_threat PASSED        [ 45%]
api/test_main.py::test_analyze_with_transcript_form_field PASSED         [ 50%]
api/test_main.py::test_otp_requires_auth_and_rate_limits_attempts PASSED [ 55%]
api/test_main.py::test_scans_history_accepts_string_cursor PASSED        [ 60%]
api/test_main.py::test_cors_blocks_untrusted_origin PASSED               [ 65%]
api/test_main.py::test_delete_history_requires_auth PASSED               [ 70%]
api/test_main.py::test_analyze_rejects_spoofed_non_audio_mime PASSED     [ 75%]
api/test_main.py::test_otp_send_enforces_resend_cooldown PASSED          [ 80%]
api/test_main.py::test_users_limit_bounds_rejected PASSED                [ 85%]
api/test_main.py::test_stream_rejects_oversized_text_and_nan_pcm PASSED  [ 90%]
api/test_main.py::test_root_and_favicon_no_404 PASSED                    [ 95%]
api/test_main.py::test_analyze_empty_and_unsupported_codec PASSED        [100%]

============================= 20 passed in 7.26s ==============================
```

#### Command 6 — `.\venv\Scripts\python.exe -m pytest src api -v` (Exit code: `0`)
```text
============================= test session starts =============================
platform win32 -- Python 3.14.5, pytest-9.2.0, pluggy-1.7.0 -- C:\dev\Hahlou\venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\dev\Hahlou
configfile: setup.cfg
plugins: anyio-4.16.0, huggingface_hub-2.8.0, platformdirs-4.16.0, cov-7.1.0
collecting ... collected 172 items
...
============================= 172 passed in 8.06s ==============================
```

#### Commands 7 & 8 — `flake8` and `mypy` (Exit codes: `0`, `0`)
```text
.\venv\Scripts\python.exe -m flake8 src api
FLAKE8_EXIT=0

.\venv\Scripts\python.exe -m mypy src
Success: no issues found in 24 source files
MYPY_EXIT=0
```

#### Commands 9 & 10 — `mobile/` TypeScript & Expo Dependency Check (Exit codes: `0`, `0`)
```text
Push-Location mobile; npx tsc --noEmit; Write-Output "TSC_EXIT=$LASTEXITCODE"; npx expo install --check; Write-Output "EXPO_EXIT=$LASTEXITCODE"; Pop-Location
TSC_EXIT=0
env: load .env
env: export EXPO_PUBLIC_API_KEY EXPO_PUBLIC_API_URL
Dependencies are up to date
EXPO_EXIT=0
```

---

## 5. Workspace Integrity Verification (`git status` & `git diff --stat`)

```text
> git status --short
 M mobile/app/(tabs)/_layout.tsx
 M mobile/app/(tabs)/analyze.tsx
 M mobile/app/(tabs)/contacts.tsx
 M mobile/app/(tabs)/index.tsx
 M mobile/app/(tabs)/keypad.tsx
 M mobile/app/(tabs)/monitor.tsx
 M mobile/app/(tabs)/settings.tsx
 M mobile/app/onboarding.tsx
 M mobile/components/EditorialChrome.tsx
 M mobile/constants/Colors.ts
 M mobile/package-lock.json
 M mobile/package.json
?? mobile/components/HahlouLogo.tsx

> git diff --stat
 mobile/app/(tabs)/_layout.tsx         | 108 +++--
 mobile/app/(tabs)/analyze.tsx         | 758 ++++++++++++++++++++++++----------
 mobile/app/(tabs)/contacts.tsx        | 454 ++++++++++++++------
 mobile/app/(tabs)/index.tsx           | 633 ++++++++++++++++------------
 mobile/app/(tabs)/keypad.tsx          | 236 +++++------
 mobile/app/(tabs)/monitor.tsx         | 700 ++++++++++++++++++++-----------
 mobile/app/(tabs)/settings.tsx        | 727 ++++++++++++++++++++------------
 mobile/app/onboarding.tsx             | 333 +++++++--------
 mobile/components/EditorialChrome.tsx |  19 +-
 mobile/constants/Colors.ts            | 112 +++--
 mobile/package-lock.json              | 156 +++++++
 mobile/package.json                   |   1 +
 12 files changed, 2765 insertions(+), 1472 deletions(-)
```

All 12 modified tracked files and 1 untracked file (`mobile/components/HahlouLogo.tsx`) match the initial `feat/hahlou-v2` working tree state exactly, with zero edits made in `c:\dev\Hahlou`.
