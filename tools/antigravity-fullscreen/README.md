# Antigravity Standalone Mobile (`local.antigravity-fullscreen` v3.0.0)

Turns VSCodroid into a glitch-free, persistent, 100% standalone Google Antigravity mobile app with instant Workspace toggle (`Ctrl+Alt+A`).

## What's New in v3.0.0
- **Zero Click & Back-and-Forth Glitches:** Ignores transient window-focus blips (Android keyboard, menus, dropdowns, dialogs) and never hijacks focus away from open Antigravity artifacts, diffs, settings, or code tabs. Shrinks `workbench.sash.size` from `20px` to `4px` so screen edges never eat taps.
- **Persistent Screen-Off & Background Watchdog:** Zero-subprocess Node keepalive running inside VSCodroid's foreground service process. Tracks Android Doze/display-off suspend drift, probes the local Antigravity hub `/healthz`, and writes live session state to `~/.vscodroid/antigravity-session.json`. Raises `antigravity.heartbeatIntervalMs` to `60000` and `serverStartupTimeoutMs` to `120000` to prevent false restarts during sleep wakeups.
- **Upgrade-Proof Phantom Toast Silencer:** Automatically silences VSCodroid's intrusive phantom-process warning/error toast popups while keeping `vscodroid.showProcesses` and process telemetry intact.
- **Upgrade-Proof Container Self-Healing:** Automatically patches `google.google-antigravity`'s manifest back to `panel` with a 60-second reload-loop guard.

## Commands
- `Antigravity Fullscreen: Toggle Full Screen / Workspace` (`Ctrl+Alt+A`)
- `Antigravity Fullscreen: Mobile Navigation Menu` (`Ctrl+Alt+N`)
- `Antigravity Fullscreen: Back to Antigravity Fullscreen`
- `Antigravity Fullscreen: Open Project Explorer`
- `Antigravity Fullscreen: Quick Open File or Command`
- `Antigravity Fullscreen: Restore Normal VS Code UI`
- `Antigravity Fullscreen: Run Standalone Health & Persistence Check`
