# Android Antigravity Omni

**Android Antigravity Omni** is a production-grade, multi-module native Android autonomous agent & mobile IDE fusing:

1. **Full-Device Autonomous Control ("Android Takeover"):** Dual-backend actuation prioritizing **Ghost Mode** (rootless **Shizuku** `UID 2000` + isolated **Virtual Displays** backed by `ImageReader` for parallel background app automation) with zero-ADB fallback to **Stock OS Accessibility + Notifications (`RemoteInput` inline reply) + `MediaProjection`**.
2. **Deep Two-Way Gemini Integration:**
   - **Gemini Computer Use (`environment: "mobile"`):** Continuous observe -> reason -> act -> verify loop over the Gemini Interactions API (`/v1/interactions`) with `enable_prompt_injection_detection: true`, `0..1000` coordinate denormalization, live `intent` streaming, and strict `safety_decision` (`require_confirmation` -> `safety_acknowledgement`) enforcement.
   - **Gemini 4 Live (`gemini-4-live`):** Bidirectional 16kHz/24kHz PCM voice + live JPEG screen-frame streaming with Proactive Video and `NON_BLOCKING` mid-execution steering.
   - **On-Device Gemini Nano 4 (`ML Kit GenAI Prompt API`):** Zero-latency local PII redaction, notification triage, voice-note structuring, and single-app routing with deterministic offline fallback.
   - **Outbound System Gemini Bridge (`androidx.appfunctions` / Android MCP):** Exposes `launchCodingMission`, `runDeviceAutomation`, `approvePendingArtifact`, and `summarizeActiveAgents` via `@AppFunction` plus an optional `VoiceInteractionService` / `ACTION_ASSIST` default digital assistant entry point.
3. **Full Antigravity Autonomous IDE Parity:** Parallel resumable Mission State Machine (`Room` + `WorkManager` + Foreground Service), typed Artifacts (`ImplementationPlan`, `CodeDiff` with per-hunk accept/reject & comments, `DeviceActionTrace`, `CommandLog`, `Walkthrough`), Dual-Runtime Coding Engine (Remote WebSocket/mTLS `/sandbox-daemon` + On-Device **Eclipse JGit** / Termux bridge), **Mobile-to-Mobile Remote APK Build & Ghost-Display Visual Verification**, and native **MCP Client + Authenticated Phone-MCP Server**.
4. **Defense-in-Depth Security & Hardware Kill-Switch:** 4-Tier Action Risk Policy Engine (`TIER_0_OBSERVE`..`TIER_3_CRITICAL`), Sensitive App Shield (banking, 2FA, password managers, `FLAG_SECURE`), Luhn-validated PII/Secret Redactor, Hardware-Backed Android Keystore AES-256-GCM Secret Vault, `BiometricPrompt` gate, and **Volume-Down double-press/hold + Floating HUD HALT** `<50ms` emergency kill-switch.

---

## Repository Structure

```text
android-antigravity-omni/
├── protocol/
│   ├── sandbox-protocol.schema.json
│   ├── phone-mcp-protocol.schema.json
│   ├── computer-use-mobile.schema.json
│   └── a2ui-compose.schema.json
├── sandbox-daemon/
│   ├── Dockerfile
│   ├── docker-compose.yml
│   ├── .env.example
│   ├── package.json
│   ├── tsconfig.json
│   ├── src/server.ts
│   └── test/sandbox-daemon.test.mjs
├── android-app/
│   ├── settings.gradle.kts
│   ├── build.gradle.kts
│   ├── gradle.properties
│   ├── gradle/libs.versions.toml
│   ├── app/                      # MainActivity (Adaptive Phone/Foldable/DeX), Foreground Service, Manifest
│   ├── core/model/               # Missions, Turns, Artifacts, ComputerUse, CoordinateDenormalizer, Security, Protocol
│   ├── core/database/            # Room DB, Entities, DAOs, OmniRepository, Checkpoints
│   ├── core/security/            # 4-Tier Risk Classifier, Sensitive App Shield, PII Redactor, Keystore Vault, Biometric Gate, Kill-Switch
│   ├── core/devicecontrol/       # DeviceActuator, Shizuku VirtualDisplaySessionManager, AccessibilityService, NotificationListener, 22-Tool Registry
│   ├── core/brain/               # Gemini Computer Use Mobile Loop, Gemini 4 Live WS, Multi-Provider Router, ML Kit Nano 4 Reflex Engine
│   ├── core/runtime/             # RemoteSandboxClient, LocalJGitWorkspaceRuntime, UnifiedDiffParser, MCP Client & Phone-MCP Server
│   ├── core/agent/               # UnifiedMissionOrchestrator, ArtifactEngine, CheckpointRollbackManager, WorkManager Resumer
│   ├── core/designsystem/        # Weightless Tactile OLED Theme, Hold-to-Confirm Pill, Omni-Capsule, A2UI Renderer, Floating HUD Overlay
│   ├── feature/orbit/            # Orbit Mission Control Screen
│   ├── feature/artifacts/        # Swipeable Artifact Review Inbox (Plans, Hunk Diffs, DeviceActionTrace Replay)
│   ├── feature/preview/          # Ghost Viewport Live Frame Stream, Annotation Ink Canvas, Pulse Logcat Drawer, Focus Lens
│   └── feature/platform/         # Android 16+ @AppFunction Exports, VoiceInteractionService, Glance 2x2/4x2 Widgets, Lock-Screen Notifications
├── tools/
│   ├── verify_omni.py            # Kotlin 2.3.10 K2 + Compose compiler + JUnit 5 full multi-module verifier
│   └── build_omni_apk.py         # Standalone on-device ARM64 D8 + AOSP AXML + apksig v1/v2/v3 APK compiler
└── dist/
    └── Android-Antigravity-Omni-v1.0.0.apk
```

---

## 1. Building & Installing the Android App

### Option A — Android Studio / Gradle (Full 13-Module Compose + Hilt + KSP Build)
Requires JDK 21+, Android SDK 36, and Gradle 9.x:
```bash
cd android-app
./gradlew testDebugUnitTest
./gradlew :app:assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

For a developer-signed release APK:
```bash
keytool -genkeypair -v -keystore omni-release.jks -storetype PKCS12 \
  -alias omni -keyalg RSA -keysize 2048 -validity 10000
./gradlew :app:assembleRelease \
  -Pandroid.injected.signing.store.file=../omni-release.jks \
  -Pandroid.injected.signing.key.alias=omni
```

### Option B — Direct On-Device Verification & Signed APK Build (Android ARM64 / VSCodroid)
```bash
python3 tools/verify_omni.py 6
python3 tools/build_omni_apk.py
```
This compiles all Kotlin modules with Kotlin 2.3.10 K2, runs all JUnit 5 suites, dexes with Google D8 9.6.1, zipaligns, signs with `apksig` (APK Signature Scheme v1 + v2 + v3), and outputs `dist/Android-Antigravity-Omni-v1.0.0.apk`.

---

## 2. Rootless Shizuku Setup (Ghost Mode Virtual Displays)

1. Install **Shizuku** (`moe.shizuku.privileged.api`) on the Android device.
2. Enable **Developer Options -> Wireless Debugging**.
3. Open Shizuku -> **Start via Wireless Debugging** -> Pair using the 6-digit pairing code.
4. Open **Android Antigravity Omni** -> tap **Authorize Shizuku** (grants `moe.shizuku.manager.permission.API_V23`).
5. Omni automatically upgrades `TieredDeviceActuatorRouter` from Backend B (Stock Accessibility) to **Backend A (`SHIZUKU_VIRTUAL_DISPLAY`)**, allowing isolated `1080x2400` Virtual Display sessions while you keep using your phone uninterrupted.

---

## 3. Stock OS Permissions & Emergency Kill-Switch Setup

If Shizuku is not running (or to enable the hardware Volume-Down kill-switch and inline notification replies):
- **Accessibility Service:** Settings -> Accessibility -> Installed Apps -> Enable **Antigravity Omni Control Engine**.
  - **Emergency Kill-Switch:** Double-press **Volume-Down** (within 450ms) or hold **Volume-Down** (>750ms) at any time to immediately halt all coroutines and touch gestures within 50ms.
- **Notification Listener:** Settings -> Notifications -> Notification Access -> Enable **Antigravity Omni Notification Bridge** (enables headless `RemoteInput` inline replies).
- **Floating HUD Overlay:** Settings -> Apps -> Special App Access -> Display over other apps -> Allow **Antigravity Omni**.
- **Optional Default Digital Assistant:** Settings -> Apps -> Default apps -> Digital assistant app -> **Antigravity Omni Assistant**.

---

## 4. Gemini API, ML Kit Nano 4 & Android 16+ AppFunctions Registration

1. **Gemini API Key:** Obtain a key from Google AI Studio and save it inside the app's **Keystore Vault** (stored under alias `gemini_api_key`, AES-256-GCM hardware-backed StrongBox/TEE — never stored in plaintext or Git).
2. **Models Used:**
   - Interactive mobile control (`computer_use`, `environment: "mobile"`): `gemini-4-hydrogen`
   - Complex coding / multi-app planning: `gemini-4-carbon` / `gemini-4-neon`
   - High-frequency loops: `gemini-3.5-flash-lite`
   - Real-time bidirectional voice + screen streaming: `gemini-4-live`
   - Private on-device reflexes (PII redaction, triage, routing): ML Kit GenAI Prompt API (`Gemini Nano 4` via AICore, automatic offline fallback on unsupported hardware).
3. **Android 16+ AppFunctions / Connected Apps Console:**
   - KSP (`androidx.appfunctions:appfunctions-compiler`) compiles `@AppFunction` metadata from `OmniAppFunctions.kt` into `app_functions_schema.xml`.
   - Register your signing certificate SHA-256 and package `com.antigravity.omni` in the Google Play / Android AppFunctions Connected Apps console so System Gemini can invoke `launchCodingMission`, `runDeviceAutomation`, `approvePendingArtifact`, and `summarizeActiveAgents`.

---

## 5. Docker Remote Sandbox Daemon & Phone-MCP Deployment

### Deploying `/sandbox-daemon`
```bash
cd sandbox-daemon
cp .env.example .env
# Edit .env and set a strong random SANDBOX_TOKEN
docker compose up -d --build
```
Run the daemon integration test suite locally:
```bash
node --test test/sandbox-daemon.test.mjs
```
When exposing beyond `127.0.0.1`, tunnel over **Tailscale** or **SSH port forwarding** (`ssh -R 8787:127.0.0.1:8787 user@host`) or enable mTLS via `TLS_CERT_PATH`, `TLS_KEY_PATH`, and `TLS_CA_PATH`.

### Connecting Desktop Clients to Phone-MCP
Enable **Phone-MCP Server** in Antigravity Omni (default `127.0.0.1:8788/mcp`, forward via `adb forward tcp:8788 tcp:8788`) with the bearer token stored in Keystore alias `phone_mcp_bearer_token`. Desktop Antigravity, Claude, or Gemini MCP clients can then call `tools/list` and `tools/call` across all 22 security-gated Android device tools.
