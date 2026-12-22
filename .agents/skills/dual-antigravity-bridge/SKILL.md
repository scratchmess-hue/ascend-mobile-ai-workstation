---
name: dual-antigravity-bridge
description: Permanently connects and orchestrates the official Google Antigravity Android app (`com.google.android.apps.antigravity`) with this VSCodroid Antigravity workstation via Official Remote Control (WebRTC), Android Antigravity Omni Phone-MCP (`:8788/mcp`), and the 2-Way Bridge (`:8790`). Use whenever pairing, handing off tasks, launching, or remotely driving this workstation from the Android Antigravity app.
---

# Dual-Antigravity Bridge (Android App <-> VSCodroid Workstation)

Link the installed **Google Antigravity Android App** (`com.google.android.apps.antigravity`) with this **VSCodroid Antigravity Workstation** so both instances collaborate permanently over encrypted Remote Control and local MCP channels.

## Two Complementary Connection Layers

1. **Official Encrypted Remote Control (Anywhere, WebRTC via `antigravity.google`):**
   - In VSCodroid Antigravity, open **Settings -> Environments -> Remote Control** and toggle **Enable Remote Control** on.
   - Pair with the Android Antigravity app (`com.google.android.apps.antigravity`) using the in-app QR scanner or by opening an official `https://antigravity.google/r/...` link via:
     ```bash
     .venv/bin/python tools/dual_antigravity_bridge.py open-remote "https://antigravity.google/r/<token>"
     ```
   - Protected by Android biometric/screen lock; works over Wi-Fi, 5G, or remote networks.

2. **Local Dual-Antigravity MCP & 2-Way Bridge (On-Device, Offline-Capable):**
   - **MCP tool:** `dual_antigravity_bridge` on `antigravity-mobile-hub` (`status`, `launch`, `return_home`, `handoff`, `inbox`, `open_remote`).
   - **CLI:** `.venv/bin/python tools/dual_antigravity_bridge.py <status|launch|return-home|handoff|inbox|open-remote>`.
   - **Channels:**
     - `Android Antigravity Omni` Phone-MCP (`http://127.0.0.1:8788/mcp`) for package detection, app launch, deep-link opening, and Accessibility UI automation.
     - `Gemini 2-Way Bridge` (`http://127.0.0.1:8790`) + ACID SQLite (`~/.gemini/antigravity/mobile_hub.db`) for persistent cross-instance task handoffs.

## Quick Commands

```bash
# Check installed Android Antigravity version & all bridge channels
.venv/bin/python tools/dual_antigravity_bridge.py status

# Launch official Google Antigravity Android app
.venv/bin/python tools/dual_antigravity_bridge.py launch

# Persist a structured task handoff to the 2-Way Bridge
.venv/bin/python tools/dual_antigravity_bridge.py handoff "Run mobile benchmark and report back" --mode bridge

# Read recent Dual-Antigravity handoffs
.venv/bin/python tools/dual_antigravity_bridge.py inbox --limit 10

# Return foreground focus to VSCodroid
.venv/bin/python tools/dual_antigravity_bridge.py return-home
```

## Security & Privacy Guardrails

- Never print, log, or commit `phone_mcp_token`, `workstation_bridge_token`, OAuth cookies, or API keys.
- `open-remote` strictly validates `https://antigravity.google/r/...` or `/remote...` URLs and rejects all other domains.
- Enable **Antigravity Omni Control Engine** in Android **Settings -> Accessibility** for zero-touch UI handoffs (`--mode ui`).
