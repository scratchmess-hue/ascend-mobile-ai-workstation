"""Upgrade-proof workstation verifier, cleaner & self-healer for Antigravity on VSCodroid.

Safe to run anytime (or after a VSCodroid / Google Antigravity extension update):
  .venv/bin/python tools/restore_workstation.py
  .venv/bin/python tools/restore_workstation.py --clean
  .venv/bin/python tools/restore_workstation.py --reinstall-deps
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

HOME = Path.home()
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
VSCODROID_ROOT = Path("/data/user/0/com.vscodroid")
CACHE_DIR = VSCODROID_ROOT / "cache"
EXT_DIR = HOME / ".vscodroid" / "extensions"
DATA_DIR = HOME / ".vscodroid" / "data"
MACHINE_SETTINGS = DATA_DIR / "Machine" / "settings.json"
USER_SETTINGS = DATA_DIR / "User" / "settings.json"
WORKSPACE_SETTINGS = WORKSPACE / ".vscode" / "settings.json"
MCP_CONFIG = HOME / ".gemini" / "config" / "mcp_config.json"
BASHRC = HOME / ".bashrc"
VSIX_DIR = WORKSPACE / "tools" / "antigravity-fullscreen"
PC_BROWSER_VSIX_DIR = WORKSPACE / "tools" / "pc-browser" / "vscode-ext"
IDA_VSIX_DIR = WORKSPACE / "tools" / "ida-workbench" / "vscode-ext"
ASCEND_AI_VSIX_DIR = WORKSPACE / "tools" / "ascend-offline-ai"
NODE_BIN = "/data/user/0/com.vscodroid/files/usr/bin/node"
MCP_SERVER_PATH = str(WORKSPACE / "tools" / "antigravity-mcp" / "server.mjs")
PC_BROWSER_MCP_PATH = str(WORKSPACE / "tools" / "pc-browser" / "mcp_entry.mjs")
IDA_MCP_PATH = str(WORKSPACE / "tools" / "ida-workbench" / "mcp_server.mjs")
PHANTOM_SILENCE_MARKER = "/* antigravity-silence-phantom-toasts */"

WATCHER_EXCLUDES = {
    "**/.git/objects/**": True,
    "**/.git/subtree-cache/**": True,
    "**/.venv/**": True,
    "**/node_modules/**": True,
    "**/.android_toolchain/**": True,
    "**/__pycache__/**": True,
    "**/.pytest_cache/**": True,
    "**/cases/**": True,
    "**/dist/**": True,
    "**/.apk_build/**": True,
    "**/.verify_build/**": True,
    "**/build/**": True,
    "**/target/**": True,
}

SEARCH_EXCLUDES = {
    "**/.venv": True,
    "**/node_modules": True,
    "**/.android_toolchain": True,
    "**/__pycache__": True,
    "**/.pytest_cache": True,
    "**/cases": True,
    "**/dist": True,
    "**/.apk_build": True,
    "**/.verify_build": True,
    "**/build": True,
    "**/target": True,
}

FULLSCREEN_UI_SETTINGS = {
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
    "workbench.tips.enabled": False,
    "workbench.welcomePage.walkthroughs.openOnInstall": False,
    "workbench.reduceMotion": "on",
    "workbench.list.smoothScrolling": False,
    "workbench.commandPalette.preserveInput": False,
    "workbench.enableExperiments": False,
    "workbench.settings.enableNaturalLanguageSearch": False,
    "editor.smoothScrolling": False,
    "editor.minimap.enabled": False,
    "editor.codeLens": False,
    "editor.stickyScroll.enabled": False,
    "breadcrumbs.enabled": False,
    "vscodroid.layout.autoHideSideBar": "auto",
    "antigravity.autoOpenFiles": False,
    "antigravity.enableTelemetry": False,
    "antigravity.keybindingScheme": "agy",
    "antigravity.heartbeatIntervalMs": 60000,
    "antigravity.serverStartupTimeoutMs": 120000,
    "antigravityFullscreen.enabled": True,
    "antigravityFullscreen.minimalMobileUI": True,
    "antigravityFullscreen.keepFullScreen": True,
    "antigravityFullscreen.autoHealOnUpgrade": True,
    "antigravityFullscreen.silencePhantomNotifications": True,
    "antigravityFullscreen.persistenceWatchdog": True,
    "antigravityFullscreen.keepaliveIntervalMs": 45000,
    "antigravityFullscreen.resumeThresholdMs": 3000,
    "antigravityFullscreen.startupDelayMs": 350,
}

STABILITY_OVERRIDES = {
    "python.languageServer": "None",
    "terminal.integrated.enablePersistentSessions": False,
    "terminal.integrated.persistentSessionReviveProcess": "never",
    "terminal.integrated.shellIntegration.enabled": False,
    "terminal.integrated.gpuAcceleration": "off",
    "extensions.autoUpdate": "off",
    "extensions.autoCheckUpdates": False,
    "extensions.ignoreRecommendations": True,
    "git.autorefresh": False,
    "git.autofetch": False,
    "git.decorations.enabled": False,
    "git.untrackedChanges": "hidden",
    "git.openRepositoryInParentFolders": "never",
    "npm.autoDetect": "off",
    "typescript.disableAutomaticTypeAcquisition": True,
    "files.watcherExclude": WATCHER_EXCLUDES,
    "search.exclude": SEARCH_EXCLUDES,
    "rust-analyzer.server.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/rust-analyzer",
    "zig.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/zig",
    "zig.zls.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/zls",
    "zig.zls.enabled": "on",
    "clangd.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/clangd",
    "go.alternateTools": {
        "go": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/go",
        "gopls": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/gopls",
    },
    "go.toolsManagement.autoUpdate": False,
    "lldb.library": "/data/data/com.vscodroid/pc/usr/lib/liblldb.so",
    "terminal.integrated.profiles.linux": {
        "bash": {"path": "bash"},
        "Linux (proot FHS)": {
            "path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/linux-sh",
            "args": [],
        },
    },
}

MACHINE_OVERRIDES = {
    **FULLSCREEN_UI_SETTINGS,
    **STABILITY_OVERRIDES,
    "vscodroid.antigravity.runEngine": True,
}

MACHINE_REMOVED_KEYS = (
    "vscodroid.server.heapCeilingMb",
)

USER_OVERRIDES = {
    **FULLSCREEN_UI_SETTINGS,
    **STABILITY_OVERRIDES,
}

USER_REMOVED_KEYS = (
    "chat.commandCenter.enabled",
    "antigravityFullscreen.dockedInSecondarySideBar",
    "vscodroid.server.heapCeilingMb",
)

WORKSPACE_OVERRIDES = {
    "python.defaultInterpreterPath": "${workspaceFolder}/.venv/bin/python",
    "workbench.startupEditor": "none",
    "vscodroid.layout.autoHideSideBar": "auto",
    "antigravity.autoOpenFiles": False,
    "files.watcherExclude": WATCHER_EXCLUDES,
    "search.exclude": SEARCH_EXCLUDES,
    "rust-analyzer.server.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/rust-analyzer",
    "zig.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/zig",
    "zig.zls.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/zls",
    "zig.zls.enabled": "on",
    "clangd.path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/clangd",
    "go.alternateTools": {
        "go": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/go",
        "gopls": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/gopls",
    },
    "go.toolsManagement.autoUpdate": False,
    "lldb.library": "/data/data/com.vscodroid/pc/usr/lib/liblldb.so",
    "terminal.integrated.profiles.linux": {
        "bash": {"path": "bash"},
        "Linux (proot FHS)": {
            "path": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/linux-sh",
            "args": [],
        },
    },
}

TERMINAL_ENV_OVERRIDES = {
    "SHELL": "/data/user/0/com.vscodroid/files/usr/bin/bash",
    "PATH": "/data/user/0/com.vscodroid/files/usr/libexec/pcbin:/data/user/0/com.vscodroid/files/usr/libexec/tcbin:/data/user/0/com.vscodroid/files/projects/.venv/bin:/data/user/0/com.vscodroid/files/home/.local/bin:/data/user/0/com.vscodroid/files/usr/bin:/data/user/0/com.vscodroid/files/usr/lib/jvm/java-25-openjdk/bin:/system/bin",
    "LD_LIBRARY_PATH": "/data/user/0/com.vscodroid/files/usr/lib",
    "JAVA_HOME": "/data/user/0/com.vscodroid/files/usr/lib/jvm/java-25-openjdk",
    "WORKSPACE": "/data/user/0/com.vscodroid/files/projects",
    "OMP_NUM_THREADS": "6",
    "OPENBLAS_NUM_THREADS": "6",
    "NUMEXPR_NUM_THREADS": "6",
    "UV_THREADPOOL_SIZE": "6",
    "NODE_OPTIONS": "--max-old-space-size=1024",
    "VSCODROID_EXEC_TABLE": "/data/user/0/com.vscodroid/files/home/.vscodroid/pc-exec.tsv",
}

BASHRC_START = "# >>> Antigravity Mobile Compute >>>"
BASHRC_END = "# <<< Antigravity Mobile Compute <<<"
BASHRC_BLOCK = """
# >>> Antigravity Mobile Compute >>>
export WORKSPACE="/data/user/0/com.vscodroid/files/projects"
export OMP_NUM_THREADS=6
export OPENBLAS_NUM_THREADS=6
export NUMEXPR_NUM_THREADS=6
export UV_THREADPOOL_SIZE=6
export NODE_OPTIONS="--max-old-space-size=1024"
export VSCODROID_EXEC_TABLE="/data/user/0/com.vscodroid/files/home/.vscodroid/pc-exec.tsv"
case ":$PATH:" in
    *":/data/user/0/com.vscodroid/files/usr/libexec/pcbin:"*) ;;
    *) export PATH="/data/user/0/com.vscodroid/files/usr/libexec/pcbin:/data/user/0/com.vscodroid/files/usr/libexec/tcbin:$WORKSPACE/.venv/bin:$HOME/.local/bin:$PATH:/data/user/0/com.vscodroid/files/usr/lib/jvm/java-25-openjdk/bin" ;;
esac

function py {
    "$WORKSPACE/.venv/bin/python" "$@"
}

function pipi {
    "$WORKSPACE/.venv/bin/python" -m pip install --only-binary=:all: "$@"
}

function compute-bench {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/mobile_compute.py" --bench "$@"
}

function restore-workstation {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/restore_workstation.py" "$@"
}

function clean-workstation {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/restore_workstation.py" --clean "$@"
}

function bridge-start {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/gemini-bridge/bridge_ctl.py" start "$@"
}

function bridge-stop {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/gemini-bridge/bridge_ctl.py" stop "$@"
}

function bridge-status {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/gemini-bridge/bridge_ctl.py" status "$@"
}

function bridge-token {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/gemini-bridge/bridge_ctl.py" token "$@"
}

function pc-browser-start {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/pc-browser/pc_browser_ctl.py" start "$@"
}

function pc-browser-stop {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/pc-browser/pc_browser_ctl.py" stop "$@"
}

function pc-browser-status {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/pc-browser/pc_browser_ctl.py" status "$@"
}

function pc-browser-open {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/pc-browser/pc_browser_ctl.py" open "$@"
}

function re-studio {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/ida-workbench/re_engine.py" "$@"
}

function pc-run {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/ida-workbench/re_engine.py" run "$@"
}

function ida-workbench-start {
    nohup /data/user/0/com.vscodroid/files/usr/bin/node "$WORKSPACE/tools/ida-workbench/workbench_server.mjs" >/data/user/0/com.vscodroid/cache/tmp/ida-workbench-server.log 2>&1 &
}

function linux-sh {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/ida-workbench/proot_linux.py" exec "$@"
}

function q-lab {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/ida-workbench/quantum_ml_lab.py" "$@"
}

function pc-python {
    /data/user/0/com.vscodroid/files/usr/libexec/pcbin/pc-python "$@"
}

function hidevlab-ascend {
    /data/user/0/com.vscodroid/files/usr/bin/python3 "$WORKSPACE/tools/hidevlab_ascend.py" "$@"
}

function ascend-ssh {
    /data/user/0/com.vscodroid/files/usr/bin/python3 "$WORKSPACE/tools/hidevlab_ascend.py" ssh "$@"
}

function offline-ai {
    "$WORKSPACE/.venv/bin/python" "$WORKSPACE/tools/offline_ai_engine.py" "$@"
}
# <<< Antigravity Mobile Compute <<<
"""


def write_json_atomic(path: Path, data: dict, indent: int | str = 4) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=indent) + "\n", encoding="utf-8")
    tmp.replace(path)


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def patch_antigravity_containers() -> list[str]:
    actions: list[str] = []
    for pkg_path_str in sorted(glob.glob(str(EXT_DIR / "google.google-antigravity-*" / "package.json"))):
        pkg_path = Path(pkg_path_str)
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
        vc = data.get("contributes", {}).get("viewsContainers", {})
        if "activitybar" in vc:
            bak = pkg_path.with_suffix(".json.bak")
            if not bak.exists():
                shutil.copy2(pkg_path, bak)
            vc["panel"] = vc.pop("activitybar")
            write_json_atomic(pkg_path, data, indent="\t")
            actions.append(f"Patched {pkg_path.parent.name} viewsContainers -> panel")
        else:
            actions.append(f"OK {pkg_path.parent.name} already uses panel container")
    return actions


def silence_phantom_notifications() -> list[str]:
    actions: list[str] = []
    err_target = "if (total >= error && !criticalShownAtThreshold) {"
    warn_target = "} else if (total >= soft && !warningShownAtThreshold) {"
    for ext_js_str in sorted(glob.glob(str(EXT_DIR / "vscodroid.vscodroid-process-monitor-*" / "extension.js"))):
        ext_js = Path(ext_js_str)
        raw = ext_js.read_text(encoding="utf-8")
        if PHANTOM_SILENCE_MARKER in raw:
            actions.append(f"OK {ext_js.parent.name} phantom toasts already silenced")
            continue
        if err_target in raw and warn_target in raw:
            bak = ext_js.with_suffix(".js.bak")
            if not bak.exists():
                shutil.copy2(ext_js, bak)
            patched = raw.replace(
                err_target,
                f"if (false && {PHANTOM_SILENCE_MARKER} total >= error && !criticalShownAtThreshold) {{",
                1,
            ).replace(
                warn_target,
                f"}} else if (false && {PHANTOM_SILENCE_MARKER} total >= soft && !warningShownAtThreshold) {{",
                1,
            )
            write_text_atomic(ext_js, patched)
            actions.append(f"Silenced phantom process toasts in {ext_js.parent.name}")
        else:
            actions.append(f"SKIP {ext_js.parent.name} format unrecognized")
    return actions


def ensure_mcp_config() -> str:
    data: dict = {}
    if MCP_CONFIG.exists():
        raw = MCP_CONFIG.read_text(encoding="utf-8").strip()
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = {}
    servers = data.setdefault("mcpServers", {})
    expected_hub = {
        "command": NODE_BIN,
        "args": [MCP_SERVER_PATH],
        "env": {
            "HOME": str(HOME),
            "TMPDIR": str(CACHE_DIR / "tmp"),
            "LD_LIBRARY_PATH": "/data/user/0/com.vscodroid/files/usr/lib",
            "WORKSPACE": str(WORKSPACE),
            "ANTIGRAVITY_BRIDGE_PORT": "8790",
            "PHONE_MCP_URL": "http://127.0.0.1:8788/mcp",
        },
    }
    expected_browser = {
        "command": NODE_BIN,
        "args": [PC_BROWSER_MCP_PATH],
        "env": {
            "HOME": str(HOME),
            "TMPDIR": str(CACHE_DIR / "tmp"),
            "LD_LIBRARY_PATH": "/data/user/0/com.vscodroid/files/usr/lib",
            "PC_BROWSER_PORT": "8792",
            "PC_BROWSER_CDP_PORT": "9222",
            "PC_BROWSER_GEOMETRY": "1280x800",
        },
    }
    expected_ida = {
        "command": NODE_BIN,
        "args": [IDA_MCP_PATH],
        "env": {
            "HOME": str(HOME),
            "TMPDIR": str(CACHE_DIR / "tmp"),
            "LD_LIBRARY_PATH": "/data/user/0/com.vscodroid/files/usr/lib",
            "WORKSPACE": str(WORKSPACE),
        },
    }
    changes: list[str] = []
    if servers.get("antigravity-mobile-hub") != expected_hub:
        servers["antigravity-mobile-hub"] = expected_hub
        changes.append("antigravity-mobile-hub")
    if Path(PC_BROWSER_MCP_PATH).exists() and servers.get("pc-browser") != expected_browser:
        servers["pc-browser"] = expected_browser
        changes.append("pc-browser")
    if Path(IDA_MCP_PATH).exists() and servers.get("ida-polyglot-workbench") != expected_ida:
        servers["ida-polyglot-workbench"] = expected_ida
        changes.append("ida-polyglot-workbench")
    if changes:
        write_json_atomic(MCP_CONFIG, data, indent=2)
        return f"Updated ~/.gemini/config/mcp_config.json ({', '.join(changes)})"
    return "OK ~/.gemini/config/mcp_config.json intact"


def get_expected_fullscreen_version() -> str:
    pkg = json.loads((VSIX_DIR / "package.json").read_text(encoding="utf-8"))
    return str(pkg["version"])


def ensure_fullscreen_extension() -> str:
    expected_ver = get_expected_fullscreen_version()
    expected_dir = EXT_DIR / f"local.antigravity-fullscreen-{expected_ver}"
    expected_vsix = VSIX_DIR / f"antigravity-fullscreen-{expected_ver}.vsix"
    src_ext = VSIX_DIR / "extension.js"
    inst_ext = expected_dir / "extension.js"
    needs_rebuild = (
        not expected_vsix.exists()
        or not expected_dir.exists()
        or (src_ext.exists() and (not inst_ext.exists() or inst_ext.read_text(encoding="utf-8") != src_ext.read_text(encoding="utf-8")))
    )

    if needs_rebuild:
        build_script = VSIX_DIR / "build_vsix.py"
        if build_script.exists():
            subprocess.run([str(WORKSPACE / ".venv" / "bin" / "python"), str(build_script)], check=True)

    if not expected_vsix.exists():
        return f"WARN: {expected_vsix.name} not found in tools/antigravity-fullscreen"

    # Remove older local.antigravity-fullscreen-* folders if expected version is installed
    for old in sorted(EXT_DIR.glob("local.antigravity-fullscreen-*")):
        if old.name != expected_dir.name:
            shutil.rmtree(old, ignore_errors=True)

    if expected_dir.exists() and not needs_rebuild:
        return f"OK {expected_dir.name} installed"

    vscodroid_cli = shutil.which("vscodroid") or "/data/data/com.vscodroid/files/server/vscode-reh/bin/remote-cli/vscodroid"
    if Path(vscodroid_cli).exists():
        res = subprocess.run(
            [vscodroid_cli, "--install-extension", str(expected_vsix), "--force"],
            check=False,
        )
        if res.returncode == 0:
            return f"Installed {expected_vsix.name}"
    if expected_dir.exists() and src_ext.exists():
        shutil.copy2(src_ext, inst_ext)
        return f"Updated {expected_dir.name}/extension.js"
    return "WARN: vscodroid CLI failed or not found"


def ensure_local_vsix_extension(vsix_dir: Path, ext_id: str, label: str) -> str:
    pkg_file = vsix_dir / "package.json"
    if not pkg_file.exists():
        return f"SKIP: {label} extension not present"
    pkg = json.loads(pkg_file.read_text(encoding="utf-8"))
    ver = str(pkg["version"])
    expected_dir = EXT_DIR / f"{ext_id}-{ver}"
    expected_vsix = vsix_dir / f"{pkg['name']}-{ver}.vsix"
    src_ext = vsix_dir / "extension.js"
    inst_ext = expected_dir / "extension.js"
    needs_rebuild = (
        not expected_vsix.exists()
        or not expected_dir.exists()
        or (src_ext.exists() and (not inst_ext.exists() or inst_ext.read_text(encoding="utf-8") != src_ext.read_text(encoding="utf-8")))
    )
    if needs_rebuild:
        build_script = vsix_dir / "build_vsix.py"
        if build_script.exists():
            subprocess.run([str(WORKSPACE / ".venv" / "bin" / "python"), str(build_script)], check=True)
    obsolete_file = EXT_DIR / ".obsolete"
    if expected_dir.exists() and not needs_rebuild:
        if not obsolete_file.exists():
            write_text_atomic(obsolete_file, "{}")
        return f"OK {expected_dir.name} installed"
    vscodroid_cli = shutil.which("vscodroid") or "/data/data/com.vscodroid/files/server/vscode-reh/bin/remote-cli/vscodroid"
    if Path(vscodroid_cli).exists() and expected_vsix.exists():
        res = subprocess.run([vscodroid_cli, "--install-extension", str(expected_vsix), "--force"], check=False)
        if res.returncode == 0:
            if not obsolete_file.exists():
                write_text_atomic(obsolete_file, "{}")
            return f"Installed {expected_vsix.name}"
    if expected_vsix.exists() and expected_dir.exists() and src_ext.exists():
        shutil.copy2(src_ext, inst_ext)
        return f"Updated {expected_dir.name}/extension.js"
    return f"WARN: vscodroid CLI or {label} VSIX not found"


def ensure_pc_browser_extension() -> str:
    return ensure_local_vsix_extension(PC_BROWSER_VSIX_DIR, "local.pc-browser", "pc-browser")


def ensure_ida_workbench_extension() -> str:
    return ensure_local_vsix_extension(IDA_VSIX_DIR, "local.ida-workbench", "ida-workbench")


def ensure_ascend_offline_ai_extension() -> str:
    return ensure_local_vsix_extension(ASCEND_AI_VSIX_DIR, "local.ascend-offline-ai", "ascend-offline-ai")


def ensure_ida_tcbin_trampolines() -> str:
    setup_script = WORKSPACE / "tools" / "ida-workbench" / "setup_wrappers.py"
    manifest = Path("/data/data/com.vscodroid/pc/toolchain_manifest.json")
    if not setup_script.exists() or not manifest.exists():
        return "SKIP: ida-workbench toolchains not installed"
    subprocess.run([str(WORKSPACE / ".venv" / "bin" / "python"), str(setup_script)], check=True)
    return "OK tcbin trampolines synced"


def merge_settings_file(
    path: Path,
    overrides: dict,
    *,
    remove_keys: tuple[str, ...] = (),
    terminal_env: dict | None = None,
    create_if_missing: bool = False,
) -> str:
    if not path.exists():
        if not create_if_missing:
            return f"SKIP: {path} not found"
        data: dict = {}
    else:
        data = json.loads(path.read_text(encoding="utf-8"))

    changed = False
    for key in remove_keys:
        if key in data:
            del data[key]
            changed = True

    for key, val in overrides.items():
        if data.get(key) != val:
            data[key] = val
            changed = True

    if terminal_env:
        env = data.setdefault("terminal.integrated.env.linux", {})
        for key, val in terminal_env.items():
            if env.get(key) != val:
                env[key] = val
                changed = True

    if changed or not path.exists():
        write_json_atomic(path, data, indent=4)
        return f"Updated {path.relative_to(VSCODROID_ROOT) if VSCODROID_ROOT in path.parents else path}"
    return f"OK {path.relative_to(VSCODROID_ROOT) if VSCODROID_ROOT in path.parents else path} intact"


def ensure_bashrc() -> str:
    text = BASHRC.read_text(encoding="utf-8") if BASHRC.exists() else ""
    if BASHRC_START in text and BASHRC_END in text:
        pre = text.split(BASHRC_START)[0].rstrip()
        post = text.split(BASHRC_END, 1)[1].lstrip("\n")
        new_text = pre + "\n" + BASHRC_BLOCK + ("\n" + post if post else "")
    else:
        new_text = text.rstrip() + "\n" + BASHRC_BLOCK
    if new_text != text:
        BASHRC.write_text(new_text, encoding="utf-8")
        return "Updated ~/.bashrc compute & bridge block"
    return "OK ~/.bashrc compute & bridge block intact"


def clean_temp_and_caches() -> list[str]:
    summary: list[str] = []

    obsolete_file = EXT_DIR / ".obsolete"
    removed_ext = 0
    if obsolete_file.exists():
        try:
            obsolete = json.loads(obsolete_file.read_text(encoding="utf-8"))
            if isinstance(obsolete, dict):
                for name in list(obsolete.keys()):
                    target = EXT_DIR / name
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                        removed_ext += 1
                if obsolete:
                    obsolete_file.write_text("{}", encoding="utf-8")
        except Exception:
            pass
    summary.append(f"Cleaned obsolete extensions: {removed_ext}")

    for rel in ("pycache", "pip", "npm-cache", "crash-logs"):
        d = CACHE_DIR / rel
        if d.exists():
            for child in d.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    try:
                        child.unlink()
                    except OSError:
                        pass

    tmp_dir = CACHE_DIR / "tmp"
    removed_tmp = 0
    if tmp_dir.exists():
        for entry in os.scandir(tmp_dir):
            try:
                st = entry.stat(follow_symlinks=False)
                if stat.S_ISSOCK(st.st_mode) or stat.S_ISFIFO(st.st_mode):
                    continue
                if entry.name.startswith("tmux-") or entry.name.startswith(".X") or entry.name in ("vscodroid-processes.json", ".X11-unix", "adb-server.log"):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    os.unlink(entry.path)
                removed_tmp += 1
            except OSError:
                pass
    summary.append(f"Cleaned cache/tmp entries: {removed_tmp}")

    logs_dir = DATA_DIR / "logs"
    if logs_dir.exists():
        exthosts = sorted(
            [p for p in logs_dir.glob("exthost*") if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in exthosts[1:]:
            shutil.rmtree(old, ignore_errors=True)

    ag_logs = HOME / ".gemini" / "antigravity" / "log"
    if ag_logs.exists():
        cli_logs = sorted(ag_logs.glob("cli-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in cli_logs[2:]:
            try:
                old.unlink()
            except OSError:
                pass

    for extra in (
        DATA_DIR / "CachedExtensionVSIXs",
        HOME / ".cache" / "typescript",
        HOME / ".cache" / "Microsoft",
        WORKSPACE / ".pytest_cache",
    ):
        if extra.exists():
            if extra.name == "CachedExtensionVSIXs":
                for child in extra.iterdir():
                    shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink(missing_ok=True)
            else:
                shutil.rmtree(extra, ignore_errors=True)

    summary.append("Pruned old logs, VSIX cache, and workspace test caches")
    return summary


def ensure_rf_sentinel_pth() -> str:
    rf_dir = WORKSPACE / "rf-sentinel-5g"
    pth_file = WORKSPACE / ".venv" / "lib" / "python3.14" / "site-packages" / "rf_sentinel_5g.pth"
    if not rf_dir.is_dir() or not pth_file.parent.is_dir():
        return "SKIP: rf-sentinel-5g or .venv site-packages missing"
    desired = f"{rf_dir}\n"
    if pth_file.exists() and pth_file.read_text(encoding="utf-8") == desired:
        return "OK rf-sentinel-5g editable .pth intact"
    write_text_atomic(pth_file, desired)
    return "Synced rf-sentinel-5g editable .pth"


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify, clean & restore Antigravity mobile workstation setup")
    parser.add_argument("--clean", action="store_true", help="Clean temp files, caches, obsolete extensions, and old logs")
    parser.add_argument("--reinstall-deps", action="store_true", help="Reinstall Python requirements.txt with --only-binary=:all:")
    args = parser.parse_args()

    print("=== Antigravity Workstation Verification ===")
    for line in patch_antigravity_containers():
        print(" -", line)
    for line in silence_phantom_notifications():
        print(" -", line)
    print(" -", ensure_fullscreen_extension())
    print(" -", ensure_pc_browser_extension())
    print(" -", ensure_ida_workbench_extension())
    print(" -", ensure_ascend_offline_ai_extension())
    print(" -", ensure_ida_tcbin_trampolines())
    print(" -", ensure_rf_sentinel_pth())
    print(" -", ensure_mcp_config())
    print(" -", merge_settings_file(MACHINE_SETTINGS, MACHINE_OVERRIDES, remove_keys=MACHINE_REMOVED_KEYS, terminal_env=TERMINAL_ENV_OVERRIDES))
    print(" -", merge_settings_file(USER_SETTINGS, USER_OVERRIDES, remove_keys=USER_REMOVED_KEYS, create_if_missing=True))
    print(" -", merge_settings_file(WORKSPACE_SETTINGS, WORKSPACE_OVERRIDES, create_if_missing=True))
    print(" -", ensure_bashrc())
    omni_ks = WORKSPACE / "android-antigravity-omni" / "omni-release.keystore"
    ws_ks = WORKSPACE / "antigravity-workstation" / "workstation-release.keystore"
    ide_ks = WORKSPACE / "android_ide" / "antigravity-release.keystore"
    hub_db = HOME / ".gemini" / "antigravity" / "mobile_hub.db"
    ws_tok = HOME / ".vscodroid" / "workstation_bridge_token"
    stations = HOME / ".vscodroid" / "stations.json"
    pc_manifest = Path("/data/data/com.vscodroid/pc/manifest.json")
    tc_manifest = Path("/data/data/com.vscodroid/pc/toolchain_manifest.json")
    distro_base = Path("/data/data/com.vscodroid/pc/usr/var/lib/proot-distro/installed-rootfs")
    ubuntu_root = distro_base / "ubuntu"
    kali_root = distro_base / "kali"
    print(
        " - OK persistent stack: "
        f"omni_ks={'YES' if omni_ks.exists() else 'NO'}, "
        f"ws_ks={'YES' if ws_ks.exists() else 'NO'}, "
        f"ide_ks={'YES' if ide_ks.exists() else 'NO'}, "
        f"hub_db={'YES' if hub_db.exists() else 'NO'}, "
        f"ws_token={'YES' if ws_tok.exists() else 'NO'}, "
        f"stations={'YES' if stations.exists() else 'NO'}, "
        f"pc_browser={'YES' if pc_manifest.exists() else 'NO'}, "
        f"toolchains={'YES' if tc_manifest.exists() else 'NO'}, "
        f"ubuntu={'YES' if ubuntu_root.is_dir() else 'NO'}, "
        f"kali={'YES' if kali_root.is_dir() else 'NO'}"
    )

    if args.clean:
        print("=== Antigravity Workstation Cleanup ===")
        for line in clean_temp_and_caches():
            print(" -", line)

    if args.reinstall_deps:
        req = WORKSPACE / "requirements.txt"
        py_bin = WORKSPACE / ".venv" / "bin" / "python"
        if py_bin.exists() and req.exists():
            subprocess.run(
                [str(py_bin), "-m", "pip", "install", "--only-binary=:all:", "-r", str(req)],
                check=True,
            )
            print(" - Reinstalled Python dependencies cleanly")


if __name__ == "__main__":
    main()
