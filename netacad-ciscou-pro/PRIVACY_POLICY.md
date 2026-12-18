# Privacy Policy — NetAcad & CiscoU Pro

**Effective Date:** December 17, 2026  
**Package:** `com.netacad.ciscoupro`

## 1. Local-First Data & Zero Tracking
NetAcad & CiscoU Pro contains **no** analytics, ad networks, or remote telemetry SDKs.
- Bookmarks, browsing history, study notes, and download logs are stored locally in `netacad_ciscou_pro.db`.
- Gemini Packet Studio runs 100% locally on your device. Exported `.gpts.json` topologies and downloaded lab files (`.pka`, `.pkt`, `.pdf`, `.cfg`) are saved exclusively to `Downloads/NetAcadPro/` via Android `MediaStore.Downloads`.
- Incognito Sandbox tabs run in an isolated `:incognito` process (`WebView.setDataDirectorySuffix("incognito")`) and are wiped when you tap **Burn & Exit**.

## 2. Third-Party Authentication
Signing into `netacad.com`, `u.cisco.com`, `skillsforall.com`, or Cisco SSO (`id.cisco.com`) occurs directly over HTTPS with Cisco's official endpoints.
