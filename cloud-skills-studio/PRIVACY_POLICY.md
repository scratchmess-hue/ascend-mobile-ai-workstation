# Privacy Policy — Cloud Skills Lab Studio

**Effective Date:** December 17, 2026  
**Package:** `com.cloudskills.labstudio`

## 1. Data Collection & Storage
Cloud Skills Lab Studio does **not** operate any remote tracking, analytics, advertising SDKs, or third-party telemetry servers.
- **Local Browser Data:** Bookmarks, browsing history, download metadata, and lab notes are stored strictly locally on your device in an app-private SQLite database (`cloud_skills_studio.db`).
- **Incognito Lab Sandbox:** Sessions launched in the Incognito Lab Window run in an isolated Chromium data directory (`:incognito` process) separate from your main browsing profile. Tapping **Burn & Wipe** deletes all cookies, web storage, form data, and cache from the Incognito partition.
- **Downloads:** Files you explicitly download are saved to your device's `Downloads/CloudSkillsLab/` folder via Android `MediaStore.Downloads`.

## 2. Third-Party Websites
When you sign in to `skills.google`, `accounts.google.com`, `console.cloud.google.com`, or other websites, your credentials and sessions are transmitted directly over HTTPS to those respective services. Cloud Skills Lab Studio never transmits your credentials to any external server.

## 3. Permissions Used
- `INTERNET` & `ACCESS_NETWORK_STATE`: Required to load web labs, Google Cloud Console, and Cloud Shell over HTTPS.
- No location, contacts, microphone-in-background, camera-in-background, SMS, or legacy external-storage permissions are requested.
