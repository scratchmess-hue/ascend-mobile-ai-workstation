'use strict';

const vscode = require('vscode');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const SERVER_SCRIPT = '/data/user/0/com.vscodroid/files/projects/tools/pc-browser/browser_server.mjs';
const TMP_DIR = process.env.TMPDIR || '/data/user/0/com.vscodroid/cache/tmp';
const HOME_DIR = process.env.HOME || '/data/user/0/com.vscodroid/files/home';
const LOG_PATH = path.join(TMP_DIR, 'pc-browser-server.log');
const SESSION_STATE_PATH = path.join(HOME_DIR, '.vscodroid', 'antigravity-session.json');

function getCfg() {
  const cfg = vscode.workspace.getConfiguration('pcBrowser');
  return {
    port: Number(cfg.get('port', 8792)) || 8792,
    cdpPort: Number(cfg.get('cdpPort', 9222)) || 9222,
    geometry: String(cfg.get('geometry', '1280x800') || '1280x800'),
  };
}

function httpJson(port, urlPath, method = 'GET', body = null, timeoutMs = 15000) {
  return new Promise((resolve) => {
    const payload = body != null ? JSON.stringify(body) : null;
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port,
        path: urlPath,
        method,
        headers: payload
          ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) }
          : {},
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          try {
            resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, status: res.statusCode, json: JSON.parse(text) });
          } catch {
            resolve({ ok: false, status: res.statusCode, text });
          }
        });
      }
    );
    req.on('timeout', () => {
      req.destroy();
      resolve({ ok: false, error: 'timeout' });
    });
    req.on('error', (err) => resolve({ ok: false, error: err && err.message ? err.message : 'error' }));
    if (payload) req.write(payload);
    req.end();
  });
}

async function ensureServerRunning() {
  const { port, cdpPort, geometry } = getCfg();
  const h = await httpJson(port, '/api/health', 'GET', null, 1200);
  if (!h.ok) {
    if (!fs.existsSync(SERVER_SCRIPT)) {
      throw new Error(`PC Browser server script not found: ${SERVER_SCRIPT}`);
    }
    fs.mkdirSync(TMP_DIR, { recursive: true });
    const outFd = fs.openSync(LOG_PATH, 'a');
    const child = spawn(process.execPath, [SERVER_SCRIPT], {
      detached: true,
      stdio: ['ignore', outFd, outFd],
      env: {
        ...process.env,
        HOME: HOME_DIR,
        TMPDIR: TMP_DIR,
        PC_BROWSER_PORT: String(port),
        PC_BROWSER_CDP_PORT: String(cdpPort),
        PC_BROWSER_GEOMETRY: geometry,
      },
    });
    child.unref();
    fs.closeSync(outFd);

    const deadline = Date.now() + 6000;
    while (Date.now() < deadline) {
      const check = await httpJson(port, '/api/health', 'GET', null, 800);
      if (check.ok) break;
      await new Promise((r) => setTimeout(r, 150));
    }
  }
  return { port, cdpPort };
}

let activePanel = null;

function isAntigravityFullscreenMaximized() {
  try {
    if (!fs.existsSync(SESSION_STATE_PATH)) return false;
    const state = JSON.parse(fs.readFileSync(SESSION_STATE_PATH, 'utf8'));
    return state && state.mode === 'fullscreen' && state.panelMaximized !== false;
  } catch {
    return false;
  }
}

async function revealEditorArea() {
  if (isAntigravityFullscreenMaximized()) {
    try {
      await vscode.commands.executeCommand('workbench.action.closePanel');
    } catch {}
  }
  try {
    await vscode.commands.executeCommand('workbench.action.focusActiveEditorGroup');
  } catch {}
}

function buildPanelHtml(port) {
  const url = `http://127.0.0.1:${port}/`;
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; frame-src http://127.0.0.1:${port} http://localhost:${port} *;">
<style>
  html, body, iframe { margin: 0; padding: 0; width: 100%; height: 100%; border: 0; overflow: hidden; background: #0f1117; }
</style>
</head>
<body>
  <iframe src="${url}" sandbox="allow-scripts allow-forms allow-same-origin allow-downloads" allow="clipboard-read; clipboard-write"></iframe>
</body>
</html>`;
}

function activate(context) {
  const statusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 95);
  statusBar.text = '$(globe) PC Browser';
  statusBar.tooltip = 'Open Desktop Chromium inside VSCodroid (Ctrl+Alt+B)';
  statusBar.command = 'pcBrowser.open';
  statusBar.show();

  const openCmd = vscode.commands.registerCommand('pcBrowser.open', async () => {
    try {
      const { port } = await ensureServerRunning();
      httpJson(port, '/api/start', 'POST', { mode: 'gui' }, 25000).catch(() => {});

      if (activePanel) {
        activePanel.reveal(vscode.ViewColumn.Active, false);
        await revealEditorArea();
        return;
      }

      const panel = vscode.window.createWebviewPanel(
        'pcBrowser.view',
        'PC Browser (Chromium)',
        { viewColumn: vscode.ViewColumn.Active, preserveFocus: false },
        { enableScripts: true, enableForms: true, retainContextWhenHidden: true }
      );
      panel.webview.html = buildPanelHtml(port);
      panel.onDidDispose(() => {
        if (activePanel === panel) activePanel = null;
      });
      activePanel = panel;
      await revealEditorArea();
    } catch (err) {
      vscode.window.showErrorMessage(`PC Browser failed to open: ${err && err.message ? err.message : String(err)}`);
    }
  });

  const startCmd = vscode.commands.registerCommand('pcBrowser.start', async () => {
    try {
      const { port } = await ensureServerRunning();
      const res = await httpJson(port, '/api/restart', 'POST', { mode: 'gui' }, 25000);
      if (res.ok && res.json && res.json.cdpUp) {
        vscode.window.showInformationMessage(`PC Browser ready (${res.json.browserVersion || 'Chromium'}) on CDP :${getCfg().cdpPort}`);
      } else {
        vscode.window.showWarningMessage(`PC Browser started with status: ${JSON.stringify(res.json || res)}`);
      }
    } catch (err) {
      vscode.window.showErrorMessage(`PC Browser start error: ${err && err.message ? err.message : String(err)}`);
    }
  });

  const stopCmd = vscode.commands.registerCommand('pcBrowser.stop', async () => {
    const { port } = getCfg();
    const res = await httpJson(port, '/api/stop', 'POST', {}, 5000);
    if (res.ok) {
      vscode.window.showInformationMessage('PC Browser stopped.');
    } else {
      vscode.window.showInformationMessage('PC Browser is not running.');
    }
  });

  const simpleCmd = vscode.commands.registerCommand('pcBrowser.openSimpleBrowser', async () => {
    const { port } = await ensureServerRunning();
    await httpJson(port, '/api/start', 'POST', { mode: 'gui' }, 25000);
    await vscode.commands.executeCommand('simpleBrowser.show', `http://127.0.0.1:${port}/`);
  });

  context.subscriptions.push(statusBar, openCmd, startCmd, stopCmd, simpleCmd);
}

function deactivate() {}

module.exports = { activate, deactivate };
