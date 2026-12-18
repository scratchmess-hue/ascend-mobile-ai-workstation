'use strict';

const vscode = require('vscode');
const { execFile } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const WORKSPACE = '/data/user/0/com.vscodroid/files/projects';
const VENV_PY = path.join(WORKSPACE, '.venv', 'bin', 'python');
const ENGINE_SCRIPT = path.join(WORKSPACE, 'tools', 'offline_ai_engine.py');
const HOME_DIR = process.env.HOME || '/data/user/0/com.vscodroid/files/home';
const SESSION_STATE_PATH = path.join(HOME_DIR, '.vscodroid', 'antigravity-session.json');

let activePanel = null;
let statusBarItem = null;

function getCfg() {
  const cfg = vscode.workspace.getConfiguration('ascendOfflineAi');
  return {
    port: Number(cfg.get('port', 11435)) || 11435,
    defaultModel: String(cfg.get('defaultModel', 'ascend-qwen2.5-7b') || 'ascend-qwen2.5-7b'),
    maxTokens: Number(cfg.get('maxTokens', 512)) || 512,
  };
}

function runEngineCli(args, timeoutMs = 120000) {
  return new Promise((resolve) => {
    execFile(VENV_PY, [ENGINE_SCRIPT, ...args], { cwd: WORKSPACE, timeout: timeoutMs }, (err, stdout, stderr) => {
      let json = null;
      try {
        json = JSON.parse(String(stdout || '').trim());
      } catch (_) {}
      resolve({
        ok: !err,
        stdout: String(stdout || ''),
        stderr: String(stderr || ''),
        json,
        error: err ? err.message : null,
      });
    });
  });
}

function httpGetJson(port, urlPath, timeoutMs = 1800) {
  return new Promise((resolve) => {
    const req = http.request({ hostname: '127.0.0.1', port, path: urlPath, method: 'GET', timeout: timeoutMs }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        try {
          resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, status: res.statusCode, json: JSON.parse(Buffer.concat(chunks).toString('utf8')) });
        } catch (_) {
          resolve({ ok: false, status: res.statusCode });
        }
      });
    });
    req.on('timeout', () => { req.destroy(); resolve({ ok: false, error: 'timeout' }); });
    req.on('error', (err) => resolve({ ok: false, error: err && err.message ? err.message : 'error' }));
    req.end();
  });
}

function streamChatCompletion({ port, model, messages, maxTokens, onDelta, onDone, onError }) {
  const payload = JSON.stringify({
    model: model || 'ascend-qwen2.5-7b',
    messages,
    max_tokens: maxTokens || 512,
    temperature: 0.35,
    stream: true,
    stream_options: { include_usage: true },
  });

  const req = http.request(
    {
      hostname: '127.0.0.1',
      port,
      path: '/v1/chat/completions',
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(payload),
      },
      timeout: 300000,
    },
    (res) => {
      if (res.statusCode < 200 || res.statusCode >= 300) {
        const errChunks = [];
        res.on('data', (c) => errChunks.push(c));
        res.on('end', () => onError(`HTTP ${res.statusCode}: ${Buffer.concat(errChunks).toString('utf8').slice(0, 300)}`));
        return;
      }
      let buf = '';
      let timings = null;
      let usage = null;
      res.on('data', (chunk) => {
        buf += chunk.toString('utf8');
        const lines = buf.split('\n');
        buf = lines.pop() || '';
        for (const raw of lines) {
          const line = raw.trim();
          if (!line.startsWith('data:')) continue;
          const dataStr = line.slice(5).trim();
          if (dataStr === '[DONE]') {
            onDone({ timings, usage });
            return;
          }
          try {
            const parsed = JSON.parse(dataStr);
            if (parsed.timings) timings = parsed.timings;
            if (parsed.usage) usage = parsed.usage;
            const delta = parsed?.choices?.[0]?.delta?.content;
            if (delta) onDelta(delta);
          } catch (_) {}
        }
      });
      res.on('end', () => onDone({ timings, usage }));
    }
  );
  req.on('timeout', () => { req.destroy(); onError('Inference request timed out'); });
  req.on('error', (err) => onError(err && err.message ? err.message : 'Connection failed'));
  req.write(payload);
  req.end();
  return req;
}

function isAntigravityFullscreenMaximized() {
  try {
    if (!fs.existsSync(SESSION_STATE_PATH)) return false;
    const state = JSON.parse(fs.readFileSync(SESSION_STATE_PATH, 'utf8'));
    return state && state.mode === 'fullscreen' && state.panelMaximized !== false;
  } catch (_) {
    return false;
  }
}

async function revealEditorArea() {
  if (isAntigravityFullscreenMaximized()) {
    try { await vscode.commands.executeCommand('workbench.action.closePanel'); } catch (_) {}
  }
  try { await vscode.commands.executeCommand('workbench.action.focusActiveEditorGroup'); } catch (_) {}
}

async function refreshStatusBar() {
  if (!statusBarItem) return;
  const { port } = getCfg();
  const h = await httpGetJson(port, '/health', 900);
  if (h.ok && h.json && h.json.status === 'ok') {
    statusBarItem.text = '$(sparkle) Ascend AI ON';
    statusBarItem.tooltip = `Ascend Offline AI active on 127.0.0.1:${port} (100% Offline • Ctrl+Alt+O)`;
  } else {
    statusBarItem.text = '$(sparkle) Ascend AI';
    statusBarItem.tooltip = 'Open Ascend Offline AI Studio (100% Offline • Ctrl+Alt+O)';
  }
}

function getActiveEditorContext() {
  const ed = vscode.window.activeTextEditor;
  if (!ed || !ed.document) return null;
  const sel = ed.selection;
  const selectedText = sel && !sel.isEmpty ? ed.document.getText(sel) : '';
  return {
    fileName: ed.document.fileName,
    languageId: ed.document.languageId,
    selectedText: selectedText.slice(0, 6000),
    fileText: ed.document.getText().slice(0, 8000),
  };
}

function buildWebviewHtml(nonce) {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${nonce}';">
<title>Ascend Offline AI Studio</title>
<style>
  :root {
    --bg: #0b1017; --card: #121a24; --line: #233042; --fg: #e7eef7;
    --muted: #8fa3bc; --accent: #38bdf8; --ok: #22c55e; --warn: #f59e0b; --err: #ef4444;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--fg); display: flex; flex-direction: column; height: 100vh; }
  header { padding: 10px 12px; border-bottom: 1px solid var(--line); background: var(--card); display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; }
  .title { font-weight: 700; font-size: 14px; display: flex; align-items: center; gap: 8px; }
  .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--line); color: var(--muted); }
  .pill.ok { border-color: rgba(34,197,94,.45); color: #86efac; background: rgba(34,197,94,.12); }
  .pill.offline { border-color: rgba(56,189,248,.45); color: #7dd3fc; background: rgba(56,189,248,.1); }
  .actions { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  button { background: #192434; color: var(--fg); border: 1px solid var(--line); border-radius: 7px; padding: 5px 10px; font-size: 12px; cursor: pointer; }
  button:hover { border-color: var(--accent); }
  button.primary { background: #0284c7; border-color: #38bdf8; color: #fff; font-weight: 600; }
  button:disabled { opacity: .45; cursor: not-allowed; }
  .hwbar { padding: 6px 12px; font-size: 11px; color: var(--muted); border-bottom: 1px solid var(--line); display: flex; flex-wrap: wrap; gap: 10px; justify-content: space-between; background: #0d141d; }
  #chat { flex: 1; overflow-y: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
  .msg { max-width: 96%; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--line); line-height: 1.48; font-size: 13px; white-space: pre-wrap; word-break: break-word; }
  .msg.user { align-self: flex-end; background: #142538; border-color: #1f3c5c; }
  .msg.assistant { align-self: flex-start; background: var(--card); }
  .msg.meta { font-size: 11px; color: var(--muted); border: none; padding: 2px 4px; background: transparent; }
  .codewrap { margin: 8px 0; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; background: #090d13; }
  .codehead { display: flex; justify-content: space-between; align-items: center; padding: 4px 8px; background: #151e2b; font-size: 11px; color: var(--muted); }
  .codehead button { padding: 2px 7px; font-size: 11px; }
  pre { margin: 0; padding: 10px; overflow-x: auto; font-family: ui-monospace, monospace; font-size: 12px; }
  footer { padding: 10px 12px; border-top: 1px solid var(--line); background: var(--card); display: flex; flex-direction: column; gap: 8px; }
  .ctx-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; font-size: 11px; color: var(--muted); }
  .input-row { display: flex; gap: 8px; }
  textarea { flex: 1; min-height: 54px; max-height: 160px; resize: vertical; background: #090e15; color: var(--fg); border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; font: inherit; font-size: 13px; }
  textarea:focus { outline: none; border-color: var(--accent); }
</style>
</head>
<body>
<header>
  <div class="title">
    <span>Ascend Offline AI</span>
    <span class="pill offline">100% OFFLINE</span>
    <span id="enginePill" class="pill">Checking...</span>
  </div>
  <div class="actions">
    <button id="btnStart">Warm Engine</button>
    <button id="btnStop">Stop</button>
    <button id="btnClear">Clear</button>
  </div>
</header>
<div class="hwbar">
  <span id="hwSummary">CPU: 4x Cortex-A78 (0xf0) | GPU: Adreno 710 Vulkan | Model: ascend-qwen2.5-7b</span>
  <span id="perfStats">Ready</span>
</div>
<div id="chat">
  <div class="msg meta">Local Ascend-distilled Qwen2.5-7B running completely offline inside VSCodroid (:11435 & Ollama :11434). Ask coding, Android, DFIR, 5G RF, or Linux questions anytime—even in airplane mode.</div>
</div>
<footer>
  <div class="ctx-row">
    <label><input type="checkbox" id="chkWorkspace" checked /> Workspace Capabilities</label>
    <button id="btnAttachFile">+ Active File</button>
    <button id="btnAttachSel">+ Selection</button>
    <span id="ctxBadge"></span>
  </div>
  <div class="input-row">
    <textarea id="promptInput" placeholder="Ask Ascend-Qwen2.5-7B offline... (Ctrl+Enter to send)"></textarea>
    <button id="btnSend" class="primary">Send</button>
  </div>
</footer>
<script nonce="${nonce}">
  const vscode = acquireVsCodeApi();
  const chatEl = document.getElementById('chat');
  const promptEl = document.getElementById('promptInput');
  const enginePill = document.getElementById('enginePill');
  const hwSummary = document.getElementById('hwSummary');
  const perfStats = document.getElementById('perfStats');
  const ctxBadge = document.getElementById('ctxBadge');
  const btnSend = document.getElementById('btnSend');
  let attachedContext = '';
  let history = [];
  let activeAssistantEl = null;
  let activeRawText = '';

  function escapeHtml(s) {
    return s.replace(/[&<>"]/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  }

  function renderMarkdownLite(el, raw) {
    const parts = raw.split(/(\`\`\`[a-zA-Z0-9_-]*\\n[\\s\\S]*?\`\`\`)/g);
    el.innerHTML = '';
    for (const part of parts) {
      if (part.startsWith('\`\`\`') && part.endsWith('\`\`\`')) {
        const inner = part.slice(3, -3);
        const nl = inner.indexOf('\\n');
        const lang = nl >= 0 ? inner.slice(0, nl).trim() : 'code';
        const code = nl >= 0 ? inner.slice(nl + 1) : inner;
        const wrap = document.createElement('div');
        wrap.className = 'codewrap';
        const head = document.createElement('div');
        head.className = 'codehead';
        const span = document.createElement('span');
        span.textContent = lang || 'code';
        const btns = document.createElement('span');
        const copyBtn = document.createElement('button');
        copyBtn.textContent = 'Copy';
        copyBtn.onclick = () => navigator.clipboard && navigator.clipboard.writeText(code);
        const insBtn = document.createElement('button');
        insBtn.textContent = 'Insert';
        insBtn.style.marginLeft = '4px';
        insBtn.onclick = () => vscode.postMessage({ type: 'insertCode', code });
        btns.appendChild(copyBtn);
        btns.appendChild(insBtn);
        head.appendChild(span);
        head.appendChild(btns);
        const pre = document.createElement('pre');
        pre.textContent = code;
        wrap.appendChild(head);
        wrap.appendChild(pre);
        el.appendChild(wrap);
      } else if (part) {
        const span = document.createElement('span');
        span.innerHTML = escapeHtml(part);
        el.appendChild(span);
      }
    }
    chatEl.scrollTop = chatEl.scrollHeight;
  }

  function appendMsg(role, text) {
    const div = document.createElement('div');
    div.className = 'msg ' + role;
    if (role === 'assistant') renderMarkdownLite(div, text);
    else div.textContent = text;
    chatEl.appendChild(div);
    chatEl.scrollTop = chatEl.scrollHeight;
    return div;
  }

  function sendPrompt(overrideText) {
    const text = (overrideText || promptEl.value).trim();
    if (!text) return;
    if (!overrideText) promptEl.value = '';
    const fullPrompt = attachedContext ? attachedContext + '\\n\\n' + text : text;
    attachedContext = '';
    ctxBadge.textContent = '';
    appendMsg('user', text);
    history.push({ role: 'user', content: fullPrompt });
    activeRawText = '';
    activeAssistantEl = appendMsg('assistant', 'Thinking offline...');
    btnSend.disabled = true;
    vscode.postMessage({
      type: 'chat',
      messages: history.slice(-10),
      useWorkspacePrompt: document.getElementById('chkWorkspace').checked,
    });
  }

  document.getElementById('btnSend').onclick = () => sendPrompt();
  document.getElementById('btnStart').onclick = () => {
    perfStats.textContent = 'Starting engine...';
    vscode.postMessage({ type: 'startEngine' });
  };
  document.getElementById('btnStop').onclick = () => vscode.postMessage({ type: 'stopEngine' });
  document.getElementById('btnClear').onclick = () => {
    history = [];
    chatEl.innerHTML = '';
    appendMsg('meta', 'Conversation cleared (model stays loaded locally).');
  };
  document.getElementById('btnAttachFile').onclick = () => vscode.postMessage({ type: 'getEditorContext', kind: 'file' });
  document.getElementById('btnAttachSel').onclick = () => vscode.postMessage({ type: 'getEditorContext', kind: 'selection' });
  promptEl.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      sendPrompt();
    }
  });

  window.addEventListener('message', (ev) => {
    const msg = ev.data || {};
    if (msg.type === 'status') {
      const online = Boolean(msg.status?.llamaServer?.online);
      enginePill.textContent = online ? 'Engine ONLINE (:11435)' : 'Engine Standby';
      enginePill.className = 'pill' + (online ? ' ok' : '');
      const cores = msg.status?.cpu?.perfCores?.length || 4;
      const mask = msg.status?.cpu?.perfMaskHex || '0xf0';
      const vk = msg.status?.vulkan?.available ? 'Adreno 710 Vulkan' : 'CPU';
      const modelName = msg.status?.models?.[0]?.filename || 'ascend-qwen2.5-7b-Q4_K_M.gguf';
      hwSummary.textContent = cores + 'x Cortex-A78 (' + mask + ') • ' + vk + ' • ' + modelName;
      if (msg.note) perfStats.textContent = msg.note;
    } else if (msg.type === 'editorContext') {
      if (msg.context) {
        attachedContext = msg.context;
        ctxBadge.textContent = 'Attached: ' + msg.label;
      } else {
        ctxBadge.textContent = 'No active file/selection';
      }
    } else if (msg.type === 'delta') {
      activeRawText += msg.text || '';
      if (activeAssistantEl) renderMarkdownLite(activeAssistantEl, activeRawText);
    } else if (msg.type === 'done') {
      btnSend.disabled = false;
      if (activeRawText) history.push({ role: 'assistant', content: activeRawText });
      activeAssistantEl = null;
      const pp = msg.timings?.prompt_per_second ? msg.timings.prompt_per_second.toFixed(2) : '?';
      const tg = msg.timings?.predicted_per_second ? msg.timings.predicted_per_second.toFixed(2) : '?';
      perfStats.textContent = 'Last turn: pp=' + pp + ' t/s • gen=' + tg + ' t/s';
      vscode.postMessage({ type: 'refreshStatus' });
    } else if (msg.type === 'error') {
      btnSend.disabled = false;
      if (activeAssistantEl) activeAssistantEl.textContent = 'Error: ' + msg.error;
      activeAssistantEl = null;
      perfStats.textContent = 'Error';
    } else if (msg.type === 'prefillAsk') {
      attachedContext = msg.context || '';
      ctxBadge.textContent = msg.label ? ('Attached: ' + msg.label) : '';
      sendPrompt(msg.prompt);
    }
  });

  vscode.postMessage({ type: 'refreshStatus' });
</script>
</body>
</html>`;
}

async function openPanel({ prefillPrompt = null, prefillContext = null, prefillLabel = '' } = {}) {
  await revealEditorArea();
  if (activePanel) {
    activePanel.reveal(vscode.ViewColumn.One);
  } else {
    activePanel = vscode.window.createWebviewPanel(
      'ascendOfflineAi',
      'Ascend Offline AI',
      vscode.ViewColumn.One,
      { enableScripts: true, retainContextWhenHidden: true }
    );
    const nonce = String(Date.now()) + Math.random().toString(36).slice(2);
    activePanel.webview.html = buildWebviewHtml(nonce);
    activePanel.onDidDispose(() => { activePanel = null; });

    activePanel.webview.onDidReceiveMessage(async (msg) => {
      const cfg = getCfg();
      if (msg.type === 'refreshStatus') {
        const res = await runEngineCli(['status'], 10000);
        if (activePanel && res.json) {
          activePanel.webview.postMessage({ type: 'status', status: res.json });
        }
        await refreshStatusBar();
      } else if (msg.type === 'startEngine') {
        const res = await runEngineCli(['start'], 120000);
        const st = await runEngineCli(['status'], 10000);
        if (activePanel) {
          activePanel.webview.postMessage({
            type: 'status',
            status: st.json || {},
            note: res.ok ? 'Engine ready (:11435)' : (res.error || 'Start failed'),
          });
        }
        await refreshStatusBar();
      } else if (msg.type === 'stopEngine') {
        await runEngineCli(['stop'], 10000);
        const st = await runEngineCli(['status'], 10000);
        if (activePanel) {
          activePanel.webview.postMessage({ type: 'status', status: st.json || {}, note: 'Engine stopped (RAM freed)' });
        }
        await refreshStatusBar();
      } else if (msg.type === 'getEditorContext') {
        const edCtx = getActiveEditorContext();
        if (!edCtx) {
          activePanel && activePanel.webview.postMessage({ type: 'editorContext', context: '' });
          return;
        }
        if (msg.kind === 'selection' && edCtx.selectedText) {
          activePanel && activePanel.webview.postMessage({
            type: 'editorContext',
            label: `${path.basename(edCtx.fileName)} (selection)`,
            context: `Selected ${edCtx.languageId} from ${edCtx.fileName}:\n\`\`\`${edCtx.languageId}\n${edCtx.selectedText}\n\`\`\``,
          });
        } else {
          activePanel && activePanel.webview.postMessage({
            type: 'editorContext',
            label: path.basename(edCtx.fileName),
            context: `File ${edCtx.fileName} (${edCtx.languageId}):\n\`\`\`${edCtx.languageId}\n${edCtx.fileText}\n\`\`\``,
          });
        }
      } else if (msg.type === 'insertCode') {
        const ed = vscode.window.activeTextEditor;
        if (ed && msg.code) {
          await ed.edit((editBuilder) => editBuilder.replace(ed.selection, msg.code));
        } else if (msg.code) {
          await vscode.env.clipboard.writeText(msg.code);
          vscode.window.showInformationMessage('Copied code snippet to clipboard (no active text editor focused).');
        }
      } else if (msg.type === 'chat') {
        const h = await httpGetJson(cfg.port, '/health', 1200);
        if (!h.ok || h.json?.status !== 'ok') {
          activePanel && activePanel.webview.postMessage({ type: 'status', note: 'Loading model onto Cortex-A78 (~16s)...' });
          const boot = await runEngineCli(['start'], 120000);
          if (!boot.ok) {
            activePanel && activePanel.webview.postMessage({ type: 'error', error: boot.error || 'Failed to start offline engine' });
            return;
          }
        }
        const sysPrompt =
          'You are Ascend-Qwen2.5-7B Offline AI running 100% locally on Android 15 VSCodroid (Qualcomm Snapdragon 7s Gen 2 Cortex-A78 + Adreno 710). ' +
          'Workspace: /data/user/0/com.vscodroid/files/projects (Python 3.14 .venv, Node 24, Java 25, Clang/Rust/Go/Zig/Wasm, radare2/QEMU, Ubuntu/Kali PRoot, DFIR Studio, RF Sentinel 5G, IDA Workbench, PC Browser). Give concise, accurate answers.';
        const fullMessages = msg.useWorkspacePrompt
          ? [{ role: 'system', content: sysPrompt }, ...(msg.messages || [])]
          : (msg.messages || []);
        streamChatCompletion({
          port: cfg.port,
          model: cfg.defaultModel,
          messages: fullMessages,
          maxTokens: cfg.maxTokens,
          onDelta: (delta) => activePanel && activePanel.webview.postMessage({ type: 'delta', text: delta }),
          onDone: (meta) => activePanel && activePanel.webview.postMessage({ type: 'done', ...meta }),
          onError: (err) => activePanel && activePanel.webview.postMessage({ type: 'error', error: err }),
        });
      }
    });
  }

  if (prefillPrompt && activePanel) {
    activePanel.webview.postMessage({
      type: 'prefillAsk',
      prompt: prefillPrompt,
      context: prefillContext || '',
      label: prefillLabel || '',
    });
  }
}

function activate(context) {
  statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 97);
  statusBarItem.text = '$(sparkle) Ascend AI';
  statusBarItem.tooltip = 'Open Ascend Offline AI Studio (100% Offline • Ctrl+Alt+O)';
  statusBarItem.command = 'ascendOfflineAi.open';
  statusBarItem.show();

  const timer = setInterval(() => { refreshStatusBar().catch(() => {}); }, 20000);
  refreshStatusBar().catch(() => {});

  context.subscriptions.push(
    statusBarItem,
    { dispose: () => clearInterval(timer) },
    vscode.commands.registerCommand('ascendOfflineAi.open', () => openPanel()),
    vscode.commands.registerCommand('ascendOfflineAi.askSelection', async () => {
      const ctx = getActiveEditorContext();
      if (!ctx) {
        return openPanel({ prefillPrompt: 'Summarize the capabilities of this workspace.' });
      }
      const code = ctx.selectedText || ctx.fileText;
      const label = `${path.basename(ctx.fileName)}${ctx.selectedText ? ' (selection)' : ''}`;
      return openPanel({
        prefillPrompt: 'Review and explain this code concisely, pointing out any bugs or improvements.',
        prefillContext: `Code (${ctx.languageId}) from ${ctx.fileName}:\n\`\`\`${ctx.languageId}\n${code}\n\`\`\``,
        prefillLabel: label,
      });
    }),
    vscode.commands.registerCommand('ascendOfflineAi.startEngine', async () => {
      vscode.window.showInformationMessage('Starting Ascend Offline AI engine (:11435)...');
      const res = await runEngineCli(['start'], 120000);
      await refreshStatusBar();
      vscode.window.showInformationMessage(res.ok ? 'Ascend Offline AI ready on 127.0.0.1:11435' : `Start failed: ${res.error}`);
    }),
    vscode.commands.registerCommand('ascendOfflineAi.stopEngine', async () => {
      await runEngineCli(['stop'], 10000);
      await refreshStatusBar();
      vscode.window.showInformationMessage('Ascend Offline AI engine stopped.');
    }),
    vscode.commands.registerCommand('ascendOfflineAi.status', async () => {
      const res = await runEngineCli(['status'], 10000);
      if (res.json) {
        const st = res.json;
        vscode.window.showInformationMessage(
          `Offline AI: ${st.llamaServer?.online ? 'ONLINE :11435' : 'Standby'} | Ollama: ${st.ollama?.online ? 'ONLINE' : 'Registered'} | GPU: ${st.vulkan?.device || 'CPU'} | Models: ${(st.models || []).length}`
        );
      }
    })
  );
}

function deactivate() {
  if (activePanel) {
    activePanel.dispose();
    activePanel = null;
  }
}

module.exports = { activate, deactivate };
