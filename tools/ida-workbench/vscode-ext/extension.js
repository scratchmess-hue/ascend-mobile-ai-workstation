'use strict';

const vscode = require('vscode');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const SERVER_SCRIPT = '/data/user/0/com.vscodroid/files/projects/tools/ida-workbench/workbench_server.mjs';
const SETUP_WRAPPERS_SCRIPT = '/data/user/0/com.vscodroid/files/projects/tools/ida-workbench/setup_wrappers.py';
const VENV_PYTHON = '/data/user/0/com.vscodroid/files/projects/.venv/bin/python';
const TCBIN_SENTINEL = '/data/user/0/com.vscodroid/files/usr/libexec/tcbin/pc-run';
const PCBIN_SENTINEL = '/data/user/0/com.vscodroid/files/usr/libexec/pcbin/pc-run';
const TMP_DIR = process.env.TMPDIR || '/data/user/0/com.vscodroid/cache/tmp';
const HOME_DIR = process.env.HOME || '/data/user/0/com.vscodroid/files/home';
const LOG_PATH = path.join(TMP_DIR, 'ida-workbench-server.log');
const SESSION_STATE_PATH = path.join(HOME_DIR, '.vscodroid', 'antigravity-session.json');

function getPort() {
  const cfg = vscode.workspace.getConfiguration('idaWorkbench');
  return Number(cfg.get('port', 8794)) || 8794;
}

function httpJson(port, urlPath, method = 'GET', timeoutMs = 2000) {
  return new Promise((resolve) => {
    const req = http.request({ hostname: '127.0.0.1', port, path: urlPath, method, timeout: timeoutMs }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        try {
          resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, json: JSON.parse(Buffer.concat(chunks).toString('utf8')) });
        } catch {
          resolve({ ok: false });
        }
      });
    });
    req.on('timeout', () => { req.destroy(); resolve({ ok: false }); });
    req.on('error', () => resolve({ ok: false }));
    req.end();
  });
}

async function ensureServerRunning() {
  const port = getPort();
  const h = await httpJson(port, '/api/health', 'GET', 1200);
  if (!h.ok) {
    if (!fs.existsSync(SERVER_SCRIPT)) {
      throw new Error(`IDA Workbench server not found: ${SERVER_SCRIPT}`);
    }
    fs.mkdirSync(TMP_DIR, { recursive: true });
    const outFd = fs.openSync(LOG_PATH, 'a');
    const child = spawn(process.execPath, [SERVER_SCRIPT], {
      detached: true,
      stdio: ['ignore', outFd, outFd],
      env: { ...process.env, HOME: HOME_DIR, TMPDIR: TMP_DIR, IDA_WORKBENCH_PORT: String(port) },
    });
    child.unref();
    fs.closeSync(outFd);
    const deadline = Date.now() + 6000;
    while (Date.now() < deadline) {
      const check = await httpJson(port, '/api/health', 'GET', 800);
      if (check.ok) break;
      await new Promise((r) => setTimeout(r, 150));
    }
  }
  return port;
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
    try { await vscode.commands.executeCommand('workbench.action.closePanel'); } catch {}
  }
  try { await vscode.commands.executeCommand('workbench.action.focusActiveEditorGroup'); } catch {}
}

function buildHtml(port, filePath = '') {
  const qs = filePath ? `?file=${encodeURIComponent(filePath)}` : '';
  const url = `http://127.0.0.1:${port}/${qs}`;
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; frame-src http://127.0.0.1:${port} http://localhost:${port};">
<style>html, body, iframe { margin: 0; padding: 0; width: 100%; height: 100%; border: 0; overflow: hidden; background: #0c0f16; }</style>
</head>
<body><iframe src="${url}" sandbox="allow-scripts allow-forms allow-same-origin"></iframe></body>
</html>`;
}

function ensureTrampolinesSynced() {
  try {
    if (fs.existsSync(TCBIN_SENTINEL) && fs.existsSync(PCBIN_SENTINEL)) return;
    if (!fs.existsSync(VENV_PYTHON) || !fs.existsSync(SETUP_WRAPPERS_SCRIPT)) return;
    const child = spawn(VENV_PYTHON, [SETUP_WRAPPERS_SCRIPT], {
      detached: true,
      stdio: 'ignore',
      env: { ...process.env, HOME: HOME_DIR, TMPDIR: TMP_DIR },
    });
    child.unref();
  } catch {}
}

function activate(context) {
  ensureTrampolinesSynced();
  const statusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 94);
  statusBar.text = '$(circuit-board) IDA / RE';
  statusBar.tooltip = 'Open IDA Workbench & Polyglot Studio (Ctrl+Alt+I)';
  statusBar.command = 'idaWorkbench.open';
  statusBar.show();

  async function openWorkbench(targetUri) {
    try {
      const port = await ensureServerRunning();
      const filePath = targetUri && targetUri.fsPath ? targetUri.fsPath : '';
      if (activePanel) {
        if (filePath) activePanel.webview.html = buildHtml(port, filePath);
        activePanel.reveal(vscode.ViewColumn.Active, false);
        await revealEditorArea();
        return;
      }
      const panel = vscode.window.createWebviewPanel(
        'idaWorkbench.view',
        'IDA Workbench & Polyglot Studio',
        { viewColumn: vscode.ViewColumn.Active, preserveFocus: false },
        { enableScripts: true, enableForms: true, retainContextWhenHidden: true }
      );
      panel.webview.html = buildHtml(port, filePath);
      panel.onDidDispose(() => {
        if (activePanel === panel) activePanel = null;
      });
      activePanel = panel;
      await revealEditorArea();
    } catch (err) {
      vscode.window.showErrorMessage(`IDA Workbench failed to open: ${err && err.message ? err.message : String(err)}`);
    }
  }

  context.subscriptions.push(
    statusBar,
    vscode.commands.registerCommand('idaWorkbench.open', () => openWorkbench(null)),
    vscode.commands.registerCommand('idaWorkbench.openFile', (uri) => openWorkbench(uri || vscode.window.activeTextEditor?.document?.uri)),
    vscode.commands.registerCommand('idaWorkbench.stop', async () => {
      await httpJson(getPort(), '/api/shutdown', 'POST', 1500);
      vscode.window.showInformationMessage('IDA Workbench server stopped.');
    })
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
