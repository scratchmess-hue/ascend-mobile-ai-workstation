#!/usr/bin/env python3
"""Antigravity Standalone Mobile patch installer for VSCodroid (stdlib only, idempotent).

Usage:
  python3 install.py                 # install / repair
  python3 install.py --enable-engine # also turn on the Antigravity engine (see SECURITY note)
  python3 install.py --uninstall     # revert everything this patch changed

What it does (all reversible, nothing leaves the device, no credentials included):
  1. Installs the Antigravity Fullscreen v3.0.0 extension (standalone mobile UI, glitch guards,
     wake watchdog, upgrade self-heal).
  2. Silences VSCodroid's phantom-process warning/error toast popups (status-bar count stays).
  3. Installs the `antigravity-mobile-hub` MCP server and registers it in ~/.gemini/config/mcp_config.json.
  4. Installs the 2-way Gemini Phone Bridge (PWA + Android share target + SSE + MCP) and shell helpers.
  5. Merges mobile-friendly settings into the VSCodroid User/Machine settings.

SECURITY: you sign in to Antigravity with YOUR OWN Google account. Phone control through Android
Antigravity Omni uses only permissions YOU grant in Android settings. This patch does not bypass any
Android permission, sandbox or account check. `vscodroid.antigravity.runEngine` lets other apps on the
phone reach the Antigravity engine, so it is only set when you pass --enable-engine.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path(os.environ.get("HOME", str(Path.home())))
VSCODROID_DIR = HOME / ".vscodroid"
EXT_DIR = VSCODROID_DIR / "extensions"
DATA_DIR = VSCODROID_DIR / "data"
MACHINE_SETTINGS = DATA_DIR / "Machine" / "settings.json"
USER_SETTINGS = DATA_DIR / "User" / "settings.json"
MCP_CONFIG = HOME / ".gemini" / "config" / "mcp_config.json"
BASHRC = HOME / ".bashrc"
INSTALL_ROOT = HOME / "antigravity-mobile"
STATE_FILE = INSTALL_ROOT / ".patch-state.json"
MARKER = "/* antigravity-silence-phantom-toasts */"
BASHRC_START = "# >>> Antigravity Mobile Patch >>>"
BASHRC_END = "# <<< Antigravity Mobile Patch <<<"
SERVER_NAME = "antigravity-mobile-hub"
VERSION = "3.0.0"

UI_SETTINGS = {
    "chat.disableAIFeatures": True,
    "window.commandCenter": True,
    "window.menuBarVisibility": "hidden",
    "window.confirmBeforeClose": "never",
    "workbench.navigationControl.enabled": True,
    "workbench.layoutControl.enabled": False,
    "workbench.activityBar.location": "hidden",
    "workbench.statusBar.visible": True,
    "workbench.editor.showTabs": "multiple",
    "workbench.editor.editorActionsLocation": "default",
    "workbench.editor.enablePreview": False,
    "workbench.startupEditor": "none",
    "workbench.secondarySideBar.defaultVisibility": "hidden",
    "workbench.panel.defaultLocation": "bottom",
    "workbench.panel.opensMaximized": "always",
    "workbench.panel.showLabels": False,
    "workbench.sash.size": 4,
    "workbench.reduceMotion": "on",
    "vscodroid.layout.autoHideSideBar": "auto",
    "antigravity.autoOpenFiles": False,
    "antigravity.heartbeatIntervalMs": 60000,
    "antigravity.serverStartupTimeoutMs": 120000,
    "antigravityFullscreen.enabled": True,
    "antigravityFullscreen.silencePhantomNotifications": True,
    "antigravityFullscreen.persistenceWatchdog": True,
    "terminal.integrated.enablePersistentSessions": False,
    "terminal.integrated.gpuAcceleration": "off",
    "extensions.autoUpdate": False,
}


def log(msg: str) -> None:
    print(f"[antigravity-patch] {msg}")


def find_node() -> str:
    for cand in (shutil.which("node"), "/data/user/0/com.vscodroid/files/usr/bin/node"):
        if cand and Path(cand).exists():
            return cand
    sys.exit("node not found; this patch must run inside VSCodroid's terminal")


def find_vscodroid_cli() -> str | None:
    return shutil.which("vscodroid") or next(
        iter(glob.glob("/data/data/com.vscodroid/files/server/vscode-reh/bin/remote-cli/vscodroid")), None
    )


def write_json(path: Path, data: dict, indent=4) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=indent) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path) -> dict:
    try:
        raw = path.read_text(encoding="utf-8").strip()
        return json.loads(raw) if raw else {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_state() -> dict:
    return read_json(STATE_FILE)


def save_state(state: dict) -> None:
    write_json(STATE_FILE, state, indent=2)


def copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.db", "*.db-*", ".env*", "*.keystore", "*.jks"))


def merge_settings(path: Path, overrides: dict, state: dict, label: str) -> None:
    data = read_json(path)
    backup = state.setdefault("settings_backup", {}).setdefault(label, {})
    for key, val in overrides.items():
        if key not in backup:
            backup[key] = data.get(key, "__unset__")
        data[key] = val
    write_json(path, data)
    log(f"merged settings into {path}")


def restore_settings(path: Path, state: dict, label: str) -> None:
    backup = state.get("settings_backup", {}).get(label)
    if not backup or not path.exists():
        return
    data = read_json(path)
    for key, old in backup.items():
        if old == "__unset__":
            data.pop(key, None)
        else:
            data[key] = old
    write_json(path, data)
    log(f"restored settings in {path}")


def silence_phantom_toasts(revert: bool = False) -> None:
    err_t = "if (total >= error && !criticalShownAtThreshold) {"
    warn_t = "} else if (total >= soft && !warningShownAtThreshold) {"
    for p in sorted(glob.glob(str(EXT_DIR / "vscodroid.vscodroid-process-monitor-*" / "extension.js"))):
        path = Path(p)
        bak = path.with_suffix(".js.bak")
        raw = path.read_text(encoding="utf-8")
        if revert:
            if bak.exists():
                shutil.copy2(bak, path)
                log(f"restored original {path.parent.name}")
            continue
        if MARKER in raw:
            log(f"phantom toasts already silenced in {path.parent.name}")
            continue
        if err_t in raw and warn_t in raw:
            if not bak.exists():
                shutil.copy2(path, bak)
            raw = raw.replace(err_t, f"if (false && {MARKER} total >= error && !criticalShownAtThreshold) {{", 1)
            raw = raw.replace(warn_t, f"}} else if (false && {MARKER} total >= soft && !warningShownAtThreshold) {{", 1)
            path.write_text(raw, encoding="utf-8")
            log(f"silenced phantom toasts in {path.parent.name}")
        else:
            log(f"SKIP {path.parent.name}: unrecognized format (upgrade changed it); status-bar count still works")


def heal_antigravity_container() -> None:
    for p in sorted(glob.glob(str(EXT_DIR / "google.google-antigravity-*" / "package.json"))):
        path = Path(p)
        data = read_json(path)
        vc = data.get("contributes", {}).get("viewsContainers", {})
        if "activitybar" in vc:
            bak = path.with_suffix(".json.bak")
            if not bak.exists():
                shutil.copy2(path, bak)
            vc["panel"] = vc.pop("activitybar")
            write_json(path, data, indent="\t")
            log(f"moved Antigravity view into full-screen panel container ({path.parent.name})")


def install_extension() -> None:
    vsix = HERE / f"antigravity-fullscreen-{VERSION}.vsix"
    cli = find_vscodroid_cli()
    if not vsix.exists():
        log("WARN: VSIX missing from patch bundle")
        return
    if not cli:
        log("WARN: vscodroid CLI not found; install the VSIX manually via Extensions > Install from VSIX")
        return
    subprocess.run([cli, "--install-extension", str(vsix), "--force"], check=False)


def bashrc_block() -> str:
    root = str(INSTALL_ROOT)
    node = find_node()
    return f"""
{BASHRC_START}
export ANTIGRAVITY_MOBILE_HOME="{root}"
function bridge-start {{
    TMUX_TMPDIR="${{TMPDIR:-/tmp}}" tmux kill-session -t ag_gemini_bridge 2>/dev/null
    TMUX_TMPDIR="${{TMPDIR:-/tmp}}" tmux new-session -d -s ag_gemini_bridge "exec {node} {root}/gemini-bridge/bridge_server.mjs >> $HOME/.vscodroid/gemini-bridge.log 2>&1"
    sleep 1; curl -s http://127.0.0.1:8790/api/health; echo
}}
function bridge-stop {{ TMUX_TMPDIR="${{TMPDIR:-/tmp}}" tmux kill-session -t ag_gemini_bridge; }}
function bridge-status {{ curl -s http://127.0.0.1:8790/api/health; echo; }}
function bridge-token {{ {node} -e "const {{DatabaseSync}}=require('node:sqlite');const d=new DatabaseSync(process.env.HOME+'/.gemini/antigravity/mobile_hub.db');const r=d.prepare(\\"SELECT value FROM bridge_kv WHERE key='bridge_api_token'\\").get();console.log(r?JSON.parse(r.value):'run bridge-start first')"; }}
{BASHRC_END}
"""


def update_bashrc(remove: bool = False) -> None:
    text = BASHRC.read_text(encoding="utf-8") if BASHRC.exists() else ""
    if BASHRC_START in text and BASHRC_END in text:
        pre = text.split(BASHRC_START)[0].rstrip()
        post = text.split(BASHRC_END, 1)[1].lstrip("\n")
        text = pre + ("\n" + post if post else "") + "\n"
    if not remove:
        text = text.rstrip() + "\n" + bashrc_block()
    BASHRC.write_text(text, encoding="utf-8")
    log("updated ~/.bashrc helpers (bridge-start / bridge-stop / bridge-status / bridge-token)")


def update_mcp(remove: bool = False) -> None:
    data = read_json(MCP_CONFIG)
    servers = data.setdefault("mcpServers", {})
    if remove:
        servers.pop(SERVER_NAME, None)
    else:
        servers[SERVER_NAME] = {
            "command": find_node(),
            "args": [str(INSTALL_ROOT / "antigravity-mcp" / "server.mjs")],
            "env": {
                "WORKSPACE": str(HOME),
                "ANTIGRAVITY_BRIDGE_PORT": "8790",
                "PHONE_MCP_URL": "http://127.0.0.1:8788/mcp",
            },
        }
    write_json(MCP_CONFIG, data, indent=2)
    log(f"{'removed' if remove else 'registered'} MCP server '{SERVER_NAME}' in {MCP_CONFIG}")


def install(enable_engine: bool) -> None:
    state = load_state()
    INSTALL_ROOT.mkdir(parents=True, exist_ok=True)
    copy_tree(HERE / "antigravity-mcp", INSTALL_ROOT / "antigravity-mcp")
    copy_tree(HERE / "gemini-bridge", INSTALL_ROOT / "gemini-bridge")
    log(f"installed MCP server + bridge into {INSTALL_ROOT}")
    install_extension()
    heal_antigravity_container()
    silence_phantom_toasts()
    update_mcp()
    update_bashrc()
    overrides = dict(UI_SETTINGS)
    machine = dict(overrides)
    if enable_engine:
        machine["vscodroid.antigravity.runEngine"] = True
    merge_settings(USER_SETTINGS, overrides, state, "user")
    merge_settings(MACHINE_SETTINGS, machine, state, "machine")
    state["version"] = VERSION
    state["engine_enabled_by_patch"] = bool(enable_engine)
    save_state(state)
    log("DONE. Fully close and reopen VSCodroid, then run `bridge-start` in a terminal.")
    if not enable_engine:
        log("Antigravity engine not force-enabled. If its panel shows a spawn error, re-run with --enable-engine "
            "(only on a phone whose apps you trust).")


def uninstall() -> None:
    state = load_state()
    silence_phantom_toasts(revert=True)
    update_mcp(remove=True)
    update_bashrc(remove=True)
    restore_settings(USER_SETTINGS, state, "user")
    restore_settings(MACHINE_SETTINGS, state, "machine")
    cli = find_vscodroid_cli()
    if cli:
        subprocess.run([cli, "--uninstall-extension", "local.antigravity-fullscreen"], check=False)
    subprocess.run(["tmux", "kill-session", "-t", "ag_gemini_bridge"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    shutil.rmtree(INSTALL_ROOT, ignore_errors=True)
    log("uninstalled. Restart VSCodroid.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--enable-engine", action="store_true", help="set vscodroid.antigravity.runEngine=true")
    args = ap.parse_args()
    uninstall() if args.uninstall else install(args.enable_engine)


if __name__ == "__main__":
    main()
