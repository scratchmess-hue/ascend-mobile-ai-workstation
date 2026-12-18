'use strict';

const vscode = require('vscode');
const fs = require('fs');
const http = require('http');
const path = require('path');
const { execFile } = require('child_process');

const VERSION = '3.0.0';
const MAX_LOG_BYTES = 64 * 1024;
const HEAL_RELOAD_COOLDOWN_MS = 60 * 1000;
const TOGGLE_DEBOUNCE_MS = 350;
const RESUME_COOLDOWN_MS = 6000;
const LONG_AWAY_REFOCUS_MS = 30000;
const SUSPEND_DRIFT_MS = 15000;
const PHANTOM_SILENCE_MARKER = '/* antigravity-silence-phantom-toasts */';

const TAKEOVER_SETTINGS = Object.freeze({
  'chat.disableAIFeatures': true,
  'window.commandCenter': true,
  'window.menuBarVisibility': 'hidden',
  'window.confirmBeforeClose': 'never',
  'workbench.navigationControl.enabled': true,
  'workbench.layoutControl.enabled': false,
  'workbench.activityBar.location': 'hidden',
  'workbench.statusBar.visible': true,
  'workbench.editor.showTabs': 'multiple',
  'workbench.editor.editorActionsLocation': 'default',
  'workbench.editor.enablePreview': false,
  'workbench.startupEditor': 'none',
  'workbench.secondarySideBar.defaultVisibility': 'hidden',
  'workbench.panel.defaultLocation': 'bottom',
  'workbench.panel.opensMaximized': 'always',
  'workbench.panel.showLabels': false,
  'workbench.sash.size': 4,
  'workbench.tips.enabled': false,
  'workbench.welcomePage.walkthroughs.openOnInstall': false,
  'workbench.reduceMotion': 'on',
  'workbench.list.smoothScrolling': false,
  'workbench.commandPalette.preserveInput': false,
  'editor.smoothScrolling': false,
  'editor.minimap.enabled': false,
  'terminal.integrated.enablePersistentSessions': false,
  'terminal.integrated.persistentSessionReviveProcess': 'never',
  'terminal.integrated.shellIntegration.enabled': false,
  'terminal.integrated.gpuAcceleration': 'off',
  'vscodroid.layout.autoHideSideBar': 'auto',
  'antigravity.autoOpenFiles': false,
  'antigravity.keybindingScheme': 'agy',
  'antigravity.heartbeatIntervalMs': 60000,
  'antigravity.serverStartupTimeoutMs': 120000,
});

const RESTORE_SETTINGS = Object.freeze({
  'window.commandCenter': true,
  'window.menuBarVisibility': 'classic',
  'workbench.activityBar.location': 'top',
  'workbench.statusBar.visible': true,
  'workbench.navigationControl.enabled': true,
  'workbench.layoutControl.enabled': true,
  'workbench.editor.showTabs': 'multiple',
  'workbench.editor.editorActionsLocation': 'default',
  'workbench.panel.opensMaximized': 'preserve',
  'workbench.panel.showLabels': true,
  'workbench.sash.size': 12,
  'vscodroid.layout.autoHideSideBar': 'auto',
});

function getPaths(homeDir) {
  const home = homeDir || process.env.HOME || '/tmp';
  const vscodroidDir = path.join(home, '.vscodroid');
  const agDir = path.join(home, '.gemini', 'antigravity');
  return {
    home,
    vscodroidDir,
    logPath: path.join(vscodroidDir, 'antigravity-fullscreen.log'),
    extDir: path.join(vscodroidDir, 'extensions'),
    healStampPath: path.join(vscodroidDir, '.antigravity-heal-reload-ts'),
    sessionStatePath: path.join(vscodroidDir, 'antigravity-session.json'),
    daemonDir: path.join(agDir, 'daemon'),
  };
}

function createLogger(logPath) {
  let bytesWritten = 0;

  function reset() {
    bytesWritten = 0;
    try {
      fs.mkdirSync(path.dirname(logPath), { recursive: true });
      fs.writeFileSync(logPath, '', 'utf8');
    } catch (_) {}
  }

  function log(msg) {
    try {
      const line = `[${new Date().toISOString()}] ${msg}\n`;
      if (bytesWritten + line.length > MAX_LOG_BYTES) {
        fs.writeFileSync(logPath, '[log rotated]\n', 'utf8');
        bytesWritten = 14;
      }
      fs.appendFileSync(logPath, line, 'utf8');
      bytesWritten += line.length;
    } catch (_) {}
  }

  return { reset, log };
}

function writeFileAtomic(filePath, content) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmpPath = `${filePath}.tmp.${process.pid}.${Date.now()}`;
  fs.writeFileSync(tmpPath, content, 'utf8');
  fs.renameSync(tmpPath, filePath);
}

function autoHealAntigravityContainer(extDir, log) {
  let patchedAny = false;
  try {
    if (!fs.existsSync(extDir)) {
      return false;
    }
    for (const entry of fs.readdirSync(extDir)) {
      if (!entry.startsWith('google.google-antigravity-')) {
        continue;
      }
      const pkgPath = path.join(extDir, entry, 'package.json');
      if (!fs.existsSync(pkgPath)) {
        continue;
      }
      const raw = fs.readFileSync(pkgPath, 'utf8');
      const data = JSON.parse(raw);
      const vc = data && data.contributes && data.contributes.viewsContainers;
      if (vc && vc.activitybar) {
        const bakPath = `${pkgPath}.bak`;
        if (!fs.existsSync(bakPath)) {
          fs.copyFileSync(pkgPath, bakPath);
        }
        vc.panel = vc.activitybar;
        delete vc.activitybar;
        writeFileAtomic(pkgPath, JSON.stringify(data, null, '\t'));
        log(`HEALED ${entry} viewsContainers -> panel after upgrade`);
        patchedAny = true;
      }
    }
  } catch (err) {
    log(`autoHeal error: ${err && err.message ? err.message : String(err)}`);
  }
  return patchedAny;
}

/**
 * Upgrade-proof, reversible silencer for VSCodroid's intrusive phantom-process
 * toast popups (`showWarningMessage` / `showErrorMessage`) inside
 * `vscodroid.vscodroid-process-monitor-*`. Keeps status-bar counts, the
 * `vscodroid.showProcesses` command, and `offerAntigravityEngine()` intact.
 */
function silenceVscodroidPhantomToasts(extDir, log) {
  let patchedAny = false;
  try {
    if (!fs.existsSync(extDir)) {
      return false;
    }
    for (const entry of fs.readdirSync(extDir)) {
      if (!entry.startsWith('vscodroid.vscodroid-process-monitor-')) {
        continue;
      }
      const extJsPath = path.join(extDir, entry, 'extension.js');
      if (!fs.existsSync(extJsPath)) {
        continue;
      }
      const raw = fs.readFileSync(extJsPath, 'utf8');
      if (raw.includes(PHANTOM_SILENCE_MARKER)) {
        continue;
      }
      let patched = raw;
      const errTarget = 'if (total >= error && !criticalShownAtThreshold) {';
      const warnTarget = '} else if (total >= soft && !warningShownAtThreshold) {';
      if (patched.includes(errTarget) && patched.includes(warnTarget)) {
        patched = patched.replace(
          errTarget,
          `if (false && ${PHANTOM_SILENCE_MARKER} total >= error && !criticalShownAtThreshold) {`
        );
        patched = patched.replace(
          warnTarget,
          `} else if (false && ${PHANTOM_SILENCE_MARKER} total >= soft && !warningShownAtThreshold) {`
        );
        const bakPath = `${extJsPath}.bak`;
        if (!fs.existsSync(bakPath)) {
          fs.copyFileSync(extJsPath, bakPath);
        }
        writeFileAtomic(extJsPath, patched);
        log(`SILENCED phantom process toasts in ${entry}`);
        patchedAny = true;
      }
    }
  } catch (err) {
    log(`silencePhantomToasts error: ${err && err.message ? err.message : String(err)}`);
  }
  return patchedAny;
}

function canTriggerHealReload(healStampPath, nowMs = Date.now()) {
  try {
    if (fs.existsSync(healStampPath)) {
      const last = Number(fs.readFileSync(healStampPath, 'utf8').trim());
      if (Number.isFinite(last) && nowMs - last < HEAL_RELOAD_COOLDOWN_MS) {
        return false;
      }
    }
    fs.mkdirSync(path.dirname(healStampPath), { recursive: true });
    fs.writeFileSync(healStampPath, String(nowMs), 'utf8');
    return true;
  } catch (_) {
    return true;
  }
}

function readLatestHubDescriptor(daemonDir) {
  try {
    if (!fs.existsSync(daemonDir)) {
      return null;
    }
    const candidates = fs
      .readdirSync(daemonDir)
      .filter((f) => f.startsWith('hub_') && f.endsWith('.json'))
      .map((f) => {
        const full = path.join(daemonDir, f);
        return { full, mtimeMs: fs.statSync(full).mtimeMs };
      })
      .sort((a, b) => b.mtimeMs - a.mtimeMs);
    for (const item of candidates) {
      try {
        const data = JSON.parse(fs.readFileSync(item.full, 'utf8'));
        if (data && Number.isFinite(data.httpPort)) {
          return data;
        }
      } catch (_) {}
    }
  } catch (_) {}
  return null;
}

function probeLocalHttp(port, probePath = '/healthz', timeoutMs = 2500) {
  return new Promise((resolve) => {
    if (!Number.isFinite(port) || port <= 0) {
      resolve({ ok: false, statusCode: 0, error: 'invalid_port' });
      return;
    }
    let settled = false;
    const finish = (result) => {
      if (!settled) {
        settled = true;
        resolve(result);
      }
    };
    const req = http.request(
      {
        host: '127.0.0.1',
        port,
        path: probePath,
        method: 'GET',
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          let json = null;
          try {
            json = JSON.parse(text);
          } catch (_) {}
          finish({ ok: res.statusCode >= 200 && res.statusCode < 500, statusCode: res.statusCode, json });
        });
      }
    );
    req.on('timeout', () => {
      req.destroy();
      finish({ ok: false, statusCode: 0, error: 'timeout' });
    });
    req.on('error', (err) => {
      finish({ ok: false, statusCode: 0, error: err && err.code ? err.code : 'network_error' });
    });
    req.end();
  });
}

function hasVisibleRealEditor(api) {
  try {
    const editors = api.window && api.window.visibleTextEditors;
    if (!Array.isArray(editors)) {
      return false;
    }
    return editors.some((ed) => {
      const scheme = ed && ed.document && ed.document.uri && ed.document.uri.scheme;
      return Boolean(ed && ed.document && scheme !== 'output' && scheme !== 'debug');
    });
  } catch (_) {}
  return false;
}

function getActiveTabKey(api) {
  try {
    const activeTab =
      api.window &&
      api.window.tabGroups &&
      api.window.tabGroups.activeTabGroup &&
      api.window.tabGroups.activeTabGroup.activeTab;
    if (activeTab) {
      const uri = activeTab.input && activeTab.input.uri && activeTab.input.uri.toString();
      return uri || activeTab.label || 'tab';
    }
    const ed = api.window && api.window.activeTextEditor;
    if (ed && ed.document && ed.document.uri) {
      return ed.document.uri.toString();
    }
  } catch (_) {}
  return null;
}

function hasActiveEditorOrArtifactTab(api) {
  try {
    if (api.window && api.window.activeTextEditor) {
      return true;
    }
    const groups = api.window && api.window.tabGroups;
    if (groups && groups.activeTabGroup && groups.activeTabGroup.activeTab) {
      return true;
    }
    if (groups && Array.isArray(groups.all)) {
      for (const g of groups.all) {
        if (g && Array.isArray(g.tabs) && g.tabs.length > 0) {
          return true;
        }
      }
    }
  } catch (_) {}
  return false;
}

function createController(api, paths, logger, options = {}) {
  const nowFn = options.nowFn || (() => Date.now());
  const probeFn = options.probeFn || probeLocalHttp;

  let disposed = false;
  let workspaceMode = false;
  let panelMaximized = true;
  let hadEditorTabs = hasActiveEditorOrArtifactTab(api);
  let lastActiveTabKey = getActiveTabKey(api);
  let navSuppressUntil = 0;
  let settingsAppliedOnce = false;
  let transitionInFlight = false;
  let lastToggleAt = 0;
  let lastBlurAt = 0;
  let lastResumeActionAt = 0;
  let wakeCount = 0;
  let lastWakeAt = null;
  let lastTickWallMs = nowFn();
  let lastHubStatus = { healthy: null, port: null, pid: null, checkedAt: null };
  let lastPhoneMcpStatus = { online: false, backend: 'UNAVAILABLE', accessibilityConnected: false, checkedAt: null };
  let autoWakeAttempted = false;
  let phoneStatusListener = null;
  let queue = Promise.resolve();
  const timers = new Set();
  const intervals = new Set();

  function sleep(ms) {
    return new Promise((resolve) => {
      if (disposed || ms <= 0) {
        resolve();
        return;
      }
      const handle = setTimeout(() => {
        timers.delete(handle);
        resolve();
      }, ms);
      timers.add(handle);
    });
  }

  function schedule(fn, ms) {
    if (disposed) {
      return null;
    }
    const handle = setTimeout(() => {
      timers.delete(handle);
      if (!disposed) {
        Promise.resolve(fn()).catch((err) => {
          logger.log(`scheduled error: ${err && err.message ? err.message : String(err)}`);
        });
      }
    }, ms);
    timers.add(handle);
    return handle;
  }

  function serialize(taskName, fn) {
    queue = queue
      .then(async () => {
        if (disposed) {
          return false;
        }
        return await fn();
      })
      .catch((err) => {
        logger.log(`ERR ${taskName}: ${err && err.message ? err.message : String(err)}`);
        return false;
      });
    return queue;
  }

  async function safeExecute(command, ...args) {
    if (disposed) {
      return false;
    }
    try {
      await api.commands.executeCommand(command, ...args);
      logger.log(`OK cmd: ${command}`);
      return true;
    } catch (err) {
      logger.log(`FAIL cmd: ${command} -> ${err && err.message ? err.message : String(err)}`);
      return false;
    }
  }

  async function safeUpdateGlobal(key, value) {
    if (disposed) {
      return false;
    }
    try {
      const cfg = api.workspace.getConfiguration();
      const inspected = cfg.inspect(key);
      if (inspected && inspected.globalValue === value) {
        return true;
      }
      await cfg.update(key, value, api.ConfigurationTarget.Global);
      logger.log(`SET global ${key} = ${JSON.stringify(value)}`);
      return true;
    } catch (err) {
      logger.log(`SKIP global ${key} -> ${err && err.message ? err.message : String(err)}`);
      return false;
    }
  }

  async function applySettingsMap(map) {
    for (const [key, value] of Object.entries(map)) {
      if (disposed) {
        return;
      }
      await safeUpdateGlobal(key, value);
    }
  }

  function persistSessionState(extra = {}) {
    try {
      const payload = {
        version: VERSION,
        updatedAt: new Date(nowFn()).toISOString(),
        mode: workspaceMode ? 'workspace' : 'fullscreen',
        panelMaximized,
        wakeCount,
        lastWakeAt,
        hub: lastHubStatus,
        ...extra,
      };
      writeFileAtomic(paths.sessionStatePath, JSON.stringify(payload, null, 2) + '\n');
    } catch (_) {}
  }

  async function waitForAntigravityExtension(timeoutMs = 8000) {
    const ext = api.extensions.getExtension('google.google-antigravity');
    if (!ext) {
      logger.log('google.google-antigravity not installed');
      return false;
    }
    if (ext.isActive) {
      return true;
    }
    try {
      await Promise.race([Promise.resolve(ext.activate()), sleep(timeoutMs)]);
    } catch (err) {
      logger.log(`antigravity activate wait warning: ${err && err.message ? err.message : String(err)}`);
    }
    return Boolean(ext.isActive);
  }

  async function focusFullScreen({
    forceCyclePanel = false,
    closeEditors = false,
    applySettings = false,
    focusPanel = true,
  } = {}) {
    return serialize('focusFullScreen', async () => {
      workspaceMode = false;
      navSuppressUntil = nowFn() + 1200;
      const cfg = api.workspace.getConfiguration('antigravityFullscreen');
      if (cfg.get('minimalMobileUI', true) && (applySettings || !settingsAppliedOnce)) {
        await applySettingsMap(TAKEOVER_SETTINGS);
        settingsAppliedOnce = true;
      }

      await waitForAntigravityExtension();
      if (disposed) {
        return false;
      }

      await safeExecute('workbench.action.closeSidebar');
      await safeExecute('workbench.action.closeAuxiliaryBar');
      if (closeEditors) {
        await safeExecute('workbench.action.closeAllEditors');
        hadEditorTabs = false;
        lastActiveTabKey = null;
      }

      if (forceCyclePanel || !panelMaximized) {
        await safeExecute('workbench.action.closePanel');
        await sleep(60);
      }

      let focused = true;
      if (focusPanel) {
        focused = await safeExecute('antigravity.panel.focus');
      }
      panelMaximized = true;
      navSuppressUntil = nowFn() + 500;
      persistSessionState();
      return focused;
    });
  }

  async function revealEditorArea(reason = 'editor_navigation') {
    if (disposed || workspaceMode || !panelMaximized) {
      return false;
    }
    panelMaximized = false;
    hadEditorTabs = true;
    persistSessionState();
    logger.log(`NAV (${reason}): collapsing panel to reveal editor`);
    return serialize('revealEditorArea', async () => {
      if (disposed || workspaceMode) {
        return false;
      }
      await safeExecute('workbench.action.closePanel');
      await safeExecute('workbench.action.focusActiveEditorGroup');
      return true;
    });
  }

  async function openExplorer() {
    return serialize('openExplorer', async () => {
      navSuppressUntil = nowFn() + 500;
      if (panelMaximized) {
        await safeExecute('workbench.action.closePanel');
        panelMaximized = false;
      }
      persistSessionState();
      return await safeExecute('workbench.view.explorer');
    });
  }

  async function openTerminal() {
    return serialize('openTerminal', async () => {
      navSuppressUntil = nowFn() + 500;
      panelMaximized = false;
      persistSessionState();
      return await safeExecute('workbench.action.terminal.focus');
    });
  }

  async function quickNav() {
    if (!api.window || typeof api.window.showQuickPick !== 'function') {
      return false;
    }
    const items = [
      { label: '$(comment-discussion) Antigravity Chat (Fullscreen)', id: 'chat' },
      { label: '$(search) Quick Open File...', id: 'quickOpen' },
      { label: '$(files) Explorer (Project Files)', id: 'explorer' },
      { label: '$(terminal) Terminal', id: 'terminal' },
      { label: '$(sparkle) Ascend Offline AI Studio (100% Local)', id: 'offlineAi' },
      { label: '$(globe) PC Browser (Desktop Chromium)', id: 'pcBrowser' },
      { label: '$(circuit-board) IDA / Polyglot Workbench', id: 'ida' },
      { label: '$(device-mobile) Android Omni Phone-MCP (Wake / Status)', id: 'phoneMcp' },
      { label: '$(arrow-left) Go Back', id: 'back' },
      { label: '$(arrow-right) Go Forward', id: 'forward' },
      {
        label: workspaceMode
          ? '$(screen-full) Switch to Antigravity Standalone Mode'
          : '$(layout) Switch to Workspace Mode',
        id: 'toggle',
      },
      { label: '$(close-all) Close All Editor Tabs & Return to Chat', id: 'closeAll' },
      { label: '$(gear) Settings', id: 'settings' },
    ];
    const picked = await api.window.showQuickPick(items, {
      placeHolder: 'Navigate to...',
    });
    if (!picked) {
      return false;
    }
    switch (picked.id) {
      case 'chat':
        return await focusFullScreen({
          forceCyclePanel: !panelMaximized || hasActiveEditorOrArtifactTab(api),
          closeEditors: false,
          applySettings: false,
          focusPanel: true,
        });
      case 'quickOpen':
        return await safeExecute('workbench.action.quickOpen');
      case 'explorer':
        return await openExplorer();
      case 'terminal':
        return await openTerminal();
      case 'offlineAi':
        return await safeExecute('ascendOfflineAi.open');
      case 'pcBrowser':
        return await safeExecute('pcBrowser.open');
      case 'ida':
        return await safeExecute('idaWorkbench.open');
      case 'phoneMcp':
        return await wakePhoneMcp({ silent: false });
      case 'back':
        return await safeExecute('workbench.action.navigateBack');
      case 'forward':
        return await safeExecute('workbench.action.navigateForward');
      case 'toggle':
        return await toggleFullScreen();
      case 'closeAll':
        return await focusFullScreen({
          forceCyclePanel: true,
          closeEditors: true,
          applySettings: false,
          focusPanel: true,
        });
      case 'settings':
        return await safeExecute('workbench.action.openSettings');
      default:
        return false;
    }
  }

  async function restoreFullUI({ silent = false } = {}) {
    return serialize('restoreFullUI', async () => {
      workspaceMode = true;
      navSuppressUntil = nowFn() + 1200;
      await applySettingsMap(RESTORE_SETTINGS);
      if (panelMaximized) {
        if (hasActiveEditorOrArtifactTab(api)) {
          await safeExecute('workbench.action.closePanel');
          await safeExecute('workbench.action.focusActiveEditorGroup');
        } else {
          await safeExecute('workbench.action.toggleMaximizedPanel');
        }
        panelMaximized = false;
      }
      navSuppressUntil = nowFn() + 400;
      persistSessionState();
      if (!silent && api.window && typeof api.window.showInformationMessage === 'function') {
        api.window.showInformationMessage(
          'Workspace UI restored. Tap Antigravity in the bottom bar or press Ctrl+Alt+A to return.'
        );
      }
      return true;
    });
  }

  async function toggleFullScreen() {
    const now = nowFn();
    if (transitionInFlight || now - lastToggleAt < TOGGLE_DEBOUNCE_MS) {
      logger.log('toggleFullScreen debounced (transition in progress)');
      return false;
    }
    transitionInFlight = true;
    lastToggleAt = now;
    try {
      if (workspaceMode) {
        return await focusFullScreen({
          forceCyclePanel: !panelMaximized || hasActiveEditorOrArtifactTab(api),
          closeEditors: false,
          applySettings: true,
          focusPanel: true,
        });
      }
      return await restoreFullUI({ silent: false });
    } finally {
      transitionInFlight = false;
    }
  }

  async function checkHubHealth() {
    const hub = readLatestHubDescriptor(paths.daemonDir);
    if (!hub) {
      lastHubStatus = { healthy: false, port: null, pid: null, checkedAt: new Date(nowFn()).toISOString() };
      return lastHubStatus;
    }
    const probe = await probeFn(hub.httpPort, '/healthz', 2500);
    lastHubStatus = {
      healthy: Boolean(probe && probe.ok),
      port: hub.httpPort,
      pid: hub.pid || null,
      statusCode: probe ? probe.statusCode : 0,
      checkedAt: new Date(nowFn()).toISOString(),
    };
    return lastHubStatus;
  }

  async function checkPhoneMcpHealth() {
    const probe = await probeFn(8788, '/health', 1200);
    const info = probe && probe.json && typeof probe.json === 'object' ? probe.json : null;
    lastPhoneMcpStatus = {
      online: Boolean(probe && probe.ok && info && info.status === 'ok'),
      backend: (info && info.backend) || 'UNAVAILABLE',
      accessibilityConnected: Boolean(info && info.accessibilityConnected),
      checkedAt: new Date(nowFn()).toISOString(),
    };
    if (typeof phoneStatusListener === 'function') {
      try {
        phoneStatusListener(lastPhoneMcpStatus);
      } catch (_) {}
    }
    return lastPhoneMcpStatus;
  }

  function tryAdbWakePhoneMcp() {
    return new Promise((resolve) => {
      const adbBin = '/data/user/0/com.vscodroid/files/usr/libexec/pcbin/adb';
      if (!fs.existsSync(adbBin)) {
        resolve(false);
        return;
      }
      execFile(
        adbBin,
        ['shell', 'am', 'start-foreground-service', '-n', 'com.antigravity.omni/.service.OmniPhoneMcpService'],
        { timeout: 3500 },
        (err) => resolve(!err)
      );
    });
  }

  async function ensureGeminiBridge() {
    const bridgeProbe = await probeFn(8790, '/api/health', 800);
    if (
      bridgeProbe &&
      bridgeProbe.ok &&
      bridgeProbe.json &&
      bridgeProbe.json.status === 'ok' &&
      bridgeProbe.json.service === 'antigravity-gemini-bridge'
    ) {
      return true;
    }
    const pyBin = '/data/user/0/com.vscodroid/files/projects/.venv/bin/python';
    const ctlScript = '/data/user/0/com.vscodroid/files/projects/tools/gemini-bridge/bridge_ctl.py';
    if (fs.existsSync(pyBin) && fs.existsSync(ctlScript)) {
      execFile(pyBin, [ctlScript, 'start'], { timeout: 6000 }, () => {});
    }
    return false;
  }

  async function ensureWorkstationBridge() {
    const wsProbe = await probeFn(8796, '/health', 800);
    if (
      wsProbe &&
      wsProbe.ok &&
      wsProbe.json &&
      wsProbe.json.status === 'ok' &&
      wsProbe.json.service === 'antigravity-workstation-bridge'
    ) {
      return true;
    }
    if (wsProbe && wsProbe.ok && wsProbe.json && wsProbe.json.service) {
      logger.log(`Port 8796 occupied by ${wsProbe.json.service}; cannot auto-start ws-bridge`);
      return false;
    }
    const wsBin = '/data/user/0/com.vscodroid/files/usr/libexec/pcbin/ws-bridge';
    if (fs.existsSync(wsBin)) {
      execFile(wsBin, ['start'], { timeout: 6000 }, () => {});
    }
    return false;
  }

  async function wakePhoneMcp({ silent = true, allowUriWake = true } = {}) {
    await Promise.all([ensureWorkstationBridge(), ensureGeminiBridge()]);
    let st = await checkPhoneMcpHealth();
    if (st.online) {
      if (!silent && api.window && typeof api.window.showInformationMessage === 'function') {
        api.window.showInformationMessage(
          `Phone-MCP online (:8788) • backend=${st.backend} • accessibility=${st.accessibilityConnected ? 'ON' : 'OFF'}`
        );
      }
      return st;
    }
    const adbWoke = await tryAdbWakePhoneMcp();
    if (adbWoke) {
      await sleep(450);
      st = await checkPhoneMcpHealth();
      if (st.online) {
        logger.log('Phone-MCP woken in background via ADB');
        return st;
      }
    }
    if (allowUriWake && api.env && typeof api.env.openExternal === 'function' && api.Uri && typeof api.Uri.parse === 'function') {
      logger.log('Waking Antigravity Omni Phone-MCP in background via deep-link');
      try {
        await api.env.openExternal(api.Uri.parse('antigravity-omni://wake?background=1&return=com.vscodroid'));
        await sleep(900);
        st = await checkPhoneMcpHealth();
      } catch (_) {}
    }
    return st;
  }

  async function runWatchdogTick() {
    if (disposed) {
      return;
    }
    const cfg = api.workspace.getConfiguration('antigravityFullscreen');
    const intervalMs = Math.max(10000, Number(cfg.get('keepaliveIntervalMs', 45000)) || 45000);
    const now = nowFn();
    const expectedElapsed = intervalMs;
    const actualElapsed = now - lastTickWallMs;
    lastTickWallMs = now;

    if (actualElapsed > expectedElapsed + SUSPEND_DRIFT_MS) {
      wakeCount += 1;
      lastWakeAt = new Date(now).toISOString();
      logger.log(`WAKE detected after ${Math.round(actualElapsed / 1000)}s background/screen-off gap (wake #${wakeCount})`);
    }

    const hub = await checkHubHealth();
    if (!hub.healthy && hub.port) {
      logger.log(`WATCHDOG hub port ${hub.port} probe unhealthy (code=${hub.statusCode})`);
    }
    await ensureWorkstationBridge();
    await checkPhoneMcpHealth();
    persistSessionState();
  }

  async function healthCheck() {
    return serialize('healthCheck', async () => {
      const healed = autoHealAntigravityContainer(paths.extDir, logger.log);
      const silenced = silenceVscodroidPhantomToasts(paths.extDir, logger.log);
      const hub = await checkHubHealth();
      const ext = api.extensions.getExtension('google.google-antigravity');
      const status = [
        `Antigravity Standalone v${VERSION}`,
        `mode=${workspaceMode ? 'workspace' : 'fullscreen'}`,
        `ext=${ext ? (ext.isActive ? 'active' : 'inactive') : 'missing'}`,
        `hub=${hub.healthy ? `ok:${hub.port}` : 'offline'}`,
        `wakes=${wakeCount}`,
        `healed=${healed}`,
        `phantomSilenced=${silenced}`,
      ].join(' | ');
      logger.log(`HEALTH: ${status}`);
      persistSessionState({ lastHealthCheck: status });
      if (api.window && typeof api.window.showInformationMessage === 'function') {
        api.window.showInformationMessage(status);
      }
      return {
        version: VERSION,
        workspaceMode,
        antigravityActive: Boolean(ext && ext.isActive),
        hubHealthy: hub.healthy,
        wakeCount,
        healed,
        silenced,
      };
    });
  }

  let focusDebounceTimer = null;
  function handleWindowFocus(focused) {
    if (disposed) {
      return;
    }
    const now = nowFn();
    if (!focused) {
      lastBlurAt = now;
      return;
    }
    if (workspaceMode) {
      return;
    }
    const cfg = api.workspace.getConfiguration('antigravityFullscreen');
    if (!cfg.get('enabled', true) || !cfg.get('keepFullScreen', true)) {
      return;
    }

    // Ignore transient focus blips (keyboard popup, touch menus, dialogs, dropdowns)
    // to eliminate click glitches and cursor/scroll jumps.
    const resumeThresholdMs = Math.max(500, Number(cfg.get('resumeThresholdMs', 3000)) || 3000);
    const awayMs = lastBlurAt > 0 ? now - lastBlurAt : 0;
    lastBlurAt = 0;
    if (awayMs < resumeThresholdMs) {
      return;
    }
    if (now - lastResumeActionAt < RESUME_COOLDOWN_MS) {
      return;
    }
    lastResumeActionAt = now;

    if (focusDebounceTimer) {
      clearTimeout(focusDebounceTimer);
      timers.delete(focusDebounceTimer);
      focusDebounceTimer = null;
    }

    focusDebounceTimer = schedule(async () => {
      focusDebounceTimer = null;
      if (disposed || workspaceMode) {
        return;
      }
      // Never yank the user away from an open artifact, diff, settings, or code tab they are viewing.
      if (!panelMaximized && hasActiveEditorOrArtifactTab(api)) {
        logger.log(`RESUME (${awayMs}ms away): active tab present, skipping panel hijack`);
        await checkHubHealth();
        persistSessionState();
        return;
      }
      // Gentle layout guard only; only re-focus panel after a long sleep/backgrounding.
      const shouldRefocusPanel = awayMs >= LONG_AWAY_REFOCUS_MS;
      logger.log(`RESUME (${awayMs}ms away): gentle restore (refocusPanel=${shouldRefocusPanel})`);
      await focusFullScreen({
        forceCyclePanel: !panelMaximized,
        closeEditors: false,
        applySettings: false,
        focusPanel: shouldRefocusPanel,
      });
      await checkHubHealth();
      persistSessionState();
    }, 350);
  }

  function startWatchdog() {
    const cfg = api.workspace.getConfiguration('antigravityFullscreen');
    if (!cfg.get('persistenceWatchdog', true)) {
      return;
    }
    const intervalMs = Math.max(10000, Number(cfg.get('keepaliveIntervalMs', 45000)) || 45000);
    lastTickWallMs = nowFn();
    const handle = setInterval(() => {
      runWatchdogTick().catch((err) => {
        logger.log(`watchdog error: ${err && err.message ? err.message : String(err)}`);
      });
    }, intervalMs);
    intervals.add(handle);
    // Initial lightweight health snapshot after startup settles
    schedule(() => runWatchdogTick(), 2500);
  }

  function startup() {
    const cfg = api.workspace.getConfiguration('antigravityFullscreen');
    if (!cfg.get('enabled', true)) {
      logger.log('disabled by setting');
      return;
    }
    const delayMs = Math.max(0, Math.min(10000, Number(cfg.get('startupDelayMs', 350)) || 0));
    schedule(async () => {
      const liveCfg = api.workspace.getConfiguration('antigravityFullscreen');
      let needsReload = false;

      if (liveCfg.get('autoHealOnUpgrade', true)) {
        const healed = autoHealAntigravityContainer(paths.extDir, logger.log);
        if (healed) {
          needsReload = true;
        }
      }

      if (liveCfg.get('silencePhantomNotifications', true)) {
        silenceVscodroidPhantomToasts(paths.extDir, logger.log);
      }

      if (needsReload) {
        if (canTriggerHealReload(paths.healStampPath, nowFn())) {
          logger.log('Manifest healed after extension upgrade; reloading window once.');
          await safeExecute('workbench.action.reloadWindow');
          return;
        }
        logger.log('Manifest healed, reload suppressed by cooldown guard.');
      }

      await focusFullScreen({
        forceCyclePanel: true,
        closeEditors: true,
        applySettings: true,
        focusPanel: true,
      });

      startWatchdog();
      if (liveCfg.get('autoWakePhoneMcp', true) && !autoWakeAttempted) {
        autoWakeAttempted = true;
        schedule(() => {
          wakePhoneMcp({ silent: true, allowUriWake: true }).catch(() => {});
        }, 1200);
      }
    }, delayMs);
  }

  function dispose() {
    disposed = true;
    for (const handle of timers) {
      clearTimeout(handle);
    }
    timers.clear();
    for (const handle of intervals) {
      clearInterval(handle);
    }
    intervals.clear();
  }

  let autoReturnTimer = null;
  function handleNavigationChange({ source = 'change', revealed = false } = {}) {
    if (disposed) {
      return;
    }
    const hasTabs = hasActiveEditorOrArtifactTab(api);
    const currentTabKey = getActiveTabKey(api);
    const activeTabChanged = Boolean(currentTabKey && currentTabKey !== lastActiveTabKey);
    if (currentTabKey) {
      lastActiveTabKey = currentTabKey;
    } else if (!hasTabs) {
      lastActiveTabKey = null;
    }

    const suppressed = nowFn() < navSuppressUntil;
    if (hasTabs) {
      hadEditorTabs = true;
      if (autoReturnTimer) {
        clearTimeout(autoReturnTimer);
        timers.delete(autoReturnTimer);
        autoReturnTimer = null;
      }
      if (!suppressed && !workspaceMode && panelMaximized && (revealed || activeTabChanged || source === 'activeEditor')) {
        revealEditorArea(source);
      } else if (!suppressed && !panelMaximized) {
        panelMaximized = false;
      }
      return;
    }

    if (hadEditorTabs && !hasTabs && !workspaceMode && !panelMaximized) {
      hadEditorTabs = false;
      if (autoReturnTimer) {
        clearTimeout(autoReturnTimer);
        timers.delete(autoReturnTimer);
      }
      autoReturnTimer = schedule(async () => {
        autoReturnTimer = null;
        if (disposed || workspaceMode || panelMaximized || hasActiveEditorOrArtifactTab(api)) {
          return;
        }
        logger.log('Last editor tab closed; returning to Antigravity fullscreen');
        await focusFullScreen({
          forceCyclePanel: true,
          closeEditors: false,
          applySettings: false,
          focusPanel: true,
        });
      }, 150);
    } else if (!hasTabs) {
      hadEditorTabs = false;
    }
  }

  return {
    focusFullScreen,
    restoreFullUI,
    toggleFullScreen,
    openExplorer,
    openTerminal,
    quickNav,
    revealEditorArea,
    healthCheck,
    handleWindowFocus,
    handleNavigationChange,
    runWatchdogTick,
    checkHubHealth,
    checkPhoneMcpHealth,
    ensureWorkstationBridge,
    ensureGeminiBridge,
    wakePhoneMcp,
    setPhoneStatusListener: (fn) => {
      phoneStatusListener = fn;
    },
    startup,
    dispose,
    getState: () => ({
      disposed,
      workspaceMode,
      panelMaximized,
      wakeCount,
      lastHubStatus,
      lastPhoneMcpStatus,
    }),
  };
}

let activeController = null;

function activate(context) {
  const paths = getPaths();
  const logger = createLogger(paths.logPath);
  logger.reset();
  logger.log(`activate v${VERSION}`);

  const controller = createController(vscode, paths, logger);
  activeController = controller;

  const fullscreenBtn = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  fullscreenBtn.text = '$(screen-full) Antigravity';
  fullscreenBtn.tooltip = 'Return to Antigravity Fullscreen (Ctrl+Alt+A)';
  fullscreenBtn.command = 'antigravityFullscreen.focusFullScreen';
  fullscreenBtn.show();

  const navBtn = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 99);
  navBtn.text = '$(compass) Nav';
  navBtn.tooltip = 'Mobile Navigation Menu (Ctrl+Alt+N)';
  navBtn.command = 'antigravityFullscreen.quickNav';
  navBtn.show();

  const phoneBtn = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 98);
  phoneBtn.text = '$(device-mobile) Phone';
  phoneBtn.tooltip = 'Android Antigravity Omni Phone-MCP (:8788) — Click to check/wake';
  phoneBtn.command = 'antigravityFullscreen.wakePhoneMcp';
  phoneBtn.show();
  controller.setPhoneStatusListener((st) => {
    if (st && st.online && st.accessibilityConnected) {
      phoneBtn.text = '$(device-mobile) Phone ON';
      phoneBtn.tooltip = `Phone-MCP Connected (:8788 • ${st.backend})`;
    } else if (st && st.online) {
      phoneBtn.text = '$(device-mobile) Phone A11y';
      phoneBtn.tooltip = 'Phone-MCP (:8788) online — Enable Accessibility in Omni';
    } else {
      phoneBtn.text = '$(device-mobile) Phone Wake';
      phoneBtn.tooltip = 'Tap to wake Android Antigravity Omni Phone-MCP (:8788)';
    }
  });

  const disposables = [
    fullscreenBtn,
    navBtn,
    phoneBtn,
    { dispose: () => controller.dispose() },
    vscode.commands.registerCommand('antigravityFullscreen.focusFullScreen', () =>
      controller.focusFullScreen({
        forceCyclePanel: !controller.getState().panelMaximized || hasActiveEditorOrArtifactTab(vscode),
        closeEditors: false,
        applySettings: true,
        focusPanel: true,
      })
    ),
    vscode.commands.registerCommand('antigravityFullscreen.toggleFullScreen', () =>
      controller.toggleFullScreen()
    ),
    vscode.commands.registerCommand('antigravityFullscreen.restoreFullUI', () =>
      controller.restoreFullUI({ silent: false })
    ),
    vscode.commands.registerCommand('antigravityFullscreen.healthCheck', () =>
      controller.healthCheck()
    ),
    vscode.commands.registerCommand('antigravityFullscreen.quickOpen', () =>
      vscode.commands.executeCommand('workbench.action.quickOpen')
    ),
    vscode.commands.registerCommand('antigravityFullscreen.quickNav', () =>
      controller.quickNav()
    ),
    vscode.commands.registerCommand('antigravityFullscreen.openExplorer', () =>
      controller.openExplorer()
    ),
    vscode.commands.registerCommand('antigravityFullscreen.wakePhoneMcp', () =>
      controller.wakePhoneMcp({ silent: false, allowUriWake: true })
    ),
    vscode.window.onDidChangeWindowState((state) => {
      controller.handleWindowFocus(Boolean(state && state.focused));
    }),
    vscode.window.onDidChangeActiveTextEditor((ed) => {
      controller.handleNavigationChange({ source: 'activeEditor', revealed: Boolean(ed) });
    }),
  ];

  if (typeof vscode.window.onDidChangeVisibleTextEditors === 'function') {
    disposables.push(
      vscode.window.onDidChangeVisibleTextEditors(() => {
        if (hasVisibleRealEditor(vscode)) {
          controller.handleNavigationChange({ source: 'visibleEditors', revealed: true });
        }
      })
    );
  }

  if (vscode.window.tabGroups && typeof vscode.window.tabGroups.onDidChangeTabs === 'function') {
    disposables.push(
      vscode.window.tabGroups.onDidChangeTabs((ev) => {
        const opened = Boolean(ev && Array.isArray(ev.opened) && ev.opened.length > 0);
        controller.handleNavigationChange({ source: 'tabs', revealed: opened });
      })
    );
  }

  if (vscode.window.tabGroups && typeof vscode.window.tabGroups.onDidChangeTabGroups === 'function') {
    disposables.push(
      vscode.window.tabGroups.onDidChangeTabGroups((ev) => {
        const activated = Boolean(
          ev &&
            Array.isArray(ev.changed) &&
            ev.changed.some((g) => g && g.isActive && g.activeTab)
        );
        if (activated) {
          controller.handleNavigationChange({ source: 'tabGroups', revealed: true });
        }
      })
    );
  }

  context.subscriptions.push(...disposables);

  controller.startup();
}

function deactivate() {
  if (activeController) {
    activeController.dispose();
    activeController = null;
  }
}

module.exports = {
  activate,
  deactivate,
  _internal: {
    VERSION,
    TAKEOVER_SETTINGS,
    RESTORE_SETTINGS,
    PHANTOM_SILENCE_MARKER,
    getPaths,
    createLogger,
    autoHealAntigravityContainer,
    silenceVscodroidPhantomToasts,
    canTriggerHealReload,
    readLatestHubDescriptor,
    probeLocalHttp,
    hasVisibleRealEditor,
    hasActiveEditorOrArtifactTab,
    createController,
  },
};
