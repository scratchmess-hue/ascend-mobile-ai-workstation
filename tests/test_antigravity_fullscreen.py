"""End-to-end & unit verification for Antigravity Standalone Mobile v3.0.0 and VSCodroid stability."""

from __future__ import annotations

import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

HOME = Path.home()
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
EXT_ROOT = WORKSPACE / "tools" / "antigravity-fullscreen"
INSTALLED_EXT_DIR = HOME / ".vscodroid" / "extensions"
MACHINE_SETTINGS = HOME / ".vscodroid" / "data" / "Machine" / "settings.json"
USER_SETTINGS = HOME / ".vscodroid" / "data" / "User" / "settings.json"
WORKSPACE_SETTINGS = WORKSPACE / ".vscode" / "settings.json"
FULLSCREEN_LOG = HOME / ".vscodroid" / "antigravity-fullscreen.log"


def test_vsix_package_integrity() -> None:
    pkg = json.loads((EXT_ROOT / "package.json").read_text(encoding="utf-8"))
    assert pkg["version"] == "3.0.0"
    menus = pkg.get("contributes", {}).get("menus", {})
    assert any(m["command"] == "antigravityFullscreen.quickNav" for m in menus.get("view/title", []))
    assert any(m["command"] == "antigravityFullscreen.toggleFullScreen" for m in menus.get("view/title", []))
    assert any(m["command"] == "antigravityFullscreen.focusFullScreen" for m in menus.get("editor/title", []))
    assert any(m["command"] == "antigravityFullscreen.quickNav" for m in menus.get("editor/title", []))
    vsix = EXT_ROOT / f"antigravity-fullscreen-{pkg['version']}.vsix"
    assert vsix.exists(), f"Missing {vsix}"
    with zipfile.ZipFile(vsix) as zf:
        names = set(zf.namelist())
        for required in (
            "[Content_Types].xml",
            "extension.vsixmanifest",
            "extension/package.json",
            "extension/extension.js",
            "extension/README.md",
        ):
            assert required in names, f"Missing {required} inside VSIX"


def test_installed_extensions_clean() -> None:
    assert (INSTALLED_EXT_DIR / "local.antigravity-fullscreen-3.0.0").is_dir()
    old = [p for p in INSTALLED_EXT_DIR.glob("local.antigravity-fullscreen-*") if p.name != "local.antigravity-fullscreen-3.0.0"]
    assert not old, f"Found stale fullscreen extensions: {old}"

    # Verify google.google-antigravity uses panel container
    ag_pkgs = list(INSTALLED_EXT_DIR.glob("google.google-antigravity-*/package.json"))
    assert ag_pkgs, "google.google-antigravity extension not found"
    for pkg_path in ag_pkgs:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
        vc = data["contributes"]["viewsContainers"]
        assert "panel" in vc and "activitybar" not in vc

    # Verify .obsolete is empty
    obsolete = json.loads((INSTALLED_EXT_DIR / ".obsolete").read_text(encoding="utf-8"))
    assert obsolete == {}


def test_settings_consistent_and_lag_free() -> None:
    machine = json.loads(MACHINE_SETTINGS.read_text(encoding="utf-8"))
    user = json.loads(USER_SETTINGS.read_text(encoding="utf-8"))
    ws = json.loads(WORKSPACE_SETTINGS.read_text(encoding="utf-8"))

    for label, cfg in (("Machine", machine), ("User", user)):
        assert cfg["workbench.panel.defaultLocation"] == "bottom", label
        assert cfg["workbench.panel.opensMaximized"] == "always", label
        assert cfg["workbench.panel.showLabels"] is False, label
        assert cfg["workbench.reduceMotion"] == "on", label
        assert cfg["workbench.sash.size"] == 4, label
        assert cfg["antigravityFullscreen.silencePhantomNotifications"] is True, label
        assert cfg["workbench.activityBar.location"] == "hidden", label
        assert cfg["workbench.statusBar.visible"] is True, label
        assert cfg["window.commandCenter"] is True, label
        assert cfg["workbench.navigationControl.enabled"] is True, label
        assert cfg["extensions.autoUpdate"] in (False, "off"), label
        assert cfg["vscodroid.layout.autoHideSideBar"] == "auto", label
        assert cfg["terminal.integrated.gpuAcceleration"] == "off", label
        assert cfg["antigravityFullscreen.enabled"] is True, label
        assert cfg["antigravityFullscreen.keepFullScreen"] is True, label
        assert "chat.commandCenter.enabled" not in cfg, label
        assert "antigravityFullscreen.dockedInSecondarySideBar" not in cfg, label
        assert "vscodroid.server.heapCeilingMb" not in cfg, label
        assert "**/.venv/**" in cfg["files.watcherExclude"], label
        assert "**/node_modules/**" in cfg["files.watcherExclude"], label
        assert "**/.android_toolchain/**" in cfg["files.watcherExclude"], label

    assert machine["vscodroid.antigravity.runEngine"] is True
    assert ws["vscodroid.layout.autoHideSideBar"] == "auto"
    assert "**/.venv/**" in ws["files.watcherExclude"]


def test_live_fullscreen_log_error_free() -> None:
    assert FULLSCREEN_LOG.exists()
    content = FULLSCREEN_LOG.read_text(encoding="utf-8")
    assert "activate v3.0.0" in content
    assert "OK cmd: antigravity.panel.focus" in content
    for bad in ("FAIL ", "ERR ", "SKIP "):
        assert bad not in content, f"Unexpected error in fullscreen log:\n{content}"


def test_extension_js_controller_behavior() -> None:
    script = r"""
const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const Module = require('module');

const commandsLog = [];
const configStore = {
  'antigravityFullscreen.enabled': true,
  'antigravityFullscreen.minimalMobileUI': true,
  'antigravityFullscreen.keepFullScreen': true,
  'antigravityFullscreen.autoHealOnUpgrade': true,
  'antigravityFullscreen.startupDelayMs': 10,
};
let infoMessages = [];
let windowStateListener = null;

const mockVscode = {
  ConfigurationTarget: { Global: 1 },
  commands: {
    registerCommand: (id, cb) => ({ id, cb, dispose() {} }),
    executeCommand: async (cmd) => {
      commandsLog.push(cmd);
    },
  },
  workspace: {
    getConfiguration: (section) => ({
      get: (key, def) => {
        const full = section ? `${section}.${key}` : key;
        return full in configStore ? configStore[full] : def;
      },
      inspect: (key) => ({ globalValue: configStore[key] }),
      update: async (key, val) => {
        configStore[key] = val;
      },
    }),
  },
  extensions: {
    getExtension: (id) =>
      id === 'google.google-antigravity'
        ? { isActive: true, activate: async () => {} }
        : null,
  },
  window: {
    showInformationMessage: (msg) => {
      infoMessages.push(msg);
    },
    onDidChangeWindowState: (cb) => {
      windowStateListener = cb;
      return { dispose() {} };
    },
  },
};

const origLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === 'vscode') return mockVscode;
  return origLoad.apply(this, arguments);
};

const ext = require(process.argv[2]);
const { _internal } = ext;

(async () => {
  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'ag-fs-test-'));
  try {
    // 1. Validate TAKEOVER_SETTINGS contains no unregistered chat.commandCenter.enabled
    assert.strictEqual('chat.commandCenter.enabled' in _internal.TAKEOVER_SETTINGS, false);
    assert.strictEqual(_internal.TAKEOVER_SETTINGS['window.commandCenter'], true);
    assert.strictEqual(_internal.TAKEOVER_SETTINGS['workbench.navigationControl.enabled'], true);
    assert.strictEqual(_internal.TAKEOVER_SETTINGS['workbench.statusBar.visible'], true);
    assert.strictEqual(_internal.TAKEOVER_SETTINGS['vscodroid.layout.autoHideSideBar'], 'auto');
    assert.strictEqual(_internal.TAKEOVER_SETTINGS['workbench.panel.opensMaximized'], 'always');
    assert.strictEqual(_internal.TAKEOVER_SETTINGS['workbench.reduceMotion'], 'on');

    // 2. Test atomic self-healing + idempotency
    const extDir = path.join(tmpRoot, 'extensions');
    const agDir = path.join(extDir, 'google.google-antigravity-9.9.9');
    fs.mkdirSync(agDir, { recursive: true });
    const agPkgPath = path.join(agDir, 'package.json');
    fs.writeFileSync(
      agPkgPath,
      JSON.stringify({ contributes: { viewsContainers: { activitybar: [{ id: 'antigravity-sidebar' }] } } }),
      'utf8'
    );
    const logs = [];
    const healed1 = _internal.autoHealAntigravityContainer(extDir, (m) => logs.push(m));
    assert.strictEqual(healed1, true);
    assert.strictEqual(fs.existsSync(agPkgPath + '.bak'), true);
    const patched = JSON.parse(fs.readFileSync(agPkgPath, 'utf8'));
    assert.ok(patched.contributes.viewsContainers.panel);
    assert.strictEqual(patched.contributes.viewsContainers.activitybar, undefined);
    const healed2 = _internal.autoHealAntigravityContainer(extDir, (m) => logs.push(m));
    assert.strictEqual(healed2, false);

    // 3. Test reload-loop cooldown guard
    const stampPath = path.join(tmpRoot, '.heal-ts');
    assert.strictEqual(_internal.canTriggerHealReload(stampPath, 100000), true);
    assert.strictEqual(_internal.canTriggerHealReload(stampPath, 105000), false);
    assert.strictEqual(_internal.canTriggerHealReload(stampPath, 170000), true);

    // 4. Test controller focus, toggle, workspace pause, and debounced window focus
    const paths = {
      vscodroidDir: tmpRoot,
      logPath: path.join(tmpRoot, 'fs.log'),
      extDir,
      healStampPath: stampPath,
    };
    const logger = _internal.createLogger(paths.logPath);
    logger.reset();
    const ctrl = _internal.createController(mockVscode, paths, logger);

    commandsLog.length = 0;
    await ctrl.focusFullScreen({ forceCyclePanel: true, closeEditors: true });
    assert.deepStrictEqual(commandsLog, [
      'workbench.action.closeSidebar',
      'workbench.action.closeAuxiliaryBar',
      'workbench.action.closeAllEditors',
      'workbench.action.closePanel',
      'antigravity.panel.focus',
    ]);
    assert.strictEqual(ctrl.getState().workspaceMode, false);

    // Toggle to workspace mode -> pauses window focus hijack
    commandsLog.length = 0;
    await ctrl.toggleFullScreen();
    assert.strictEqual(ctrl.getState().workspaceMode, true);
    assert.deepStrictEqual(commandsLog, ['workbench.action.toggleMaximizedPanel']);

    commandsLog.length = 0;
    ctrl.handleWindowFocus(false);
    ctrl.handleWindowFocus(true);
    await new Promise((r) => setTimeout(r, 450));
    assert.deepStrictEqual(commandsLog, [], 'Window focus must not hijack Workspace mode');

    // Rapid double toggle is debounced (no glitchy flip-flop)
    await new Promise((r) => setTimeout(r, 400));
    commandsLog.length = 0;
    await ctrl.toggleFullScreen();
    assert.strictEqual(ctrl.getState().workspaceMode, false);
    assert.ok(commandsLog.includes('antigravity.panel.focus'));
    const before = commandsLog.length;
    const second = await ctrl.toggleFullScreen();
    assert.strictEqual(second, false, 'second toggle inside debounce window ignored');
    assert.strictEqual(commandsLog.length, before);

    // Transient focus blip (keyboard/menu) must NOT touch layout
    commandsLog.length = 0;
    ctrl.handleWindowFocus(false);
    ctrl.handleWindowFocus(true);
    await new Promise((r) => setTimeout(r, 450));
    assert.deepStrictEqual(commandsLog, [], 'short blur/focus must be ignored');

    // Phantom toast silencer: idempotent + reversible marker
    const pmDir = path.join(extDir, 'vscodroid.vscodroid-process-monitor-9.9.9');
    fs.mkdirSync(pmDir, { recursive: true });
    fs.writeFileSync(path.join(pmDir, 'extension.js'),
      'x\n    if (total >= error && !criticalShownAtThreshold) {\n    } else if (total >= soft && !warningShownAtThreshold) {\n}');
    assert.strictEqual(_internal.silenceVscodroidPhantomToasts(extDir, () => {}), true);
    assert.strictEqual(_internal.silenceVscodroidPhantomToasts(extDir, () => {}), false);
    const patchedPm = fs.readFileSync(path.join(pmDir, 'extension.js'), 'utf8');
    assert.ok(patchedPm.includes(_internal.PHANTOM_SILENCE_MARKER));
    assert.ok(fs.existsSync(path.join(pmDir, 'extension.js.bak')));

    // Navigation tracking: opening an editor from maximized panel closes panel and reveals editor; closing last editor returns to Antigravity fullscreen
    mockVscode.window.visibleTextEditors = [{ document: { uri: { scheme: 'output', toString: () => 'output:tasks' } } }];
    assert.strictEqual(_internal.hasVisibleRealEditor(mockVscode), false, 'Output channel must not count as real editor');

    const ctrl2 = _internal.createController(mockVscode, paths, logger, { nowFn: () => 500000 });
    commandsLog.length = 0;
    mockVscode.window.activeTextEditor = { document: { uri: { scheme: 'file', toString: () => 'file:///tmp/a.md', fsPath: '/tmp/a.md' } } };
    mockVscode.window.visibleTextEditors = [mockVscode.window.activeTextEditor];
    assert.strictEqual(_internal.hasVisibleRealEditor(mockVscode), true);
    ctrl2.handleNavigationChange({ source: 'activeEditor', revealed: true });
    await new Promise((r) => setTimeout(r, 50));
    assert.strictEqual(ctrl2.getState().panelMaximized, false);
    assert.ok(commandsLog.includes('workbench.action.closePanel'), 'Opening an editor from fullscreen must close panel');
    assert.ok(commandsLog.includes('workbench.action.focusActiveEditorGroup'));

    // Returning to Antigravity fullscreen keeps tab, then clicking the same tab again via visibleEditors re-reveals it
    commandsLog.length = 0;
    await ctrl2.focusFullScreen({ forceCyclePanel: true, closeEditors: false, applySettings: false, focusPanel: true });
    assert.strictEqual(ctrl2.getState().panelMaximized, true);

    commandsLog.length = 0;
    const ctrl3 = _internal.createController(mockVscode, paths, logger, { nowFn: () => 505000 });
    mockVscode.window.activeTextEditor = undefined;
    mockVscode.window.visibleTextEditors = [];
    ctrl3.handleNavigationChange({ source: 'activeEditor', revealed: false });
    // Simulate open -> close last tab
    mockVscode.window.activeTextEditor = { document: { uri: { scheme: 'file', toString: () => 'file:///tmp/b.md', fsPath: '/tmp/b.md' } } };
    ctrl3.handleNavigationChange({ source: 'activeEditor', revealed: true });
    await new Promise((r) => setTimeout(r, 50));
    assert.strictEqual(ctrl3.getState().panelMaximized, false);

    commandsLog.length = 0;
    mockVscode.window.activeTextEditor = undefined;
    ctrl3.handleNavigationChange({ source: 'tabs', revealed: false });
    await new Promise((r) => setTimeout(r, 250));
    assert.ok(commandsLog.includes('antigravity.panel.focus'), 'Closing last editor must restore Antigravity fullscreen');
    assert.strictEqual(ctrl3.getState().panelMaximized, true);
    ctrl2.dispose();
    ctrl3.dispose();

    // Health check & clean dispose
    const health = await ctrl.healthCheck();
    assert.strictEqual(health.version, '3.0.0');
    assert.strictEqual(health.antigravityActive, true);
    // Bridge identity checks (reject foreign services on :8796 / :8790)
    const ctrlBridge = _internal.createController(mockVscode, paths, logger, {
      probeFn: async (port) => {
        if (port === 8796) return { ok: true, json: { ok: true, service: 'rf-sentinel-bridge' } };
        if (port === 8790) return { ok: true, json: { status: 'ok', service: 'antigravity-gemini-bridge' } };
        return { ok: false, json: null };
      },
    });
    assert.strictEqual(await ctrlBridge.ensureWorkstationBridge(), false);
    assert.strictEqual(await ctrlBridge.ensureGeminiBridge(), true);
    ctrlBridge.dispose();
    ctrl.dispose();
    assert.strictEqual(ctrl.getState().disposed, true);

    console.log('ALL_NODE_TESTS_PASSED');
  } finally {
    fs.rmSync(tmpRoot, { recursive: true, force: true });
  }
})();
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
        tf.write(script)
        tf_path = tf.name
    try:
        res = subprocess.run(
            ["node", tf_path, str(EXT_ROOT / "extension.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"Node tests failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        assert "ALL_NODE_TESTS_PASSED" in res.stdout
    finally:
        Path(tf_path).unlink(missing_ok=True)
