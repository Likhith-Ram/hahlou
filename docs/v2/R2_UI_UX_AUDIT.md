# Hahlou Mobile App (`mobile/`) — Senior UI/UX & Engineering Audit (`feat/hahlou-v2`)

**Auditor Role:** Senior Mobile UI/UX Designer & Client Systems Reviewer  
**Target Scope:** `c:\dev\Hahlou\mobile\` on branch `feat/hahlou-v2` (including all 12 uncommitted modified files and 1 untracked `components/HahlouLogo.tsx` from the Pixel Blue · Borderless Tonal refactor)  
**Mode:** Strictly read-only audit — zero edits performed inside `c:\dev\Hahlou\`

---

## 1. Audit Scope & Navigation Map

### 1.1 Files Audited
Every screen, layout, component, context, service, and config file in `mobile/` was inspected directly:
- **Config & Entry:** `mobile/app.json`, `mobile/package.json`, `mobile/tsconfig.json`
- **Root & Stack Routes:** `mobile/app/_layout.tsx`, `mobile/app/onboarding.tsx`, `mobile/app/call-detail.tsx`, `mobile/app/modal.tsx`, `mobile/app/+not-found.tsx`, `mobile/app/+html.tsx`
- **Tab Routes:** `mobile/app/(tabs)/_layout.tsx`, `mobile/app/(tabs)/index.tsx`, `mobile/app/(tabs)/contacts.tsx`, `mobile/app/(tabs)/keypad.tsx`, `mobile/app/(tabs)/analyze.tsx`, `mobile/app/(tabs)/monitor.tsx`, `mobile/app/(tabs)/settings.tsx`, `mobile/app/(tabs)/history.tsx`
- **Design System, State & Services:** `mobile/constants/Colors.ts`, `mobile/context/AppContext.tsx`, `mobile/services/api.ts`, `mobile/services/contacts.ts`
- **Components:** `mobile/components/EditorialChrome.tsx`, `mobile/components/HahlouLogo.tsx`, `mobile/components/VerdictBanner.tsx`, `mobile/components/MetricCard.tsx`, `mobile/components/StatusDot.tsx`, `mobile/components/Themed.tsx`, `mobile/components/StyledText.tsx`, `mobile/components/EditScreenInfo.tsx`, `mobile/components/ExternalLink.tsx`, `mobile/components/useColorScheme.ts`
- **Backend Contract Cross-Check:** `api/main.py`, `api/routes/otp.py`, `api/security.py`

### 1.2 Screen & Route Map (`feat/hahlou-v2`)

```text
Root Stack (mobile/app/_layout.tsx)
├── (tabs) [headerShown: false, anchor] (mobile/app/(tabs)/_layout.tsx)
│   ├── index        → "Recents"  (Redirects to /onboarding if !hasSeenOnboarding)
│   ├── contacts     → "Contacts" (Tap row → /(tabs)/monitor; phone icon → tel:)
│   ├── keypad       → "Keypad"   (Green button → tel:)
│   ├── analyze      → "Check"    (DocumentPicker → POST /analyze + optional OTP)
│   ├── settings     → "Settings" (Theme, local user, languages, contacts, backend URL)
│   ├── monitor      → [HIDDEN: href: null, tabBarStyle: { display: 'none' }]
│   │                   Only reachable by tapping a contact row in contacts.tsx
│   └── history      → [HIDDEN: href: null] <Redirect href="/(tabs)" />
├── onboarding       → [fullScreenModal, headerShown: false] 3-step setup flow
├── call-detail      → [modal, "Call Report"] Post-call / scan detail view
├── modal            → [modal] Untouched Expo starter template (EditScreenInfo)
└── +not-found       → Untouched Expo starter 404 screen
```

### 1.3 Design System Transition State
The `feat/hahlou-v2` working tree is **halfway through a visual migration** from an older dark/bordered aesthetic (`v1`) to Google Phone–inspired **Pixel Blue · Borderless Tonal** (`v2`):
- **Migrated to v2 (uncommitted):** `Colors.ts` (`palette.light` / `palette.dark`), `(tabs)/_layout.tsx` (M3 pill indicators, borderless bar), `index.tsx`, `contacts.tsx`, `keypad.tsx`, `analyze.tsx`, `monitor.tsx`, `settings.tsx`, `onboarding.tsx`, `EditorialChrome.tsx`, `HahlouLogo.tsx`.
- **Stuck on v1 / Expo starter (committed):**
  - `app/call-detail.tsx` still uses `borderWidth: 1` cards, `radius.sm` rectangular buttons, `SpaceMono` labels, and `outlineVariant` hairlines.
  - `components/VerdictBanner.tsx`, `components/MetricCard.tsx`, and `components/StatusDot.tsx` import static dark-only aliases (`surface`, `text`, `risk`, `verdict`, `status` = `palette.dark`), use `borderWidth: 1`, and render emoji verdicts (`🤖`, `⚠️`, `✅`) — though they are currently orphaned (not imported by v2 screens).
  - `app/modal.tsx`, `app/+not-found.tsx`, `app/+html.tsx`, `components/Themed.tsx`, and `components/EditScreenInfo.tsx` remain raw Expo boilerplate.
  - `app.json` still locks `"userInterfaceStyle": "dark"` and uses v1 dark-green splash `#0F1412` rather than Pixel Blue `#131314` / `#F8F9FA`.
  - Iconography is inconsistent across tabs: `_layout.tsx`, `index.tsx`, `contacts.tsx`, and `keypad.tsx` use `expo-symbols` (`SymbolView`), whereas `analyze.tsx`, `monitor.tsx`, and `settings.tsx` hand-roll inline `react-native-svg` paths.

---

## 2. Section A — Concrete Errors & Edge-Case Flaws

### A1. Android & Web Audio Screening Is Completely Disabled in `monitor.tsx`
- **Where:** `mobile/app/(tabs)/monitor.tsx` — `WAV_RECORDING_OPTIONS` (lines 43–67) and `startCallSession` (lines 293–298).
- **Flaw:** `WAV_RECORDING_OPTIONS` configures Android to record `.m4a` (`mpeg4` / `aac`) and Web to record `audio/webm`. Because `api/main.py` (`POST /analyze`, lines 341 & 368–375) explicitly rejects `.m4a`, `.aac`, `.webm`, and `.weba` with `HTTP 415 Unsupported Media Type`, `startCallSession()` short-circuits on Android and Web:
  ```ts
  if (Platform.OS === 'android' || Platform.OS === 'web') {
    setPlatformNote('Mobile OS rules limit direct SIM-call audio capture in Expo Go...');
    return;
  }
  ```
- **Impact:** On Android (the primary target for a Google Phone–style dialer) and Web, `recordLoop()` **never runs**, microphone permission is never even requested, `chunksAnalyzed` stays `0`, and `latestProbAi` stays `0` for the entire call check.

### A2. 15-Second Check Never Auto-Stops & Shows a False-Safe Green Banner When Zero Audio Was Checked
- **Where:** `mobile/app/(tabs)/monitor.tsx` — `checkComplete` / `isCalmSafe` (lines 173–177), `startCallSession` interval (lines 279–281), `recordLoop` (lines 222–264), and safe banner (lines 490–498).
- **Flaw:**
  1. `timerRef` increments `elapsedSec` every 1,000 ms with no stop condition at `CHECK_WINDOW_SEC = 15`. On iOS, `recordLoop()` continues recording and uploading 3-second WAV chunks to `POST /analyze` indefinitely past 15s until the user manually taps `"End call"` (or hits the backend's 30 req/60s rate limit).
  2. `isCalmSafe` is computed solely as `isMonitoring && checkComplete && !isFlaggedAi && tier === 'MONITOR'`. When `elapsedSec >= 15`, `monitor.tsx` displays a green confirmation banner: **"Voice sounds natural — No AI voice cues detected during the 15-second check"** — even on Android/Web where **zero audio clips were analyzed**, when mic permission was declined, or when the backend returned network/auth errors (`statusError` set, `latestScore === 0`).
  3. This directly contradicts `endAndSaveSession` (lines 200–204), which writes `'Check ended (no audio captured)'` into `LocalCallSession.alertTitle` when `chunksAnalyzed === 0 && !transcript.trim()`.

### A3. Chunks Uploaded During a Single Call Pollute `RecentsScreen` as Duplicate Scan Rows
- **Where:** `mobile/app/(tabs)/monitor.tsx` (`recordLoop`, line 239) + `api/main.py` (`POST /analyze`, lines 422–436; `GET /api/history`, lines 599–613) + `mobile/app/(tabs)/index.tsx` (`feedItems`, lines 138–178).
- **Flaw:** Every 3-second chunk in `monitor.tsx` calls `detectAudio(...)` (`POST /analyze`), and `api/main.py` persists a separate `AudioScan` database row for every chunk (`chunk_1735...wav`). When the user finishes a 15-second call, `monitor.tsx` saves 1 `LocalCallSession` locally, and `RecentsScreen` merges `callSessions` with `getHistory(50, 0)`.
- **Impact:** One 15-second call produces **1 `Protected call` row + up to 5 separate `scan_<id>` rows** in `Recents` (and because SQLite `AudioScan.id` is an auto-incrementing integer, `api/main.py` line 605 `f"scan_{str(scan.id)[:8]}"` renders cryptic titles like `"scan_1"`, `"scan_2"`, `"scan_3"`).

### A4. `RecentsScreen` Confuses Risk Score with Confidence & Masks Auth/DB Failures
- **Where:** `mobile/app/(tabs)/index.tsx` (`loadFeed`, lines 118–130; `fromScans`, lines 155–171) + `mobile/services/api.ts` (`API_KEY`, line 34; `checkHealth`, line 307).
- **Flaws:**
  1. `loadFeed()` runs `Promise.all([checkHealth(), getHistory(50, 0).catch(() => null)])`. Because `checkHealth()` is unauthenticated (`GET /api/health`) while `getHistory()` requires `X-API-Key`, any `401 Unauthorized` (e.g., in a release build where `api.ts` line 34 sets `API_KEY = ''` if `EXPO_PUBLIC_API_KEY` is unset) or `500` error is silently swallowed by `.catch(() => null)`. `offline` remains `false`, and the user sees `"No recent calls or scans"` with zero error message.
  2. `fromScans` sets `score: Math.round(e.confidence_pct)` (`index.tsx` line 168), whereas `api/main.py` line 607 stores `impersonation_risk_score` (0–100 AI risk) in the `confidence_pct` field — conflating AI probability with classification confidence.
  3. `fromScans` items omit `phone`, turning the trailing row icon into `chevron.right`, while `fromCalls` items render `phone.fill` (tapping triggers `tel:`), creating inconsistent row actions in the same list.

### A5. `SettingsScreen` Server Test Gives False "Ready to check" Status Without Validating API Key
- **Where:** `mobile/app/(tabs)/settings.tsx` (`handleSaveAndTest`, lines 71–95) + `mobile/services/api.ts` (`checkHealth`, line 307).
- **Flaw:** `handleSaveAndTest()` only calls `checkHealth()` (`GET /api/health`), which bypasses `require_api_key` on the backend. Even if `API_KEY` is missing or mismatched (causing `/analyze`, `/api/context/analyze`, and `/api/history` to fail with `401`), Settings reports green **`Online · Connected · Ready to check`**. Moreover, `serverOk` defaults to `null`, so Settings displays no server status at all until the user manually taps `"Save & test"`.

### A6. `analyze.tsx` Prevents Re-Analysis After Editing Transcript & Uses Fragile Extension Filtering
- **Where:** `mobile/app/(tabs)/analyze.tsx` (`pickFile`, lines 135–137; primary button `onPress`, line 394).
- **Flaws:**
  1. Once `result` is populated, the primary button switches to `"Check another file"` (`onPress={result ? pickFile : ...}`). If the user edits the `"Optional phrase from caller"` input after viewing a result, **there is no button to re-run analysis on the already-selected file with the new phrase**.
  2. `pickFile()` only blocks `ext === 'm4a' || ext === 'aac' || ext === 'webm'` by filename suffix. It misses `.weba` (which `api/main.py` line 341 rejects with 415) and fails to inspect `asset.mimeType` when a document provider returns a content URI without an extension.

### A7. India-Only Phone Normalization & Multi-Number Contact Truncation
- **Where:** `mobile/context/AppContext.tsx` (`normalizePhone`, line 59) + `mobile/services/contacts.ts` (`fetchDeviceContacts`, lines 36–46).
- **Flaws:**
  1. `normalizePhone` (`raw.replace(/[^\d+]/g, '').replace(/^\+?91(?=\d{10}$)/, '')`) only handles `+91` / `91` prefixes and fails on Indian trunk-prefix `0` numbers (`09876543210` keeps its leading `0` and fails to match `+919876543210`) as well as non-Indian international numbers.
  2. `fetchDeviceContacts` only extracts `r.phones?.[0]?.number?.trim()` (dropping secondary/mobile numbers on contacts with multiple numbers) and silently caps at `limit: 500`.
  3. `contacts.tsx` (`useFocusEffect`, lines 86–90) re-fetches all 500 contacts from the native bridge on every tab focus, causing repeated bridge work and list flicker.

### A8. `app.json` Forces Dark System Appearance, Breaking "System" Light Mode & Splash Cohesion
- **Where:** `mobile/app.json` (lines 8, 39) vs. `mobile/context/AppContext.tsx` (`DEFAULT_STATE.themeMode: 'system'`, line 49) & `mobile/app/+html.tsx` (lines 28–36).
- **Flaw:** `app.json` sets `"userInterfaceStyle": "dark"`, which forces iOS/Android native appearance to dark even when the user's OS is in light mode — undermining the `"System"` option in `settings.tsx`. Additionally, `expo-splash-screen` uses `#0F1412` (v1 dark green) and `+html.tsx` uses `#fff` / `#000` instead of Pixel Blue `#F8F9FA` / `#131314`.

### A9. Design Token Collisions, Unused Semantic Tokens & Cross-Platform `Alert` Failures
- **Where:** `mobile/constants/Colors.ts` (lines 28–32, 61–65, 92–96, 101), `mobile/app/(tabs)/index.tsx` (lines 107–110), `keypad.tsx` (lines 34–35), `analyze.tsx` (lines 111–114), `monitor.tsx` (lines 146–149), `settings.tsx` (line 60), `call-detail.tsx`, `VerdictBanner.tsx`, `MetricCard.tsx`, `StatusDot.tsx`.
- **Flaws:**
  1. `Colors.ts` defines `callGreen`, `onCallGreen`, `warnContainer`, `dangerContainer`, `navIndicator`, `navBackground` on `AppPalette`, yet every screen ignores `colors.callGreen` / `colors.warnContainer` / `colors.dangerContainer` and re-hardcodes raw hex values (`#6DD58C`, `#146C2E`, `#3A2E14`, `#FEF7E0`, `#411818`, `#FCE8E6`) inline.
  2. `Colors.ts` exports `colors = palette.dark`, `surface`, `text`, `risk`, `verdict`, `status` pinned permanently to dark mode. `VerdictBanner.tsx`, `MetricCard.tsx`, and `StatusDot.tsx` consume those dark-only tokens and use `borderWidth: 1` + emoji icons, clashing with Pixel Blue light mode if reused.
  3. `call-detail.tsx` retains v1 bordered cards (`borderWidth: 1`), sharp `radius.sm` primary button, and expects `sessionId` or sparse URL params (`title`, `subtitle`, `score`, `tier`, `verdict`, `timestamp`). Scans opened from `Recents` omit `evidenceChips`, `transcript`, `guidance`, and `audioUri` — leaving the modal mostly empty, while `LocalCallSession` sessions print a raw `file://` path string (`audioUri`, lines 187–188) with no playback control.
  4. `analyze.tsx` (lines 176–201) and `monitor.tsx` (lines 325–330) rely on `Alert.alert(...)`, which is a silent no-op in `react-native-web`.
  5. `monitor.tsx` never checks `isTrustedPhone(calleeNumber)` or passes `caller_is_trusted` to the backend, and `settings.tsx` never passes the selected language to `/analyze?language=...`.
  6. `onboarding.tsx` Step 2 (line 197) sets `keyboardType="email-address"` on `"Phone or email"`, making phone number entry awkward, and accepts any 1-character string.

---

## 3. Section B — Frustrating User-Experience Flows

### B1. The Core Dialer Paradox: Native `tel:` Handoff Bypasses All Protection
- The 5-tab navigation (`Recents`, `Contacts`, `Keypad`, `Check`, `Settings`) and Google Phone styling train the user to treat Hahlou as their **dialer**.
- However, tapping the green Call button on `Keypad`, the phone icon on `Recents`, or the phone icon on `Contacts` executes `Linking.openURL('tel:...')` — **immediately ejecting the user into the stock OS Phone app**. Those calls receive **zero** voice screening, **zero** transcript checking, and **zero** post-call logging inside Hahlou. Users assume they are protected because they dialed from Hahlou, when in reality they got none.

### B2. Hidden `monitor` Tab Reachability & Unpredictable Contact Row Tap
- `monitor.tsx` (`href: null`) is invisible in the tab bar. Across the entire `mobile/` codebase, the **only** entry point to `/(tabs)/monitor` is **tapping the body of a contact row in `contacts.tsx` (line 260)**.
- **Result:**
  - A user who types an **unknown number** on `Keypad` — the single highest-risk scam scenario — has **no way** to start a 15s check on that number.
  - A user tapping a recent entry in `Recents` goes to `call-detail` (not `monitor`), and tapping the phone icon goes to `tel:`.
  - In `contacts.tsx`, tapping a contact's name unexpectedly launches an active-call check screen (`monitor`) instead of a contact card, with no label explaining that tapping the row starts screening while tapping the phone icon places an unscreened OS call.

### B3. Mid-Call Manual Transcript Typing Under Stress (`monitor.tsx`)
- Asking a user in the middle of an urgent/coercive scam call to hold a conversation, switch into Hahlou, type what the caller is saying into a multiline `TextInput` (`"What is the caller saying?"`), and press `"Check phrase now"` — especially on Android where live audio capture is disabled — imposes extreme cognitive and motor friction. Without speech-to-text or quick-tap scam-cue chips, virtually no real user can execute this flow during a live call.

### B4. Voice-Note Format Dead-Ends in `Check` (`analyze.tsx`)
- Real-world voice notes from iPhone Voice Memos, Android Sound Recorder, and WhatsApp are overwhelmingly saved as `.m4a`, `.aac`, `.ogg`/`.opus`, or `.3gp`. `analyze.tsx` immediately rejects `.m4a`/`.aac`/`.webm` after the user browses their file picker, with no in-app mic recorder fallback and no guidance on how to convert or record inside the tab.
- Additionally, selecting a file requires a 2-step flow (`Pick audio file` -> `Check selected file`), and after seeing a result, changing the optional phrase forces the user to re-pick the file from scratch.

### B5. Dead-End Alert Buttons ("Flag & block" / "Warn trusted contact")
- When AI speech is detected (`analyze.tsx` / `monitor.tsx`), Hahlou escalates to high-urgency red CTAs (`"AI voice detected — Flag & block"`, `"Warn trusted contact"`). Tapping them reveals **no actual blocking, no database flagging, and no message/call composer** — just modal `Alert` popups instructing the user to manually open their Phone app or call a relative themselves. Facing a dead-end instructional popup right after a red emergency CTA breaks user trust at the peak moment of anxiety.

### B6. Three-Step Onboarding Gate & Confusing Guest/Local Profile Model
- Launching the app redirects immediately to a 3-step `fullScreenModal` (`onboarding.tsx`):
  1. Step 1 asks users to read a multi-paragraph OS audio-restriction disclaimer before they can even see the app.
  2. Step 2 asks for `"Full name"` and `"Phone or email"` for a strictly local `AsyncStorage` object that provides no sync, no auth, and no caller verification.
  3. Step 3 asks for Contacts access while presenting a bullet point explaining Truecaller's lack of a public API.
- Meanwhile, `Settings` `"Clear saved call reports"` deletes local `callSessions` without clearing server `AudioScan` history, so `Recents` immediately repopulates with orphaned `scan_*` rows on focus.

### B7. Accessibility & Cognitive Load Friction
- **Nested Touch Targets (`contacts.tsx` lines 255–342):** Each contact row wraps a full-row `Pressable` (`monitor`), an inner `Trust` pill `Pressable`, and a `Call` icon `Pressable`. VoiceOver/TalkBack focus order is cluttered and mis-taps near the pill trigger the wrong mode.
- **Unexplained Score Semantics:** `monitor.tsx` shows `0 / 100`, `0s / 15s`, `15s left`, and `0 audio clips checked` simultaneously; `Recents` shows `Likely AI · 85` without indicating whether `85` is risk, AI probability, or confidence.
- **No Live Screen-Reader Announcements:** Neither `analyze.tsx` nor `monitor.tsx` sets `accessibilityLiveRegion` on high-risk verdict transitions.

---

## 4. Section C — Itemized Unnecessary or Arrogant-Feeling Options & Buttons

| # | Control / Option (Exact Label) | File & Location | Current Behavior | Why It Feels Unnecessary, Performative, or Arrogant | Recommendation |
|---|---|---|---|---|---|
| 1 | **Interactive Logo (`<HahlouWordmark />`)** (`"Tap logo to preview call state"` / `"Screening incoming signal…"` / `"Protected bridge active"`) | `onboarding.tsx:87`, `components/HahlouLogo.tsx:76-270` | Tapping the brand wordmark cycles fake `idle` / `ringing` / `connected` animations and prints `"Protected bridge active"` in monospace. | Treats the brand logo as a self-indulgent toy on the welcome screen and falsely claims `"Protected bridge active"` when no call bridge exists. | **Remove interactivity & fake status text** (`interactive={false}`, `showStatus={false}`). |
| 2 | **`Secondary OTP check` (`Open` / `Send`)** | `analyze.tsx:422-471` | Expands a phone field after an offline clip check and hits `/api/otp/send`, displaying `"Verification check logged on your server (demo SMS mode)."` | Exposes unfinished `"demo SMS mode"` scaffolding in a consumer UI, has no verify step (`/api/otp/verify` unwired), and makes no sense on a pre-recorded file upload. | **Remove** from `analyze.tsx`; introduce real OTP challenge only inside a live verified-caller workflow. |
| 3 | **`AI voice detected — Flag & block`** | `analyze.tsx:325-336`, `176-194` | Red primary button that shows two `Alert`s and tells the user: *"Block the number in your Phone app if needed."* | Performative emergency button: promises to block a caller, does nothing on-device or on-server, and offloads the work back onto the user. | **Remove fake block action** until native `CallScreeningService` / `CXCallDirectoryProvider` blocking exists; replace with local `"Mark as scam"` + Share warning. |
| 4 | **`Warn trusted contact` button** | `analyze.tsx:338-348`, `monitor.tsx:586-599` | Pops an `Alert` lecturing the user to *"Call or message a trusted family member or friend directly."* | Patronizing UX: turns an urgent safety action button into an obvious lecture instead of dialing/messaging a trusted contact or opening OS Share. | **Replace** with direct `tel:`/`sms:` to a saved trusted contact or `Share.share(...)`; remove if no trusted contact is set. |
| 5 | **Static `Languages` chips (`Hindi`, `Tamil`, `Telugu`, `English`)** | `settings.tsx:48, 250-269` | Renders 4 pill chips styled like selectable controls that do nothing on tap and are never sent to `/analyze?language=...`. | Fake interactive pills used as self-congratulatory feature boasting inside Settings; misleads users who tap them to switch detection language. | **Make genuinely selectable** (persisted & sent to `/analyze?language=...`) or **replace with plain non-pill text**. |
| 6 | **Local `Set up your profile` (`Full name` / `Phone or email`) & `Account` (`Using as Guest` / `Sign out`)** | `onboarding.tsx:147-247`, `settings.tsx:204-242` | Collects name and phone/email purely into local `AsyncStorage` to display a 2-letter avatar circle; offers `"Sign out"` in Settings. | Cargo-cult account creation: asks for personal PII and presents `"Sign out"` without any authentication, cloud sync, or identity verification. | **Remove from onboarding** until real auth (JWT + OTP per R3) exists; keep optional local display name only if needed. |
| 7 | **Truecaller API excuse bullet** (`"External spam databases like Truecaller do not offer a public import API."`) | `onboarding.tsx:269-271` | Shown as a prominent bullet inside Step 3 of first-run onboarding. | Sounds defensive and developer-centric—making excuses about competitor APIs before the user has even entered the app. | **Remove** from onboarding (keep concise copy about importing device contacts only). |
| 8 | **`Backend URL` override card (`Use your PC Wi-Fi address or cloud endpoint`, `Save & test`, `Reset`)** | `settings.tsx:296-393` | Exposed prominently to all users in main Settings with raw `http://10.0.2.2:8000` input. | Signals an unfinished local developer build rather than a consumer safety tool; invites accidental breakage by normal users. | **Move** behind a hidden Developer/Diagnostics sub-panel (only visible in `__DEV__` or via version-tap). |
| 9 | **Header Avatar Shortcut (`U`) in Search Bars** | `index.tsx:256-269`, `contacts.tsx:147-160` | Circular initial button inside both search bars that simply opens `Settings`. | Duplicates the permanently visible `Settings` tab directly below; imitates Google's account switcher without having multi-account support. | **Remove** from search bars until real multi-account/profile switching exists. |
| 10 | **`Check phrase now` manual stenography box** | `monitor.tsx:519-551` | Asks a user mid-call to manually type the caller's words and tap `"Check phrase now"`. | Out of touch with live-call panic; forces the user to manually transcribe speech because the app lacks STT. | **Replace with 1-tap scam-cue chips** (*"Asked for OTP"*, *"Demanded money"*, *"Claimed authority"*) + optional collapsed note. |
| 11 | **Per-row `Trust` / `Trusted` toggle in `ContactsScreen`** | `contacts.tsx:286-314` | Places a pill button on every contact row, yet `trustedPhones` is ignored by `monitor.tsx`, `analyze.tsx`, and `Recents`. | Busywork / security theater: asks users to curate a trust list that does not affect screening or alerts. | **Wire `isTrustedPhone` into screening & fusion** first, and move the toggle into a contact detail sheet/long-press menu. |
| 12 | **Orphaned Template & Redirect Routes (`modal.tsx`, `history.tsx`, `EditScreenInfo.tsx`)** | `app/modal.tsx`, `app/(tabs)/history.tsx`, `components/EditScreenInfo.tsx` | `modal.tsx` renders Expo's *"Open up the code for this screen"* starter text; `history.tsx` is a blank redirect stub. | Careless dev leftovers reachable via deep links (`hahlou://modal`), eroding product polish. | **Remove** `modal.tsx`, `EditScreenInfo.tsx`, and unused v1 components (`VerdictBanner`, `MetricCard`, `StatusDot`). |
| 13 | **`Replay onboarding` & local-only `Clear saved call reports`** | `settings.tsx:398-439` | `"Replay onboarding"` re-gates the app; `"Clear saved call reports"` wipes local calls while server scans stay in `Recents`. | Half-clearing history confuses users when `scan_*` items immediately reappear; `"Replay onboarding"` is rarely needed as a top-level setting. | **Make Clear History unified** (or explicitly labeled Local vs Server) and demote/remove `"Replay onboarding"`. |

---

## 5. Prioritized Redesign Recommendations (Written Plan Only)

### P0 — Fix Broken Core Flows & Trust Violations
1. **Unblock Cross-Platform Audio Checks (`monitor.tsx`, `analyze.tsx`, Backend):** Either record/transcode PCM WAV (or 16 kHz PCM chunks) consistently on Android & iOS via a native/prebuild audio pipeline, or add server-side `ffmpeg`/AAC/Opus decoding for `.m4a`/`.webm` so Android `monitor.tsx` and WhatsApp/Voice-Memo uploads in `analyze.tsx` actually work.
2. **Eliminate False-Safe Results & Unbounded Timers (`monitor.tsx`):** Auto-stop the 15s check cleanly at `15s`, show an explicit `"Insufficient audio — no speech analyzed"` neutral state whenever `chunksAnalyzed === 0` and no phrase cues were entered (never green `"Voice sounds natural"`), and stop background chunk uploads once the check window finishes.
3. **Group Call Chunks & Deduplicate `Recents`:** Associate live chunks with a single `call_session_id` (or `TelephonySession` record) instead of creating 5 standalone `scan_<id>` rows per 15s call in `Recents`.
4. **Make Screening Reachable Where Users Dial:** Add a direct `"Screen / Check"` action alongside `"Call"` on `Keypad` (especially for unknown numbers) and `Recents`, rather than hiding `monitor.tsx` exclusively behind `Contacts` row taps.
5. **Remove Fake Dead-End Actions:** Replace the `Alert`-only `"Flag & block"`, `"Warn trusted contact"`, and `"Secondary OTP check"` controls with real OS integrations (`Share.share`, `tel:`/`sms:` to a selected trusted contact) or remove them until native blocking/SMS OTP verification is implemented.

### P1 — Unify Design System & Fix Data/State Edge Cases
6. **Complete the Pixel Blue · Borderless Tonal Migration:** Update `call-detail.tsx` (borderless tonal cards, `radius.full` primary pill, audio playback/share actions, full scan details) and `+not-found.tsx`; remove `modal.tsx`, `EditScreenInfo.tsx`, and dead v1 dark-only `VerdictBanner.tsx`, `MetricCard.tsx`, `StatusDot.tsx`. Update `app.json` (`userInterfaceStyle: "automatic"`, splash `#131314`) and `+html.tsx`, and read `colors.callGreen` / `colors.warnContainer` / `colors.dangerContainer` from `Colors.ts` instead of duplicating hex strings across 5 files.
7. **Fix `analyze.tsx` Re-Analysis & Language Selection:** Allow re-running analysis when the user edits the phrase input after a result without forcing them to re-pick the file; make `Settings` language selection real and pass it to `/analyze?language=...`.
8. **Fix Auth Visibility, Phone Normalization & Contact Caching:** Surface `401`/server errors distinctly from `"Offline"` in `Recents` and `Settings`; normalize E.164 and Indian `0`-prefixed numbers properly in `AppContext.normalizePhone`; support multiple phone numbers per contact in `contacts.ts`; cache loaded contacts instead of re-querying 500 records on every tab focus; wire `isTrustedPhone` into screening risk fusion.
9. **Replace Live-Call Stenography with Quick Scam-Cue Chips:** Until streaming STT is wired, replace the prominent mid-call typing box in `monitor.tsx` with 1-tap cue chips (*"Asked for OTP"*, *"Urgent transfer"*, *"Police/bank claim"*) and collapse free-text behind an optional `"Add detail"` toggle.

### P2 — Polish, Copy Restraint & Accessibility
10. **Streamline Onboarding & De-Clutter Chrome:** Remove the interactive toy wordmark state (`"Protected bridge active"`), remove local-only profile creation from onboarding, remove the Truecaller API excuse, move `Backend URL` into a hidden Developer/Diagnostics drawer, and remove the redundant `U` avatar shortcut from `Recents` and `Contacts` search bars.
11. **Accessibility & Readability:** Flatten nested `Pressable` targets in `contacts.tsx` (use a single row action + overflow/detail sheet), add `accessibilityLiveRegion="polite"` for verdict transitions in `analyze.tsx` and `monitor.tsx`, and label scores consistently (`"85 / 100 risk"` instead of mixing confidence and risk scores).
