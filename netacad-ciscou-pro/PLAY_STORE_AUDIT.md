# Play Store & Security Audit Readiness — NetAcad & CiscoU Pro

- **Application ID:** `com.netacad.ciscoupro`
- **Target / Min SDK:** `targetSdkVersion = 35`, `minSdkVersion = 28`
- **Signing:** Release keystore `netacad-pro-release.keystore` (RSA 2048-bit), APK Signature Scheme v1 + v2 + v3 verified via Google `apksig`.
- **Gradle AAB Ready:** `settings.gradle.kts`, `build.gradle.kts`, `app/build.gradle.kts`, `app/proguard-rules.pro` included for Play Console `.aab` bundle builds.
- **Security & Scoped Storage:** `usesCleartextTraffic="false"`, HTTPS-only `network_security_config.xml`, `MIXED_CONTENT_NEVER_ALLOW`, `setAllowFileAccess(false)`, `MediaStore.Downloads` scoped storage, and `:incognito` process isolation.
