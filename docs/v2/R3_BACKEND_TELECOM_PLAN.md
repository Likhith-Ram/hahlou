# Hahlou v2 — Backend Security, Auth, OTP, Telecom API & Cellular Call-Routing Architecture Plan

**Milestone**: R3 (`SPEC.md`)  
**Target Codebase Baseline**: `c:\dev\Hahlou` (`feat/hahlou-v2`, `v1.0.0` @ `b737844`)  
**Scope**: Written v2 architecture & implementation roadmap only (zero source edits in `c:\dev\Hahlou`).

---

## Executive Summary & v1 Baseline Inventory

Hahlou v1 proves end-to-end acoustic deepfake inference (`src/pipeline.py`, `src/scoring.py`) fused with social-engineering transcript heuristics (`src/context_layer.py`, `src/fusion_engine.py`) behind a FastAPI service (`api/main.py`) and an Expo SDK 58 mobile client (`mobile/`). However, every boundary required for multi-tenant mobile deployment and real cellular call screening currently operates in single-tenant prototype mode:

| Subsystem | Current v1 Implementation (`feat/hahlou-v2`) | Production / v2 Blocker |
|---|---|---|
| **Auth & Identity** | Single static `X-API-Key` (`api/security.py`); `mobile/services/api.ts` falls back to `'dev-key-change-me'` in `__DEV__`; `mobile/context/AppContext.tsx` stores profile only in `AsyncStorage` (`hahlou.appState.v1`). | Shared secret across all clients; no per-user identity, session revocation, or device binding; `api/routes/users.py` allows unscoped cross-user CRUD (IDOR). |
| **Rate Limiting & Edge** | In-process `collections.deque` keyed by `request.client.host` in `api/main.py` applied **only** to `POST /analyze`. | Bypassed behind reverse proxies/load balancers; not shared across workers; `/api/context/analyze`, `/api/otp/*`, `/api/users/*`, and `WS /stream` lack rate limits. |
| **OTP & Verification** | In-memory `_otp_store` dict + mocked SMS (`log.info`) in `api/routes/otp.py`; raw string phone keys; unlinked to users/sessions. | Lost on restart, single-worker only, no DLT-compliant SMS delivery, no E.164 normalization, and OTP verification produces no cryptographic token bound to a call or user. |
| **Database & Schema** | `TelephonySession` and `AuditEvent` exist in `api/models/models.py` and `api/alembic/versions/e828a0f0f6cc_initial_migration.py`, but have **no** repositories or routes; `api/schemas.py` drifts from `api/main.py` payloads; `api/routes/health.py` is unmounted. | No call lifecycle state machine, no audit trail for `otp_sent` / `call_blocked` / `trusted_circle_alerted`, and `get_db()` offline circuit breaker silently drops scan persistence. |
| **Telecom & Call Routing** | `mobile/app.json` requests only `RECORD_AUDIO`; no `android/` or `ios/` native code; `monitor.tsx` records 3s `.wav` only on iOS and skips audio on Android (`.m4a`/AAC rejected with HTTP 415 by `api/main.py`); `tel:` links hand off to OS dialer. | No cellular call interception, no pre-ring screening, no SIP/PSTN media gateway, and no live cellular call audio reaches `WS /stream`. |

---

## 1. User Security, Requests, Authentication, and OTP Management

### 1.1 Audit of Current v1 Gaps

1. **Shared Static Secret & Client Exposure (`api/security.py`, `mobile/services/api.ts`)**:
   - `api/security.py` reads a single `HAHLOU_API_KEY` (or `NEXT_PUBLIC_API_KEY`) at import time and validates every non-health endpoint via `require_api_key` / `verify_api_key_value`.
   - `mobile/services/api.ts` sends `X-API-Key` from `EXPO_PUBLIC_API_KEY` (with a `__DEV__` fallback to `'dev-key-change-me'`). Any `EXPO_PUBLIC_*` or `NEXT_PUBLIC_*` value is embedded in the client bundle and extractable from the APK/IPA/JS bundle. Once extracted, an attacker possesses full administrative privileges over all endpoints.
2. **Horizontal/Vertical Access Control Gap / IDOR (`api/routes/users.py`)**:
   - `GET /api/users/`, `GET /api/users/{user_id}`, `DELETE /api/users/{user_id}`, `POST /api/users/{user_id}/contacts`, `GET /api/users/{user_id}/contacts`, and `DELETE /api/users/contacts/{contact_id}` only depend on `require_api_key`. Any caller with the shared key can enumerate, read, modify, or delete any other user's record and trusted contacts.
   - `GET /api/history`, `GET /api/scans/history`, `DELETE /api/history`, and `GET /api/stats` in `api/main.py` are likewise global across all tenants—`DELETE /api/history` wipes the entire `audio_scans` table for every user.
3. **Local-Only Mobile Identity & Phone Normalization Bug (`mobile/context/AppContext.tsx`)**:
   - `signInLocal(name, identifier)` creates a `LocalUser` object solely in `AsyncStorage` without ever authenticating with `api/routes/users.py` or verifying ownership of the phone number.
   - `normalizePhone()` in `AppContext.tsx` strips only `^\+?91(?=\d{10}$)`, failing for international E.164 numbers, leading zeros (`0XXXXXXXXXX`), or extensions, and `api/routes/otp.py` / `api/routes/users.py` do not normalize phone numbers at all (allowing duplicate accounts and rate-limit evasion via `+9198...` vs `098...` vs `98...`).
4. **Flawed Rate Limiting & Proxy Handling (`api/main.py`)**:
   - `_check_rate_limit(client_ip)` uses an in-process `dict[str, deque]` with `asyncio.Lock()`. It fails under multi-worker Uvicorn/Gunicorn or horizontal replicas, only guards `POST /analyze`, and uses `request.client.host`. Behind a CDN/ALB/Nginx reverse proxy, `request.client.host` is the proxy's IP—causing all users to share a single `30 req/60s` bucket (global DoS)—while blindly trusting `X-Forwarded-For` without trusted proxy CIDR validation allows trivial IP spoofing.
   - `WS /stream` (`api/main.py`), `POST /api/context/analyze`, and `DELETE /api/history` have no per-connection or per-user rate/quota enforcement (`WS /stream` allows unlimited concurrent connections per IP up to server file-descriptor limits).
5. **Insecure & Unbound OTP Lifecycle (`api/routes/otp.py`)**:
   - `_otp_store` stores **plaintext** 6-digit OTPs in process memory (`Tuple[str, float, int, float]`), bounded at `10_000` entries (evicting the oldest key via `next(iter(_otp_store))`, enabling cache-eviction DoS under flood).
   - `send_otp` mocks SMS via `log.info` with no TRAI DLT registration, no carrier feedback/delivery status, and no global per-IP/per-device SMS-pumping (toll-fraud) protection.
   - `verify_otp` returns only `{"status": "verified"}`—it does not issue a signed verification token or bind the verified challenge to a `User`, `TelephonySession`, or `TrustedContact`.
6. **Contract & Dead-Code Drift (`api/schemas.py`, `api/routes/health.py`, `api/core/database.py`)**:
   - `api/schemas.py` `DetectionResult` specifies `filename`, `probability`, `risk_level`, whereas `POST /analyze` in `api/main.py` returns `prob_ai`, `risk_css`, `scoring_mode`, `calibrated`, `n_windows`, `context_analysis`, `fused_assessment` (and omits `filename` and `risk_level`). `HistoryEntry.id` is typed `int` in `schemas.py` while `GET /api/history` returns `str(scan.id)` (UUID).
   - `api/routes/health.py` is dead code (not mounted; `api/main.py` defines `/api/health` inline).
   - `get_db()` in `api/core/database.py` yields `None` when Postgres fails its 60s circuit breaker, causing `POST /analyze` to silently drop scan persistence while `users.py` returns 503.

### 1.2 v2 Security, Auth, Request & OTP Architecture

```
Mobile App (Expo + Native)
  ├─ Play Integrity (Android) / App Attest (iOS)
  ├─ Short-lived Access JWT (5–15 min, ES256/EdDSA, in-memory)
  └─ Rotating Refresh Token (opaque 256-bit, Keychain/Keystore via expo-secure-store)
          │
          ▼  TLS 1.3 (HTTPS + WSS)
Edge Gateway / Reverse Proxy (Envoy / NGINX / ALB)
  ├─ Trusted-proxy IP extraction (CF-Connecting-IP / X-Forwarded-For from VPC CIDRs only)
  ├─ WAF + L7 body/header limits + WebSocket connection cap
          │
          ▼
FastAPI API Layer (Stateless Workers)
  ├─ JWT Verification (JWKS cache + kid rotation) -> AuthContext(user_id, device_id, scopes)
  ├─ Redis Lua Sliding-Window Rate Limiter (per user_id, device_id, normalized E.164, client_ip)
  ├─ Scoped Ownership Policies (user_id == resource.user_id on all scans/contacts/sessions)
  └─ OTP & Challenge Service (Redis HMAC-SHA256 hashes + TRAI DLT SMS Gateway)
          │
          ▼  mTLS (internal VPC)
PostgreSQL 16 (RLS / tenant-scoped queries) + Redis 7 Cluster
```

#### A. Authentication & Token Lifecycle (Replacing Static `X-API-Key`)
1. **Passwordless Phone-Verified Auth (Primary) + Optional OIDC (Google/Apple Sign-In)**:
   - User onboarding (`POST /v2/auth/otp/request` -> `POST /v2/auth/otp/verify`) normalizes phone numbers to **E.164** (via `phonenumbers`) and requires a valid **Device Attestation** token before issuing an OTP.
   - Upon OTP verification, the backend upserts `User` + `Device` records and issues:
     - **Access Token**: Asymmetric JWT (`EdDSA` / `ES256`, 10-minute TTL) containing `sub` (`user_id` UUID), `did` (`device_id` UUID), `jti`, `amr: ["otp", "attest"]`, and `scope`. Verified statelessly via local JWKS public keys; revoked `jti` checked in Redis only for sensitive operations (`DELETE`, `settings`, `trusted_contacts`).
     - **Refresh Token**: 256-bit CSPRNG opaque token stored as `SHA-256(token)` in `refresh_tokens` (PostgreSQL) with `device_id`, `family_id`, `expires_at` (30 days), and **refresh token rotation with reuse detection**. If a rotated token is replayed, the entire `family_id` is revoked immediately.
     - **Client Storage**: Refresh token and device keypair stored in iOS Keychain / Android Keystore (`expo-secure-store` with `AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY`); access token kept in memory only.
2. **Service-to-Service Auth**:
   - Internal telecom media workers and SIP webhooks authenticate via **mTLS** or short-lived HMAC-signed service assertions—never sharing mobile client credentials.
3. **Eliminating IDOR & Multi-Tenant Isolation**:
   - Replace `Depends(require_api_key)` on user routes with `current_user: AuthContext = Depends(get_current_user)`.
   - Deprecate `GET /api/users/` (admin-only scope). Scope `GET /v2/me`, `PATCH /v2/me`, `GET/POST/DELETE /v2/me/contacts`, `GET/DELETE /v2/scans/history`, and `GET /v2/stats` strictly to `current_user.user_id`.
   - Enforce ownership in the repository layer (`WHERE AudioScan.user_id = :user_id` or joined through `TelephonySession.user_id`), eliminating cross-tenant data access even if a route handler omits a check.
   - For `WS /stream`, authenticate via `Authorization: Bearer <access_jwt>` on the WebSocket upgrade handshake **or** via a single-use, 30-second-TTL **WebSocket Ticket** (`POST /v2/stream/ticket` -> `WS /v2/stream?ticket=<opaque_ticket>`), avoiding both URL token leakage in logs and unauthenticated open sockets sitting in memory for 10s.

#### B. Device Attestation & Anti-Abuse Request Hardening
- **Android**: **Google Play Integrity API** (`STANDARD` token request cached per session, `CLASSIC` verdict for auth/OTP) verifying `MEETS_DEVICE_INTEGRITY` + matching package signing certificate SHA-256.
- **iOS**: **Apple App Attest** (`DCAppAttestService`) generating a hardware-backed Secure Enclave keypair per install; backend verifies Apple attestation chain and enforces monotonic assertion counters on `/v2/auth/otp/request` and `/v2/telecom/*`.
- **Distributed Redis Rate Limiting**:
  - Replace `api/main.py` `_rate_limit_store` with an atomic **Redis Lua sliding-window counter** (`ZREMRANGEBYSCORE` + `ZCARD` + `ZADD` + `PEXPIRE`).
  - Configure `ProxyHeadersMiddleware` (or Uvicorn `--forwarded-allow-ips`) restricted strictly to the load-balancer/VPC CIDR so `client_ip` cannot be spoofed.
  - Apply tiered limits across **all** endpoints:
    - `POST /v2/auth/otp/request`: max `3 / 10 min` per E.164 phone, `5 / 10 min` per `device_id`, `20 / hour` per `client_ip` (prevents SMS toll-fraud/pumping).
    - `POST /v2/analyze`: `30 / min` per `user_id` (burst 10) + max concurrent inference semaphore backed by Redis/worker queue.
    - `WS /v2/stream`: max `2` concurrent active streams per `user_id`, max `10` min idle/call duration cap per unverified session, `1 MB` binary / `16 KB` text frame limits retained.
    - `POST /v2/context/analyze`: `60 / min` per `user_id`.

#### C. Cryptographic & TRAI-DLT-Compliant OTP Architecture
1. **Storage & Hashing**:
   - Never store plaintext OTPs. Store in Redis at `otp:{purpose}:{challenge_id}` as JSON/hash containing:
     - `code_hmac = HMAC-SHA256(SERVER_OTP_SECRET, f"{challenge_id}:{phone_e164}:{code}")`
     - `phone_e164`, `purpose` (`"login"` | `"caller_challenge"` | `"trusted_circle_verify"`), `user_id`, `session_id` (optional `TelephonySession.id`), `attempts` (max 5), `resend_count` (max 3).
   - Redis native `EX 300` handles TTL expiration automatically—eliminating manual `_prune_otp_store` scans and eviction DoS.
2. **Cryptographic Binding to Call Screening (`caller_challenge`)**:
   - In v1, `POST /api/otp/send` in `analyze.tsx` is a disconnected demo check. In v2, when `DecisionFusionEngine` returns `RecommendedAction.CHALLENGE_WITH_OTP` during an active `TelephonySession`, the backend creates an `OtpChallenge` bound to `(session_id, caller_phone_e164, user_id)` and logs `AuditEvent(action_triggered=ActionTriggered.otp_sent)`.
   - Verification requires `(challenge_id, code)` **and** binds the verified outcome back to `TelephonySession.session_status = SessionStatus.cleared` (or `AuditEvent`), preventing an attacker from reusing an OTP from an unrelated login flow to clear a flagged call.
3. **India TRAI TCCCPR (2018) DLT SMS Gateway Integration**:
   - Under TRAI TCCCPR 2018 regulations, A2P SMS in India is scrubbed by operator firewalls unless registered on a TSP DLT portal (Jio TrueConnect, Airtel DLT, Vi SmartPing, BSNL).
   - Hahlou v2 must:
     1. Register as a **Principal Entity (PE)** and obtain a `PE_ID`.
     2. Register 6-character **Transactional/Service Implicit Headers** (e.g., `HAHLOU`) and bind the PE to the chosen **Telemarketer (TM)** SMS aggregator (e.g., MSG91, Kaleyra, Gupshup, Twilio India, AWS SNS with India DLT parameters).
     3. Pre-register **Content Templates** with strict typed variables (`{#numeric#}`):
        - Login OTP: `Your Hahlou verification code is {#numeric#}. Valid for 5 minutes. Do not share this code with anyone. - Hahlou`
        - Caller Challenge OTP: `Hahlou call check: Caller {#alphanumeric#} requested verification for a live call. Confirm code {#numeric#} only if you initiated this check. - Hahlou`
     4. Pass `dlt_entity_id`, `dlt_template_id`, and `sender_id` in every SMS gateway API call, with automatic failover to a secondary DLT-bound aggregator on 5xx/timeout and webhook delivery receipts (`DLT_SCRUBBED`, `DELIVERED`, `FAILED`) stored in `audit_events`.
4. **Schema & Migration Hygiene**:
   - Align `api/schemas.py` with actual v2 DTOs (remove dead `DetectionResult` / `HistoryEntry` mismatches), remove or wire `api/routes/health.py`, and run Alembic migrations (`alembic upgrade head`) exclusively in CI/CD / init containers for PostgreSQL rather than runtime `create_all`.

---

## 2. Telecom API Implementation

Hahlou v2 requires a dedicated **Telecom Plane** separate from the stateless REST API so live PSTN/SIP calls can terminate or hairpin through Hahlou's media servers with predictable sub-300 ms latency.

### 2.1 Signaling & Media Plane Architecture

```
                         PSTN / Indian Carriers (Jio, Airtel, Vi)
                                         │
                             SIP Trunk / DID Pool (E.164)
                           (Exotel / Knowlarity / Twilio / Tata)
                                         │
                                  SIP/TLS + SRTP
                                         ▼
                    ┌────────────────────────────────────────┐
                    │   Telecom Edge: SBC / SIP Proxy        │
                    │   (Kamailio / OpenSIPS + RTPengine)    │
                    └───────────┬────────────────┬───────────┘
                                │ SIP/TLS        │ SRTP
                                ▼                ▼
                    ┌────────────────────────────────────────┐
                    │  Media B2BUA / Programmable Bridge     │
                    │  (LiveKit SIP + Media Server OR        │
                    │   FreeSWITCH / Asterisk ARI)           │
                    └───────────┬────────────────┬───────────┘
                                │                │ 16 kHz / 8 kHz Mono PCM
                     Call Events│                │ (20 ms frames over gRPC / WS)
                     (Webhooks) ▼                ▼
┌────────────────────────────────────┐   ┌───────────────────────────────────┐
│ FastAPI Control & Telecom API      │   │ Streaming Inference Workers       │
│ /v2/telecom/webhooks/*             │   │  - Jitter Buffer + Silero VAD     │
│ /v2/telecom/sessions/*             │◄──┤  - StreamPipeline + Denoise+Calib │
│                                    │   │  - Streaming Indic ASR (Conformer │
│  PostgreSQL (TelephonySession,     │   │    / Whisper) -> CallContextTracker│
│  AudioScan, AuditEvent)            │   │  - DecisionFusionEngine + RiskEng │
└─────────────────┬──────────────────┘   └─────────────────┬─────────────────┘
                  │                                        │
                  │  WSS / Push (FCM + APNs VoIP)          │
                  └────────────────────►◄──────────────────┘
                                         │
                                         ▼
                             Hahlou Mobile Client
                     (Real-time transcript + risk meter +
                      End / Challenge / Bridge actions)
```

#### Component Choices & Rationale
1. **Carrier / CPaaS Ingress (India & Global)**:
   - **Recommended Production Path**: Indian licensed VNO / CPaaS SIP trunking (**Exotel**, **Knowlarity**, **Tata Tele Business Services**, or **Twilio Elastic SIP Trunking** with Mumbai `ap-south-1` edge) providing geographic/toll-free DID pools (`080-...` / `+91-...`) for Conditional Call Forwarding (CCF) and outbound PSTN bridging.
   - **Alternative Rapid-Prototype Path**: **Twilio Voice Media Streams** or **Exotel AgentStream** (WebSocket `mulaw` 8 kHz base64 frames directly from carrier cloud to Hahlou's WebSocket gateway), eliminating initial SBC/RTPengine ops while keeping the exact same downstream PCM inference contract.
2. **Self-Hosted Media B2BUA (Scale Path)**:
   - **Kamailio + RTPengine** at the DMZ for SIP/TLS (port 5061) and SRTP termination, paired with **FreeSWITCH** (`mod_audio_fork` / ESL) or **LiveKit SIP + LiveKit Server** to bridge PSTN SIP legs with WebRTC/app legs, handle DTMF/TTS prompts ("Hi, Hahlou call screening is connecting you..."), and fork **only the caller downlink leg** as uncompressed linear PCM (`audio/L16;rate=16000` or `8000`) to inference workers.

### 2.2 Audio Framing & Streaming Inference Bridge

Because `src/pipeline.py`'s `StreamPipeline` currently processes 3.0s windows (`48_000` samples @ 16 kHz) with 1.0s hops (`16_000` samples) and **bypasses** `adaptive_denoise` (unlike `score_audio_robust` in `src/scoring.py`), the v2 Telecom Audio Bridge fixes both parity and telephony codec issues:

1. **Ingress Normalization**:
   - PSTN legs typically arrive as **G.711 μ-law / A-law (8 kHz, 20 ms RTP frames = 160 samples)** or **AMR-WB / Opus (16 kHz)**.
   - The media worker decodes RTP payloads into `float32` mono PCM, maintains a **40–60 ms adaptive jitter buffer**, applies **WebRTC/Silero VAD** (replacing raw RMS `0.005` gating in `StreamPipeline` for noisy cellular lines), and resamples 8 kHz telephony cleanly via `soxr` to 16 kHz while tagging the stream `codec_profile="telephony_8k"` (so condition-aware v2 calibration / `adaptive_denoise` is applied consistently inside `StreamPipeline`).
2. **Dual-Branch Inference (Acoustic + Streaming ASR)**:
   - **Acoustic Branch**: Feeds `1.0 s` hops over `3.0 s` sliding buffers into the v2 anti-spoofing ONNX/TensorRT worker (`<= 80 ms` p95 per hop), updating `RiskEngine` (2 consecutive AMBER, 3 consecutive RED).
   - **Semantic Branch**: Forks the same speech-active PCM frames to a **streaming multilingual ASR worker** (e.g., AI4Bharat IndicConformer / Faster-Whisper streaming covering Hindi, Tamil, Telugu, and English) emitting partial + final transcripts (`speaker="caller"`) into `CallContextTracker.add_turn()`.
   - **Fusion**: `DecisionFusionEngine.fuse()` runs on every acoustic hop and ASR final turn, incorporating `caller_is_trusted` queried from `TrustedContact` in PostgreSQL/Redis cache.

### 2.3 Activating Dormant `TelephonySession` and `AuditEvent` Tables

In `api/models/models.py`, `TelephonySession`, `AudioScan`, and `AuditEvent` are defined and migrated (`e828a0f0f6cc_initial_migration.py`), yet have **zero** repository methods or API routes. Hahlou v2 introduces:

1. **`TelephonySessionRepository` & `AuditEventRepository` (`api/repositories/telecom_repository.py`)**:
   - Manages the `SessionStatus` state machine: `active -> challenged -> cleared | terminated`.
   - Links every `AudioScan` produced during a call (`AudioScan.session_id = TelephonySession.id`) and records `audio_sha256` + `spectral_features` (without storing raw call audio unless the user explicitly opts into incident reporting, minimizing DPDP Act 2023 PII exposure).
   - Records every automated or user-triggered intervention in `AuditEvent` (`ActionTriggered.otp_sent`, `trusted_circle_alerted`, `call_blocked`, `none`) with structured JSONB `payload` (challenge ID, risk score, fused verdict, carrier SIP Call-ID).
2. **Telecom Control API Endpoints (`/v2/telecom/*`)**:
   - `POST /v2/telecom/webhooks/sip-ingress`: Authenticated via carrier HMAC-SHA256 signature + `X-Timestamp` (<= 60s replay window) + source IP allowlist. Looks up the forwarding `Diversion` / `History-Info` header to identify the protected Hahlou `User`, checks `TrustedContact` allowlist, creates a `TelephonySession`, and returns routing instructions (bypass straight to user if trusted/whitelisted, or bridge + screen).
   - `POST /v2/telecom/webhooks/call-events`: Handles `ringing`, `answered`, `hangup`, `dtmf`, updating `TelephonySession.ended_at` and final status.
   - `POST /v2/telecom/sessions/{session_id}/action`: User-authenticated endpoint allowing the mobile client to issue live commands (`ACCEPT_CALL`, `CHALLENGE_WITH_OTP`, `PLAY_WARNING_AND_DROP`, `ALERT_TRUSTED_CIRCLE`) which translate to SIP/ARI actions and `AuditEvent` inserts.
   - `GET /v2/telecom/sessions/{session_id}` & `GET /v2/scans/history`: Returns unified call + scan + audit timelines scoped to `current_user.user_id`.

### 2.4 Caller Metadata, STIR/SHAKEN & Indian TRAI Integration

- **STIR/SHAKEN (Global / VoIP / International Ingress)**: Parse the SIP `Identity` header (RFC 8224 / RFC 8225 PASSporT JWT) at the SBC to extract attestation level (`A` Full, `B` Partial, `C` Gateway). Treat `C` or missing/invalid signatures on claimed bank/government numbers as a risk prior in `DecisionFusionEngine`.
- **India TRAI Header & CNAP Context**:
  - In India, STIR/SHAKEN is not universally enforced across domestic PSTN; instead, TRAI mandates **140x / 160x** prefixes for commercial/transactional voice calls (e.g., 1600xx series for BFSI/RBI/SEBI entities) and is rolling out **CNAP (Calling Name Presentation)**.
  - Hahlou's ingress webhook parses SIP `P-Asserted-Identity`, `From`, `Diversion`, and `PAI` display names, cross-referencing verified `160x` BFSI prefixes and known scam-reported numbers (stored in Redis/Postgres reputation tables) to feed `caller_is_trusted` and `claimed_identity` into `TelephonySession`.

### 2.5 Latency Budget & Horizontal Scaling Topology

| Stage | Target Latency Budget (p95) | Scaling & Isolation Mechanism |
|---|---|---|
| Carrier PSTN -> SBC -> Media B2BUA | `< 60 ms` | Regional PoP in `ap-south-1` (Mumbai) co-located with CPaaS ingress; SIP proxy stateless routing; RTPengine kernel forwarding. |
| Media B2BUA -> Inference Worker (PCM hop) | `< 15 ms` | Internal gRPC bidirectional stream over VPC; sticky consistent hashing on `session_id` so `StreamPipeline` ring buffer + `RiskEngine` stay in-memory on one worker. |
| Acoustic Inference + Denoise + Calibration | `< 80 ms` | Dedicated ONNX/TensorRT worker pool (decoupled from FastAPI REST pods; fixes v1's 4-thread `ThreadPoolExecutor` bottleneck on `api/main.py`). |
| Streaming ASR Turn + Context Fusion | `< 120 ms` (partial) | Streaming GPU ASR batching (`<= 8` streams/worker) + sub-millisecond `CallContextTracker` + `DecisionFusionEngine`. |
| Alert Fan-Out to Mobile Client | `< 40 ms` | Redis Pub/Sub (`session:{id}:events`) -> WebSocket gateway pod holding the user's mobile WSS socket (with APNs/FCM high-priority push fallback if app is backgrounded). |
| **End-to-End Hop-to-Alert** | **`< 315 ms`** | Well within conversational turn-taking thresholds during a 15s screening window. |

---

## 3. How Truecaller Routes Cellular Calls Through Its App

Neither Android nor iOS permits ordinary third-party apps from an app store to tap raw cellular PSTN uplink/downlink audio streams mid-call. Truecaller achieves seamless caller ID, blocking, and AI screening by combining **OS metadata/role APIs** (for pre-ring identification and blocking) with **carrier-level Conditional Call Forwarding (CCF)** (to move actual call audio off the handset and onto Truecaller's cloud telephony servers).

### 3.1 Android Mechanisms

1. **Pre-Ring Screening & Caller ID (`RoleManager.ROLE_CALL_SCREENING` + `CallScreeningService`)**:
   - Introduced in **Android 10 (API 29)**, `RoleManager.createRequestRoleIntent(RoleManager.ROLE_CALL_SCREENING)` prompts the user to designate the app as the system's caller ID and spam app without requiring `READ_CALL_LOG` ([Android `CallScreeningService` docs](https://developer.android.com/reference/android/telecom/CallScreeningService), [`RoleManager` docs](https://developer.android.com/reference/android/app/role/RoleManager)).
   - When an incoming cellular call arrives, Android's `TelecomManager` binds to the app's `CallScreeningService` (`android.permission.BIND_SCREENING_SERVICE`) and invokes `onScreenCall(Call.Details)` **before the phone rings**.
   - The app inspects `callDetails.getHandle()` (and STIR/SHAKEN verification status via `getCallerNumberVerificationStatus()` on API 30+) and **must** call `respondToCall(callDetails, CallResponse)` within a **strict 5-second timeout** to allow, disallow (`setDisallowCall(true)`), reject (`setRejectCall(true)`), silence (`setSilenceCall(true)`), or skip call log/notifications, while displaying a floating Caller ID overlay.
2. **Full Dialer & In-Call UI (`RoleManager.ROLE_DIALER` / Default Phone App + `InCallService`)**:
   - When users set Truecaller as their **Default Phone App** via `RoleManager.ROLE_DIALER`, Android binds Truecaller's `InCallService` (`android.permission.BIND_INCALL_SERVICE`, metadata `METADATA_IN_CALL_SERVICE_UI=true`) ([Android `InCallService` docs](https://developer.android.google.com/reference/android/telecom/InCallService), [Build a Calling App](https://developer.android.com/develop/connectivity/telecom/selfManaged)).
   - This lets Truecaller render the full incoming/active call screen, place outgoing cellular calls via `TelecomManager.placeCall()`, hold/mute/swap calls, and show a "Screen with Assistant" button directly on the incoming call UI.
3. **Why Android Still Blocks Raw PSTN Audio Tap**:
   - Even as the Default Dialer implementing `InCallService`, a Google Play app **cannot** capture cellular voice streams (`MediaRecorder.AudioSource.VOICE_CALL`, `VOICE_UPLINK`, or `VOICE_DOWNLINK`). Official Android SDK documentation explicitly states these sources require `android.permission.CAPTURE_AUDIO_OUTPUT`, a `signature|privileged` system permission unavailable to third-party apps ([Android `MediaRecorder.AudioSource` docs](https://developer.android.com/reference/android/media/MediaRecorder.AudioSource)). Android's `AudioPlaybackCapture` also excludes `USAGE_VOICE_COMMUNICATION` and PSTN telephony.

### 3.2 iOS Mechanisms

1. **Offline Caller ID & Blocking (`CXCallDirectoryProvider`)**:
   - Introduced in iOS 10 under CallKit, `CXCallDirectoryProvider` runs in an isolated App Extension (`com.apple.callkit.call-directory`). The main app writes sorted `Int64` E.164 phone numbers and labels/block flags into shared App Group storage and calls `CXCallDirectoryManager.sharedInstance.reloadExtension(...)` ([Apple `CXCallDirectoryProvider` docs](https://developer.apple.com/documentation/callkit/cxcalldirectoryprovider)).
   - At ring time, iOS matches the incoming number **offline** inside the OS extension with zero network calls and zero exposure of the incoming number to Truecaller's servers. Historically, Truecaller used tiered/top-spammer local directories because iOS strictly limits extension memory/execution time.
2. **Real-Time Network Caller ID (`Live Caller ID Lookup` — iOS 18+ `IdentityLookup`)**:
   - In iOS 18, Apple introduced **Live Caller ID Lookup** (`LiveCallerIDLookupProtocol` in `IdentityLookup`) so apps can query live cloud databases at ring time while cryptographically guaranteeing the server learns neither *who* asked nor *which number* was queried ([Apple Live Caller ID Lookup Privacy docs](https://developer.apple.com/documentation/identitylookup/understanding-how-live-caller-id-lookup-preserves-privacy), [`LiveCallerIDLookupProtocol`](https://developer.apple.com/documentation/identitylookup/livecalleridlookupprotocol)):
     - **Oblivious HTTP (OHTTP)**: Encrypts the request and routes it through an Apple-operated OHTTP relay, stripping the user's IP address before reaching Truecaller's gateway.
     - **Privacy Pass**: Issues anonymous blind-signed tokens proving the user has an active subscription without linking queries to a user ID.
     - **Private Information Retrieval (PIR) via Homomorphic Encryption**: The device sends an encrypted PIR vector; Truecaller's PIR server (`swift-homomorphic-encryption` / `apple/pir-service-example`) computes an encrypted response without ever seeing the queried phone number.
3. **`CallKit` (`CXProvider`) Scope**:
   - `CallKit` (`CXProvider`) only provides native system incoming/active call UI for **VoIP calls** (e.g., Truecaller Voice VoIP). iOS **never** gives third-party apps access to cellular PSTN call audio or an `InCallService`-equivalent dialer replacement.

### 3.3 How Truecaller Assistant Routes Cellular Call Audio (Conditional Call Forwarding)

Because neither Android `InCallService` nor iOS `CallKit` allows third-party apps to read cellular PSTN audio on-device, **Truecaller Assistant** intercepts live audio at the **telecom carrier level** via **Conditional Call Forwarding (CCF)** ([Truecaller Assistant Support](https://support.truecaller.com/support/solutions/articles/81000409745-how-does-truecaller-assistant-work-)):

1. **Provisioning via Carrier MMI Codes**:
   - During setup, Truecaller instructs the dialer/OS to dial GSM/3GPP MMI code **`**004*<Truecaller-Assistant-DID>#`** (e.g., `**004*08071173006#` in India) or individual codes `*67*` (Busy), `*61*` (No Answer), and `*62*` (Unreachable).
   - This programs the user's mobile carrier (Airtel, Jio, Vi, etc.) to forward incoming cellular calls to Truecaller's cloud telephony landline/SIP DID whenever the user rejects/declines, ignores, or is unreachable.
2. **Runtime Screening Flow**:
   - Caller dials user's SIM number -> phone rings with Truecaller Caller ID (`CallScreeningService` / `Live Caller ID Lookup`).
   - User taps **"Screen with Assistant"** (which programmatically rejects/declines the call via `InCallService`/`CallScreeningService` on Android, or user presses Decline / "Send to Assistant" on iOS).
   - Carrier executes the `004`/`67` forwarding rule, routing the PSTN media leg—along with the SIP `Diversion` header identifying the user—to Truecaller's cloud voice bots.
   - Truecaller's media server answers the call, plays TTS greeting, streams caller audio through cloud ASR, and pushes a **live interactive transcript** over WebSocket/push notification to the user's screen. If the user taps "Pick up", Truecaller bridges the caller back to the user (or initiates a VoIP/PSTN callback leg).

---

## 4. How Hahlou Will Implement Cellular Call Routing

Starting from `mobile/app.json` (Expo SDK 58 managed workflow with only `RECORD_AUDIO` and zero `android/` or `ios/` directories), Hahlou will adopt **Expo Continuous Native Generation (CNG) / `expo prebuild`** with custom **Expo Config Plugins** (`plugins/withHahlouTelecom.ts`) and native Kotlin/Swift modules, executed across two phases.

### 4.1 Prerequisites: Leaving Expo Go & Fixing Audio Pipeline Parity

1. **Migrate from Expo Go to EAS Development Builds (`expo prebuild`)**:
   - `CallScreeningService`, `InCallService`, `CXCallDirectoryProvider`, `LiveCallerIDLookupProtocol`, and `CallKit` require custom entitlements, `AndroidManifest.xml` service declarations, and iOS App Extension targets impossible in Expo Go.
2. **Resolve v1 Android Audio Capture Gap (`mobile/app/(tabs)/monitor.tsx`, `api/main.py`)**:
   - Currently `monitor.tsx` skips audio on Android because `expo-audio` produces `.m4a` (AAC) which `api/main.py` rejects with HTTP 415 (`src/audio_io.py` refuses `m4a`/`aac`/`webm` without ffmpeg).
   - In v2: add a native `AudioRecord` / `AVAudioEngine` PCM streaming module (16 kHz linear16 frames directly over `WS /v2/stream`), **and** enable server-side `ffmpeg`/PyAV decoding for uploaded `.m4a`/`.opus` voice notes in `analyze.tsx`.

### 4.2 Phase 1: Pre-Ring Caller Risk & Spam Screening (Metadata Plane)

Phase 1 delivers zero-friction protection on **every** incoming cellular call without requiring users to switch dialers or configure carrier forwarding.

| Platform | Native Component & Config Plugin | Runtime Behavior & Backend Integration |
|---|---|---|
| **Android** (API 29+) | `HahlouCallScreeningService : CallScreeningService` + `ROLE_CALL_SCREENING` prompt during onboarding (`onboarding.tsx` step 3 replacement). Declared with `BIND_SCREENING_SERVICE`. | 1. On `onScreenCall(details)`, normalize `details.handle` to E.164.<br>2. Check local encrypted SQLite `TrustedContact` cache (`< 5 ms`).<br>3. If unknown, call `POST /v2/reputation/lookup` (3.0s strict timeout inside Android's 5s SLA) + inspect `details.callerNumberVerificationStatus` (STIR/SHAKEN).<br>4. High-risk known scam numbers trigger `setDisallowCall(true)` / `setRejectCall(true)` or display a calm Pixel Blue / Red overlay banner + "Offer 15s Cloud Screen" quick action. |
| **iOS (Offline)** | `HahlouCallDirectoryExtension : CXCallDirectoryProvider` + App Group shared SQLite/mmap container (`group.com.hahlou.app`). | Syncs user's `TrustedContact` labels and top-N high-confidence scam/clone numbers via background `BGAppRefreshTask` -> `CXCallDirectoryManager.reloadExtension()`. Provides instant offline Caller ID & blocking. |
| **iOS 18+ (Live)** | `HahlouLiveLookupExtension : LiveCallerIDLookupProtocol` (`IdentityLookup` entitlement) + backend OHTTP/Privacy Pass/PIR endpoint (using Apple's `swift-homomorphic-encryption` / `pir-service-example` pattern). | At ring time, iOS queries Hahlou's PIR service through Apple's OHTTP relay to surface real-time scam/deepfake reputation labels with full cryptographic privacy. |

### 4.3 Phase 2: Live Cellular Audio Interception & Real-Time Deepfake Screening (Media Plane)

Because OSes block third-party raw PSTN tap, Hahlou Phase 2 routes **live call audio** through Hahlou's Telecom Media Server (Section 2) via two complementary mechanisms:

#### Track A: Carrier Conditional Call Forwarding (CCF) + Android Default Dialer (`ROLE_DIALER`)
1. **Opt-in CCF Provisioning**:
   - In `Settings` / onboarding, user selects their Indian carrier (Jio, Airtel, Vi, BSNL) or auto-detects via `TelephonyManager.getSimOperatorName()` (Android).
   - App provisions CCF via carrier MMI code (`**004*<Hahlou-Regional-DID>#`, with per-carrier fallback `*67*`, `*61*`, `*62*` because some Indian VoLTE plans treat `**004*` differently than individual busy/no-answer codes) and executes a **2-second verification test** (silent call check to confirm `Diversion` header reaches Hahlou's SBC).
2. **Incoming Unknown Call Screening Flow**:
   - **Android (`ROLE_DIALER` + `InCallService`)**: When an unknown/high-risk call rings, Hahlou's custom incoming call UI displays **"Answer"** vs **"Screen with Hahlou AI"** (replacing the awkward manual `monitor.tsx` flow). Tapping "Screen" calls `Call.reject(false, null)` (or `CallScreeningService` `setRejectCall(true)` if user enabled Auto-Screen Unknown Callers).
   - **iOS**: User declines the suspicious call (or lets it ring past 15s) or taps a "Send to Hahlou Screener" prompt; carrier CCF diverts the PSTN leg to Hahlou's SIP DID.
3. **Cloud Deepfake + Social-Engineering Screening (`TelephonySession` Active)**:
   - Hahlou's B2BUA answers the forwarded leg with a configurable disclosure greeting (*"This call is being screened by Hahlou..."*), forks 16 kHz / 8 kHz PCM to the streaming inference worker (`StreamPipeline` + Indic ASR + `CallContextTracker` + `DecisionFusionEngine`), and streams live **transcript + acoustic risk score + threat chips** over WSS/APNs-VoIP to the user's `monitor.tsx` screen.
   - **Live Call Takeover / Termination**:
     - If `verdict` is `AUTHENTIC_SPEECH` (`MONITOR`), user taps **"Pick up call"**: Hahlou's B2BUA initiates an outbound SIP leg (or WebRTC/CallKit VoIP bridge—avoiding dual PSTN charges) and conferences the user in, transitioning `TelephonySession` to `cleared`.
     - If `verdict` hits `CRITICAL_FRAUD` or `SCAM_TACTIC` (`INTERVENE`), the UI highlights a single **"End & block"** action (`TERMINATE_CALL`) and optionally triggers a bound `caller_challenge` OTP or `trusted_circle_alerted` event in `AuditEvent`.

#### Track B: Protected VoIP / Callback Leg (`CallKit` `CXProvider` + Android `ConnectionService`)
- For **high-risk outbound verifications** (e.g., calling back a number that rang via `keypad.tsx` or `contacts.tsx`, or when carrier CCF is unavailable on a restricted corporate/prepaid SIM), Hahlou places a **WebRTC/SIP VoIP call** via `CallKit` (`CXProvider`) on iOS and `ConnectionService` (self-managed `Connection`) on Android to Hahlou's B2BUA, which dials the remote PSTN party.
- Because Hahlou owns the VoIP leg on the device and the SIP/PSTN leg on the B2BUA, the server receives 100% clean, dual-channel isolated caller audio with zero OS PSTN restrictions and full native lock-screen call UI on both iOS and Android.

### 4.4 Indian Carrier, Regulatory (TRAI), & Fallback Guardrails

- **Dual-SIM & VoLTE/Wi-Fi Calling Quirks (India)**: On dual-SIM Android phones, MMI codes must be dialed via the specific `PhoneAccountHandle` (`TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE`) for the protected SIM; Jio/Airtel prepaid plans occasionally disable `*67*`/`**004*` on zero-balance or roaming states, so Hahlou verifies CCF activation via a live test probe rather than assuming `tel:**004*...` succeeded.
- **Consent & Call Recording Disclosure**: Automated screening greets the caller upfront (*"Hello, Hahlou call screening is active..."*) to satisfy Indian IT Act / DPDP Act 2023 notice and consent principles; raw PCM buffers are processed ephemerally in RAM and discarded immediately after inference unless explicitly saved by the user.
- **Graceful Fallback UX**: If a user declines `ROLE_CALL_SCREENING`, `ROLE_DIALER`, or CCF, Hahlou degrades cleanly: Phase 1 Caller ID/reputation still works via `CallDirectory` / `CallScreeningService`, `analyze.tsx` supports `.m4a`/`.opus`/`.wav` voice-note inspection via server `ffmpeg` decoding, and Track B (`CallKit` / `ConnectionService` Protected Callback) remains available for suspicious callbacks without needing CCF.

---

## 5. Summary Implementation Sequence

| Step | Workstream | Key Deliverables |
|---|---|---|
| **1** | Security & Data Model | E.164 normalization, OIDC/OTP JWT + rotating refresh tokens, Play Integrity / App Attest, Redis Lua rate limiter, Alembic `TelephonySession` & `AuditEvent` repositories, `api/schemas.py` alignment. |
| **2** | DLT OTP & Challenge Binding | TRAI PE/Header/Template registration, Redis HMAC OTP store, cryptographic `challenge_id <-> TelephonySession` binding. |
| **3** | Telecom Media Plane | CPaaS/SIP trunking + LiveKit/FreeSWITCH B2BUA -> 16 kHz PCM gRPC/WS bridge -> parity-fixed `StreamPipeline` + streaming Indic ASR + `DecisionFusionEngine`, signed webhooks, STIR/SHAKEN & 160x/CNAP metadata. |
| **4** | Mobile Native Phase 1 | `expo prebuild` + Config Plugins for Android `CallScreeningService` (`ROLE_CALL_SCREENING`) & iOS `CXCallDirectoryProvider` + `LiveCallerIDLookupProtocol`. |
| **5** | Mobile Native Phase 2 | Android `ROLE_DIALER` (`InCallService`), carrier CCF (`**004*`) provisioning + live probe, and Track B `CallKit` / `ConnectionService` Protected Callback bridge. |
