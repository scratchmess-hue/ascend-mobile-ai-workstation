# Play Store & Security Audit Readiness — Cloud Skills Lab Studio

- **Application ID:** `com.cloudskills.labstudio`
- **Target / Min SDK:** `targetSdkVersion = 35` (Android 15), `minSdkVersion = 28` (Android 9)
- **Signing:** Release keystore `cloud-skills-release.keystore` (RSA 2048-bit) with APK Signature Scheme v1 + v2 + v3 verified via Google `apksig`.
- **Gradle AAB Ready:** `settings.gradle.kts`, `build.gradle.kts`, `app/build.gradle.kts`, `app/proguard-rules.pro` included for Play Console `.aab` bundle builds (`./gradlew bundleRelease`).
- **Network & WebView Hardening:**
  - `usesCleartextTraffic="false"` + `network_security_config.xml` HTTPS-only enforcement.
  - `MIXED_CONTENT_NEVER_ALLOW`, `setAllowFileAccess(false)`, `setSafeBrowsingEnabled(true)`.
  - Main WebView & `:incognito` WebView (`setDataDirectorySuffix("incognito")`) strictly isolated at OS process boundary.
- **Scoped Storage Compliance:** All downloads use `MediaStore.Downloads` (`RELATIVE_PATH = Download/CloudSkillsLab`) on Android 10+; zero `WRITE_EXTERNAL_STORAGE` or `MANAGE_EXTERNAL_STORAGE` permission requests.
- **Data Safety Disclosure:** Zero third-party analytics/ad SDKs; local-only SQLite persistence; ephemeral `:incognito` wipe flow (`Burn & Wipe`).
