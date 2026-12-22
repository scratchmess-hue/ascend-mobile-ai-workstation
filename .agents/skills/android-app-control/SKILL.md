---
name: android-app-control
description: Fast, zero-tantrum automation of installed Android apps on this mobile workstation via Android Antigravity Omni Phone-MCP (127.0.0.1:8788/mcp, AccessibilityService, NotificationListener, Shizuku) and Official Wireless Debugging ADB (`adb`, `phone-ctl`). Use whenever opening, inspecting, tapping, typing in, replying to notifications from, or automating any Android app on this phone.
---

# Android App Control & Mobile Automation

Automate any user-consented installed Android app on this device from VSCodroid / Antigravity through two complementary channels:

1. **Primary (Works Offline / Across App Switches): `Android Antigravity Omni` Phone-MCP (`http://127.0.0.1:8788/mcp`)**
   - Backed by `OmniPhoneMcpService` (Foreground Service) + `AntigravityAccessibilityService` + `AntigravityNotificationListener` + optional `Shizuku` Ghost Mode Virtual Displays.
   - Auto-starts on Accessibility connection, device boot (`OmniBootReceiver`), and VSCodroid/Antigravity startup (`antigravityFullscreen.wakePhoneMcp` / `antigravity-omni://wake?background=1&return=vscodroid`).
   - Protected by `SensitiveAppShield` (banking, 2FA, password managers, `FLAG_SECURE`), `ActionRiskClassifier`, `PiiSecretRedactor`, and the Volume-Down hardware kill-switch.
2. **Secondary (UID 2000 Shell): Official Wireless Debugging (`adb`)**
   - `adb` on `PATH` uses `pc-adb-wrapper.sh` to auto-start a persistent `nodaemon` ADB server on `127.0.0.1:5037` without SELinux `execl` failures.
   - Pair once via **Developer options -> Wireless debugging**: `phone-ctl pair <ip:port> <code>` and `phone-ctl connect <ip:port>`.

## Fast Workflows (Low Latency)

- **Always check readiness first:**
  - `phone-ctl ensure` (or MCP `workstation_status`) verifies `:8788` and wakes `OmniPhoneMcpService` via ADB if needed.
- **Skip screenshots when reading UI structure (~15 ms vs ~350 ms):**
  - CLI: `phone-ctl observe` (defaults to `include_frame=false` unless `--out` or `--som` is passed).
  - MCP: `phone_mcp_call(method="tools/call", params={"name": "ui_observe_tree_and_frame", "arguments": {"include_frame": "false"}})`.
- **Capture visuals only when layout alone is ambiguous:**
  - CLI: `phone-ctl observe --som --out /data/user/0/com.vscodroid/cache/tmp/screen.png`
  - MCP: `phone_mcp_call` automatically saves returned frames to `$TMPDIR/omni_frame_<ts>.jpg` (`savedFramePath`) so you can inspect them with `read_file` without flooding context.
- **Single-round-trip actions (avoid observe -> parse -> tap chains):**
  - Tap by visible text, content-desc, or resource-id: `phone-ctl tap-text "Send"` (or MCP `ui_tap` with `{"query": "Send"}`).
  - Tap input, type text, and submit/tap send in one call: `phone-ctl type-into "Ask Gemini" "Hello" --send "Send"` (or MCP `ui_type` with `{"query": "Ask Gemini", "text": "Hello", "send_query": "Send"}`).
- **Always return the user to VSCodroid after foreground app tasks:**
  - `phone-ctl launch com.vscodroid`
- **Dual-Antigravity Bridge (`com.google.android.apps.antigravity` <-> VSCodroid):**
  - Use `.venv/bin/python tools/dual_antigravity_bridge.py status|launch|handoff|inbox|open-remote|return-home` (or MCP tool `dual_antigravity_bridge` on `antigravity-mobile-hub`) to coordinate with the installed official Google Antigravity Android app. See `.agents/skills/dual-antigravity-bridge/SKILL.md`.

## Common Commands (`phone-ctl` CLI)

```bash
phone-ctl status                        # Check Phone-MCP (:8788), Accessibility & ADB
phone-ctl ensure                        # Wake :8788 via ADB if offline
phone-ctl apps --query <name>           # Search installed apps
phone-ctl launch <package_or_name>      # Launch app (prefers exact launchable label)
phone-ctl observe                       # Fast tree-only UI dump (~15ms)
phone-ctl observe --som --out ui.png    # Set-of-Mark screenshot + tree
phone-ctl tap <x> <y>                   # Tap coordinates
phone-ctl tap-id <N>                    # Tap semantic node [N]
phone-ctl tap-text "<query>"            # Match & tap in 1 round-trip
phone-ctl type "<text>" [--enter]       # Type into focused input
phone-ctl type-into "<q>" "<text>" [--send "<sq>"]
phone-ctl swipe <x1> <y1> <x2> <y2>     # Smooth Bezier swipe
phone-ctl key <BACK|HOME|ENTER|RECENTS> # Hardware/global key
phone-ctl notifications                 # List active notifications
phone-ctl reply "<key>" "<text>"        # Headless inline RemoteInput reply
phone-ctl open-url "<url>"              # Open URL via ACTION_VIEW
```

## Hardware Sensors, RF Signals & RawCap (Omni v1.6.0, 26 tools)

- **RF & Wi-Fi 802.11 IE Telemetry (`rf_signal_snapshot`):** `rf-analyze --scan` (or MCP `rf_signal_analyze`) captures Wi-Fi AP BSSIDs + verbatim `ScanResult.InformationElement` bytes (`DLT_IEEE802_11_RADIO` `.pcap` -> Kali `tshark`) and `5G NR / NSA / LTE / WCDMA / GSM` tower RF telemetry.
- **Separate Rootless RawCap Tunnel (`raw_packet_capture`):** `rf-analyze --rawcap status|start|stop|analyze` (or MCP `rf_rawcap_analyze`) toggles `OmniRawCapVpnService` to record live 5G/4G/Wi-Fi IPv4/IPv6 TCP/UDP/DNS/TLS/HTTP traffic as `DLT_RAW` `.pcap` -> Kali `tshark`.
- **All 54 Device Sensors & Actuators (`sensor_snapshot`, `hardware_sensor_actuate`):** `rf-analyze --sensors` (or `:8796/api/sensors`) samples live IMU/accelerometer/gyroscope/magnetometer/rotation/light/proximity/barometer, battery/thermal headroom, NFC/display/audio, and GNSS; `hardware_sensor_actuate` toggles camera LED torch and haptics.

## Troubleshooting

- **"App was denied access" (Android 13–16 Restricted Settings):** Open Android **Settings -> Apps -> Antigravity Omni -> ⋮ (top-right) -> Allow restricted settings**, then enable **Antigravity Omni Control Engine** in Accessibility.
- **ADB `offline` / port changed:** Re-run `phone-ctl connect <ip>:<new_port>` from **Developer options -> Wireless debugging**.
- **Battery Doze kills background bridge:** Tap **Battery Unrestricted** in Antigravity Omni (`Live & Vault` tab) so Android never throttles `:8788`.
