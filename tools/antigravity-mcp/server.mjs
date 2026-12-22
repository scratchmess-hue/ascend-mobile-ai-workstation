#!/usr/bin/env node
/**
 * Antigravity Mobile Hub — Unified Stdio MCP Server (JSON-RPC 2.0)
 *
 * Single lightweight Node.js v24 process exposing:
 *   - Workstation & Persistence telemetry (RAM, CPU, storage, phantom processes, hub health)
 *   - Persistent tmux background job runner (survives screen-off, minimize & WebView reload)
 *   - Permanent ACID SQLite cross-conversation memory
 *   - Two-Way Gemini Phone Bridge inbox/outbox + optional direct Gemini API turn
 *   - Phone-MCP proxy to Android Antigravity Omni (127.0.0.1:8788/mcp)
 */

import { execFileSync, spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { MobileHubStore } from './store.mjs';

const SERVER_INFO = {
  name: 'antigravity-mobile-hub',
  version: '1.0.0',
};
const PROTOCOL_VERSION = '2025-03-26';

const HOME = process.env.HOME || os.homedir() || '/tmp';
const WORKSPACE = process.env.WORKSPACE || '/data/user/0/com.vscodroid/files/projects';
const VSCODROID_DIR = path.join(HOME, '.vscodroid');
const JOBS_DIR = path.join(VSCODROID_DIR, 'jobs');
const DAEMON_DIR = path.join(HOME, '.gemini', 'antigravity', 'daemon');
const TMP_DIR = process.env.TMPDIR || '/data/user/0/com.vscodroid/cache/tmp';
const BRIDGE_PORT = Number(process.env.ANTIGRAVITY_BRIDGE_PORT || 8790);
const PC_BROWSER_PORT = Number(process.env.PC_BROWSER_PORT || 8792);
const IDA_WORKBENCH_PORT = Number(process.env.IDA_WORKBENCH_PORT || 8794);
const PYRAMIDE_BRIDGE_PORT = Number(process.env.PYRAMIDE_BRIDGE_PORT || 8795);
const WORKSTATION_BRIDGE_PORT = Number(process.env.WORKSTATION_BRIDGE_PORT || 8796);
const PHONE_MCP_URL = process.env.PHONE_MCP_URL || 'http://127.0.0.1:8788/mcp';

const store = new MobileHubStore();

function readJsonSafe(filePath) {
  try {
    return JSON.parse(fs.readFileSync(filePath, 'utf8'));
  } catch {
    return null;
  }
}

function loadWorkspaceEnv() {
  const envPath = path.join(WORKSPACE, '.env');
  const out = {};
  try {
    if (!fs.existsSync(envPath)) return out;
    for (const line of fs.readFileSync(envPath, 'utf8').split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith('#')) continue;
      const idx = trimmed.indexOf('=');
      if (idx <= 0) continue;
      const k = trimmed.slice(0, idx).trim();
      let v = trimmed.slice(idx + 1).trim();
      if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) {
        v = v.slice(1, -1);
      }
      out[k] = v;
    }
  } catch {}
  return out;
}

function httpRequestJson(urlStr, { method = 'GET', headers = {}, body = null, timeoutMs = 4000 } = {}) {
  return new Promise((resolve) => {
    let url;
    try {
      url = new URL(urlStr);
    } catch {
      resolve({ ok: false, status: 0, error: 'invalid_url' });
      return;
    }
    const payload = body != null ? (typeof body === 'string' ? body : JSON.stringify(body)) : null;
    const reqHeaders = { ...headers };
    if (payload != null) {
      if (!reqHeaders['Content-Type'] && !reqHeaders['content-type']) {
        reqHeaders['Content-Type'] = 'application/json';
      }
      if (!reqHeaders['Content-Length'] && !reqHeaders['content-length']) {
        reqHeaders['Content-Length'] = Buffer.byteLength(payload);
      }
    }
    let settled = false;
    const finish = (res) => {
      if (!settled) {
        settled = true;
        resolve(res);
      }
    };
    const req = http.request(
      {
        hostname: url.hostname,
        port: url.port || 80,
        path: url.pathname + url.search,
        method,
        headers: reqHeaders,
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
          } catch {}
          finish({
            ok: res.statusCode >= 200 && res.statusCode < 300,
            status: res.statusCode,
            text,
            json,
          });
        });
      }
    );
    req.on('timeout', () => {
      req.destroy();
      finish({ ok: false, status: 0, error: 'timeout' });
    });
    req.on('error', (err) => {
      finish({ ok: false, status: 0, error: err?.code || err?.message || 'network_error' });
    });
    if (payload != null) req.write(payload);
    req.end();
  });
}

function getLatestHub() {
  try {
    if (!fs.existsSync(DAEMON_DIR)) return null;
    const files = fs
      .readdirSync(DAEMON_DIR)
      .filter((f) => f.startsWith('hub_') && f.endsWith('.json'))
      .map((f) => {
        const full = path.join(DAEMON_DIR, f);
        return { full, mtimeMs: fs.statSync(full).mtimeMs };
      })
      .sort((a, b) => b.mtimeMs - a.mtimeMs);
    for (const f of files) {
      const d = readJsonSafe(f.full);
      if (d && d.httpPort) return d;
    }
  } catch {}
  return null;
}

function sanitizeJobName(name) {
  return String(name || '')
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 32);
}

function listTmuxJobs() {
  const res = spawnSync('tmux', ['list-sessions', '-F', '#{session_name}\t#{session_created}\t#{session_attached}'], {
    encoding: 'utf8',
    env: { ...process.env, TMUX_TMPDIR: TMP_DIR },
  });
  if (res.status !== 0) return [];
  return res.stdout
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
    .map((line) => {
      const [session, created, attached] = line.split('\t');
      return {
        session,
        name: session.startsWith('agjob_') ? session.slice(6) : session,
        createdAt: Number(created) ? new Date(Number(created) * 1000).toISOString() : null,
        attached: attached === '1',
      };
    })
    .filter((j) => j.session.startsWith('agjob_'));
}

async function getWorkstationStatus() {
  const totalMemMb = Math.round(os.totalmem() / (1024 * 1024));
  const freeMemMb = Math.round(os.freemem() / (1024 * 1024));
  let storage = null;
  try {
    const st = fs.statfsSync(HOME);
    const totalMb = Math.round((st.blocks * st.bsize) / 1e6);
    const availMb = Math.round((st.bavail * st.bsize) / 1e6);
    storage = { availableMb: availMb, totalMb };
  } catch {}

  const procSnapshot = readJsonSafe(path.join(TMP_DIR, 'vscodroid-processes.json'));
  const sessionState = readJsonSafe(path.join(VSCODROID_DIR, 'antigravity-session.json'));
  const hub = getLatestHub();
  const hubProbe = hub ? await httpRequestJson(`http://127.0.0.1:${hub.httpPort}/healthz`, { timeoutMs: 2000 }) : null;
  const bridgeProbe = await httpRequestJson(`http://127.0.0.1:${BRIDGE_PORT}/api/health`, { timeoutMs: 1500 });
  const phoneMcpHealthUrl = PHONE_MCP_URL.replace(/\/mcp\/?$/, '/health');
  const phoneMcpProbe = await httpRequestJson(phoneMcpHealthUrl, { timeoutMs: 1500 });
  const wsBridgeProbe = await httpRequestJson(`http://127.0.0.1:${WORKSTATION_BRIDGE_PORT}/health`, { timeoutMs: 1500 });

  return {
    timestamp: new Date().toISOString(),
    uptimeSec: Math.round(os.uptime()),
    cpuCount: os.cpus().length,
    loadAvg: os.loadavg(),
    memoryMb: { free: freeMemMb, total: totalMemMb, used: totalMemMb - freeMemMb },
    storage,
    phantomProcesses: procSnapshot
      ? {
          total: procSnapshot.total,
          budget: procSnapshot.budget,
          tree: procSnapshot.tree,
        }
      : null,
    antigravityDaemon: hub
      ? {
          pid: hub.pid,
          httpPort: hub.httpPort,
          httpsPort: hub.httpsPort,
          lsVersion: hub.lsVersion,
          healthy: Boolean(hubProbe && hubProbe.status > 0 && hubProbe.status < 500),
        }
      : null,
    standaloneExtension: sessionState,
    geminiBridge: {
      url: `http://127.0.0.1:${BRIDGE_PORT}`,
      online: Boolean(bridgeProbe.ok),
      counts: store.getBridgeCounts(),
    },
    phoneMcp: {
      url: PHONE_MCP_URL,
      online: Boolean(phoneMcpProbe.ok),
      info: phoneMcpProbe.json || null,
    },
    workstationBridge: {
      url: `http://127.0.0.1:${WORKSTATION_BRIDGE_PORT}`,
      online: Boolean(
        wsBridgeProbe.ok &&
          wsBridgeProbe.json?.status === 'ok' &&
          wsBridgeProbe.json?.service === 'antigravity-workstation-bridge'
      ),
      info: wsBridgeProbe.json || null,
    },
    backgroundJobs: listTmuxJobs(),
  };
}

function startBackgroundJob({ name, command, cwd }) {
  const cleanName = sanitizeJobName(name || `job-${Date.now()}`);
  if (!cleanName) throw new Error('Invalid job name');
  const cmd = String(command || '').trim();
  if (!cmd) throw new Error('Command is required');
  const workDir = cwd ? path.resolve(String(cwd)) : WORKSPACE;
  fs.mkdirSync(JOBS_DIR, { recursive: true });
  const logFile = path.join(JOBS_DIR, `${cleanName}.log`);
  const metaFile = path.join(JOBS_DIR, `${cleanName}.json`);
  const session = `agjob_${cleanName}`;

  // Stop existing session with same name if present
  spawnSync('tmux', ['kill-session', '-t', session], {
    env: { ...process.env, TMUX_TMPDIR: TMP_DIR },
  });

  const wrapped = `cd ${JSON.stringify(workDir)} && ( ${cmd} ) 2>&1 | tee -a ${JSON.stringify(logFile)}; ec=\${PIPESTATUS[0]}; echo "[EXITED:\${ec} $(date -Iseconds)]" >> ${JSON.stringify(logFile)}`;
  fs.writeFileSync(logFile, `[STARTED ${new Date().toISOString()}] ${cmd}\n`, 'utf8');
  fs.writeFileSync(
    metaFile,
    JSON.stringify({ name: cleanName, session, command: cmd, cwd: workDir, logFile, startedAt: new Date().toISOString() }, null, 2) + '\n',
    'utf8'
  );

  const res = spawnSync('tmux', ['new-session', '-d', '-s', session, 'bash', '-c', wrapped], {
    encoding: 'utf8',
    env: { ...process.env, TMUX_TMPDIR: TMP_DIR },
  });
  if (res.status !== 0) {
    throw new Error(`Failed to launch tmux job: ${(res.stderr || res.stdout || '').trim()}`);
  }
  return { ok: true, name: cleanName, session, cwd: workDir, logFile };
}

function getBackgroundJobStatus({ name, tailLines = 40 } = {}) {
  const active = listTmuxJobs();
  if (!name) {
    let saved = [];
    if (fs.existsSync(JOBS_DIR)) {
      saved = fs
        .readdirSync(JOBS_DIR)
        .filter((f) => f.endsWith('.json'))
        .map((f) => readJsonSafe(path.join(JOBS_DIR, f)))
        .filter(Boolean);
    }
    const activeNames = new Set(active.map((a) => a.name));
    return {
      activeJobs: active,
      allRecordedJobs: saved.map((j) => ({ ...j, running: activeNames.has(j.name) })),
    };
  }
  const cleanName = sanitizeJobName(name);
  const running = active.some((j) => j.name === cleanName);
  const logFile = path.join(JOBS_DIR, `${cleanName}.log`);
  const meta = readJsonSafe(path.join(JOBS_DIR, `${cleanName}.json`));
  let logTail = '';
  if (fs.existsSync(logFile)) {
    const lines = fs.readFileSync(logFile, 'utf8').split(/\r?\n/);
    logTail = lines.slice(-Math.max(1, Math.min(300, Number(tailLines) || 40))).join('\n');
  }
  return { name: cleanName, running, meta, logTail };
}

function stopBackgroundJob({ name }) {
  const cleanName = sanitizeJobName(name);
  if (!cleanName) throw new Error('Job name is required');
  const session = `agjob_${cleanName}`;
  const res = spawnSync('tmux', ['kill-session', '-t', session], {
    encoding: 'utf8',
    env: { ...process.env, TMUX_TMPDIR: TMP_DIR },
  });
  return { ok: res.status === 0, name: cleanName, session, note: res.status === 0 ? 'stopped' : 'not_running' };
}

async function askGeminiInteractionsApi(prompt, model = 'gemini-4-hydrogen') {
  const envFile = loadWorkspaceEnv();
  const apiKey = process.env.GEMINI_API_KEY || envFile.GEMINI_API_KEY || '';
  if (!apiKey) {
    return { ok: false, error: 'GEMINI_API_KEY not configured in .env or environment' };
  }
  const resp = await fetch('https://generativelanguage.googleapis.com/v1beta/interactions', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'x-goog-api-key': apiKey,
    },
    body: JSON.stringify({
      model,
      input: prompt,
    }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    return { ok: false, status: resp.status, error: data?.error?.message || 'Gemini API request failed' };
  }
  const outputs = Array.isArray(data.outputs) ? data.outputs : [];
  const text = outputs
    .filter((o) => o && typeof o.text === 'string')
    .map((o) => o.text)
    .join('\n')
    .trim();
  return { ok: true, interactionId: data.id || null, text: text || JSON.stringify(data) };
}

function tryOpenGeminiApp(url = 'https://gemini.google.com/app') {
  const xdgOpen = '/data/user/0/com.vscodroid/files/server/xdg-open.js';
  if (!fs.existsSync(xdgOpen)) {
    return { launched: false, reason: 'xdg-open helper unavailable' };
  }
  try {
    execFileSync(process.execPath, [xdgOpen, url], { timeout: 3000, stdio: 'ignore' });
    return { launched: true, url };
  } catch (err) {
    return { launched: false, reason: err?.message || 'launch_failed' };
  }
}

async function controlPcBrowser({ action = 'status', mode = 'gui', url = 'about:blank' } = {}) {
  const baseUrl = `http://127.0.0.1:${PC_BROWSER_PORT}`;
  if (action === 'open_in_android') {
    const startRes = await controlPcBrowser({ action: 'start', mode, url });
    return { ...startRes, openExternal: tryOpenGeminiApp(`${baseUrl}/`) };
  }

  let health = await httpRequestJson(`${baseUrl}/api/health`, { timeoutMs: 1500 });
  if (action === 'status') {
    return health.ok
      ? { online: true, ...health.json }
      : {
          online: false,
          runtimeInstalled: fs.existsSync('/data/data/com.vscodroid/pc/manifest.json'),
          uiUrl: `${baseUrl}/`,
        };
  }
  if (action === 'stop') {
    if (!health.ok) return { ok: true, note: 'not_running' };
    const r = await httpRequestJson(`${baseUrl}/api/stop`, { method: 'POST', body: {}, timeoutMs: 5000 });
    return r.json || r;
  }
  if (action === 'shutdown') {
    if (!health.ok) return { ok: true, note: 'not_running' };
    const r = await httpRequestJson(`${baseUrl}/api/shutdown`, { method: 'POST', body: {}, timeoutMs: 4000 });
    return r.json || { ok: true };
  }
  if (action === 'start' || action === 'restart') {
    if (!health.ok) {
      const serverScript = path.join(WORKSPACE, 'tools', 'pc-browser', 'browser_server.mjs');
      fs.mkdirSync(TMP_DIR, { recursive: true });
      const logFd = fs.openSync(path.join(TMP_DIR, 'pc-browser-server.log'), 'a');
      const child = spawn(process.execPath, [serverScript], {
        detached: true,
        stdio: ['ignore', logFd, logFd],
        env: { ...process.env },
      });
      child.unref();
      fs.closeSync(logFd);
      const deadline = Date.now() + 6000;
      while (Date.now() < deadline) {
        health = await httpRequestJson(`${baseUrl}/api/health`, { timeoutMs: 800 });
        if (health.ok) break;
        await new Promise((r) => setTimeout(r, 150));
      }
    }
    const endpoint = action === 'restart' ? '/api/restart' : '/api/start';
    const r = await httpRequestJson(`${baseUrl}${endpoint}`, {
      method: 'POST',
      body: { mode, initialUrl: url },
      timeoutMs: 25000,
    });
    return r.json || r;
  }
  throw new Error(`Unsupported pc_browser_control action: ${action}`);
}

async function controlIdaWorkbench({ action = 'status' } = {}) {
  const baseUrl = `http://127.0.0.1:${IDA_WORKBENCH_PORT}`;
  let health = await httpRequestJson(`${baseUrl}/api/health`, { timeoutMs: 1500 });
  if (action === 'status') {
    const snapPath = path.join(VSCODROID_DIR, 'ida_handoff.json');
    return {
      online: Boolean(health.ok),
      uiUrl: `${baseUrl}/`,
      toolchainsInstalled: fs.existsSync('/data/data/com.vscodroid/pc/toolchain_manifest.json'),
      latestHandoff: readJsonSafe(snapPath),
    };
  }
  if (action === 'stop' || action === 'shutdown') {
    if (!health.ok) return { ok: true, note: 'not_running' };
    const r = await httpRequestJson(`${baseUrl}/api/shutdown`, { method: 'POST', body: {}, timeoutMs: 3000 });
    return r.json || { ok: true };
  }
  if (action === 'start') {
    if (!health.ok) {
      const serverScript = path.join(WORKSPACE, 'tools', 'ida-workbench', 'workbench_server.mjs');
      fs.mkdirSync(TMP_DIR, { recursive: true });
      const logFd = fs.openSync(path.join(TMP_DIR, 'ida-workbench-server.log'), 'a');
      const child = spawn(process.execPath, [serverScript], {
        detached: true,
        stdio: ['ignore', logFd, logFd],
        env: { ...process.env, IDA_WORKBENCH_PORT: String(IDA_WORKBENCH_PORT) },
      });
      child.unref();
      fs.closeSync(logFd);
      const deadline = Date.now() + 6000;
      while (Date.now() < deadline) {
        health = await httpRequestJson(`${baseUrl}/api/health`, { timeoutMs: 800 });
        if (health.ok) break;
        await new Promise((r) => setTimeout(r, 150));
      }
    }
    return { ok: Boolean(health.ok), uiUrl: `${baseUrl}/` };
  }
  throw new Error(`Unsupported ida_workbench_control action: ${action}`);
}

async function callPhoneMcp({ method = 'tools/list', params = {}, bearerToken = '' }) {
  const tokenFilePath = path.join(VSCODROID_DIR, 'phone_mcp_token');
  let fileToken = '';
  try {
    if (fs.existsSync(tokenFilePath)) {
      fileToken = fs.readFileSync(tokenFilePath, 'utf8').trim();
    }
  } catch {}
  const envFile = loadWorkspaceEnv();
  const explicit = String(bearerToken || '').trim();
  if (explicit) {
    try {
      store.setKV('phone_mcp_token', explicit);
      fs.mkdirSync(VSCODROID_DIR, { recursive: true });
      fs.writeFileSync(tokenFilePath, explicit + '\n', { mode: 0o600 });
    } catch {}
  }
  const token = explicit || process.env.PHONE_MCP_TOKEN || fileToken || store.getKV('phone_mcp_token', '') || envFile.PHONE_MCP_TOKEN || '';
  const headers = {
    'Content-Type': 'application/json',
    Accept: 'application/json, text/event-stream',
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  const resp = await httpRequestJson(PHONE_MCP_URL, {
    method: 'POST',
    headers,
    body: {
      jsonrpc: '2.0',
      id: `ag-${Date.now()}`,
      method,
      params,
    },
    timeoutMs: 12000,
  });
  if (!resp.ok) {
    return {
      ok: false,
      url: PHONE_MCP_URL,
      status: resp.status,
      error: resp.error || resp.text || 'Phone-MCP unreachable (launch Android Antigravity Omni app to start :8788)',
    };
  }
  const rpcJson = resp.json || resp.text;
  if (rpcJson && rpcJson.result && Array.isArray(rpcJson.result.content)) {
    const savedFrames = [];
    const compactContent = rpcJson.result.content.map((item) => {
      if (item && item.type === 'image' && typeof item.data === 'string' && item.data.length > 0) {
        try {
          fs.mkdirSync(TMP_DIR, { recursive: true });
          const ext = String(item.mimeType || '').includes('png') ? 'png' : 'jpg';
          const outPath = path.join(TMP_DIR, `omni_frame_${Date.now()}.${ext}`);
          fs.writeFileSync(outPath, Buffer.from(item.data, 'base64'));
          savedFrames.push(outPath);
          return { type: 'image_saved', mimeType: item.mimeType, savedFramePath: outPath, bytes: item.data.length };
        } catch {}
      }
      return item;
    });
    rpcJson.result.content = compactContent;
    if (savedFrames.length > 0) {
      rpcJson.result.savedFrames = savedFrames;
    }
  }
  return { ok: true, response: rpcJson };
}

async function controlWorkstationBridge({ action = 'status', stationId = '', stationName = '', stationUrl = '', stationKind = 'lab' } = {}) {
  const baseUrl = `http://127.0.0.1:${WORKSTATION_BRIDGE_PORT}`;
  const pyBin = path.join(WORKSPACE, '.venv', 'bin', 'python');
  const script = path.join(WORKSPACE, 'tools', 'workstation_bridge.py');
  const tokenPath = path.join(VSCODROID_DIR, 'workstation_bridge_token');
  const readTok = () => (fs.existsSync(tokenPath) ? fs.readFileSync(tokenPath, 'utf8').trim() : '');

  if (action === 'start') {
    const out = execFileSync(pyBin, [script, 'start'], { encoding: 'utf8', timeout: 15000 });
    try { return JSON.parse(out); } catch { return { ok: true, output: out.trim() }; }
  }
  if (action === 'stop') {
    const out = execFileSync(pyBin, [script, 'stop'], { encoding: 'utf8', timeout: 8000 });
    try { return JSON.parse(out); } catch { return { ok: true, output: out.trim() }; }
  }
  if (action === 'desktop_start' || action === 'desktop_stop' || action === 'ubuntu_gui_start' || action === 'ubuntu_gui_stop') {
    const tok = readTok();
    const epMap = {
      desktop_start: '/api/desktop/start',
      desktop_stop: '/api/desktop/stop',
      ubuntu_gui_start: '/api/ubuntu-gui/start',
      ubuntu_gui_stop: '/api/ubuntu-gui/stop',
    };
    const ep = epMap[action];
    const r = await httpRequestJson(`${baseUrl}${ep}`, {
      method: 'POST',
      headers: tok ? { Authorization: `Bearer ${tok}` } : {},
      body: {},
      timeoutMs: 30000,
    });
    return r.json || r;
  }
  if (action === 'stations' || action === 'set_station') {
    const tok = readTok();
    const body = action === 'set_station' && stationId && stationUrl
      ? { id: stationId, name: stationName || stationId, kind: stationKind, url: stationUrl }
      : null;
    const r = await httpRequestJson(`${baseUrl}/api/stations`, {
      method: body ? 'POST' : 'GET',
      headers: tok ? { Authorization: `Bearer ${tok}` } : {},
      body,
      timeoutMs: 5000,
    });
    return r.json || r;
  }
  const h = await httpRequestJson(`${baseUrl}/health`, { timeoutMs: 2000 });
  return h.ok ? { online: true, ...h.json } : { online: false, url: baseUrl };
}

// ---- Tool Definitions ----

const TOOLS = [
  {
    name: 'workstation_status',
    description:
      'Inspect live Android Antigravity workstation health: RAM, CPU, storage, phantom process count, Antigravity daemon /healthz, Standalone extension persistence state, 2-way Gemini Bridge status, Phone-MCP status, and active background tmux jobs.',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  },
  {
    name: 'background_job_start',
    description:
      'Start a persistent background shell job in a detached tmux session that survives display-off, app minimize, and WebView reloads.',
    inputSchema: {
      type: 'object',
      properties: {
        name: { type: 'string', description: 'Short identifier for the background job (e.g., build-apk, dev-server).' },
        command: { type: 'string', description: 'Shell command to run persistently.' },
        cwd: { type: 'string', description: 'Working directory (defaults to workspace root).' },
      },
      required: ['name', 'command'],
    },
  },
  {
    name: 'background_job_status',
    description: 'List active persistent tmux background jobs or tail the live log of a specific job.',
    inputSchema: {
      type: 'object',
      properties: {
        name: { type: 'string', description: 'Optional job name to inspect and tail logs.' },
        tailLines: { type: 'number', description: 'Number of log lines to return (default 40).' },
      },
    },
  },
  {
    name: 'background_job_stop',
    description: 'Stop a running persistent tmux background job by name.',
    inputSchema: {
      type: 'object',
      properties: {
        name: { type: 'string', description: 'Name of the job to stop.' },
      },
      required: ['name'],
    },
  },
  {
    name: 'memory_save',
    description: 'Save or update a permanent cross-conversation memory note in the local SQLite hub.',
    inputSchema: {
      type: 'object',
      properties: {
        key: { type: 'string', description: 'Unique key for the memory entry.' },
        value: { type: 'string', description: 'Content to remember permanently.' },
        tags: {
          type: 'array',
          items: { type: 'string' },
          description: 'Optional categorization tags.',
        },
      },
      required: ['key', 'value'],
    },
  },
  {
    name: 'memory_search',
    description: 'Search or list permanent cross-conversation memories by keyword or tag.',
    inputSchema: {
      type: 'object',
      properties: {
        query: { type: 'string', description: 'Optional substring query across key, value, and tags.' },
        tag: { type: 'string', description: 'Optional exact tag filter.' },
        limit: { type: 'number', description: 'Max rows to return (default 50).' },
      },
    },
  },
  {
    name: 'memory_delete',
    description: 'Delete a saved permanent memory entry by key.',
    inputSchema: {
      type: 'object',
      properties: {
        key: { type: 'string', description: 'Key to delete.' },
      },
      required: ['key'],
    },
  },
  {
    name: 'gemini_bridge_inbox',
    description:
      'Read messages from the persistent 2-way Gemini Phone Bridge (incoming shares from the phone Gemini app, Bridge PWA, or Omni AppFunctions).',
    inputSchema: {
      type: 'object',
      properties: {
        direction: { type: 'string', enum: ['inbound', 'outbound', 'all'], description: 'Filter direction (default inbound).' },
        status: { type: 'string', enum: ['unread', 'read', 'pending', 'all'], description: 'Filter status (default unread).' },
        limit: { type: 'number', description: 'Max messages to return (default 20).' },
        markRead: { type: 'boolean', description: 'Mark returned inbound messages as read (default false).' },
      },
    },
  },
  {
    name: 'gemini_bridge_send',
    description:
      'Send an outbound message/handoff to the 2-way Gemini Phone Bridge. Optionally launches the Gemini phone app deep-link or invokes the Gemini Interactions API for an automated 2-way reply.',
    inputSchema: {
      type: 'object',
      properties: {
        content: { type: 'string', description: 'Message, prompt, or handoff summary to send.' },
        target: { type: 'string', description: 'Logical target (e.g., gemini-app, gemini-api, omni-app).' },
        openInGeminiApp: { type: 'boolean', description: 'If true, triggers Android xdg-open to launch the Gemini app.' },
        askGeminiApi: { type: 'boolean', description: 'If true and GEMINI_API_KEY is set, runs a live Gemini Interactions API turn and records the reply in the bridge timeline.' },
        model: { type: 'string', description: 'Optional Gemini model when askGeminiApi is true (default gemini-4-hydrogen).' },
      },
      required: ['content'],
    },
  },
  {
    name: 'phone_mcp_call',
    description:
      'Call the Android Antigravity Omni Phone-MCP server (http://127.0.0.1:8788/mcp) using MCP JSON-RPC (e.g., tools/list or tools/call) for security-gated Android device automation.',
    inputSchema: {
      type: 'object',
      properties: {
        method: { type: 'string', description: 'JSON-RPC method such as tools/list or tools/call.' },
        params: { type: 'object', description: 'JSON-RPC params object.' },
        bearerToken: { type: 'string', description: 'Optional bearer token override.' },
      },
      required: ['method'],
    },
  },
  {
    name: 'pc_browser_control',
    description:
      'Inspect, start, stop, or open the native aarch64 Desktop Chromium (PC Browser) running inside VSCodroid (CDP :9222, noVNC Web UI :8792).',
    inputSchema: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['status', 'start', 'stop', 'restart', 'shutdown', 'open_in_android'],
          description: 'Lifecycle action (default status).',
        },
        mode: {
          type: 'string',
          enum: ['gui', 'headless'],
          description: 'Browser mode: gui (Xvnc + Openbox viewable in VS Code) or headless (--headless=new).',
        },
        url: { type: 'string', description: 'Optional initial URL when starting.' },
      },
    },
  },
  {
    name: 'ida_workbench_control',
    description:
      'Inspect, start, stop, or read latest IDA handoff snapshot from the IDA Reverse Engineering & Polyglot Workbench (http://127.0.0.1:8794/).',
    inputSchema: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['status', 'start', 'stop', 'shutdown'],
          description: 'Lifecycle action (default status).',
        },
      },
    },
  },
  {
    name: 'workstation_bridge_control',
    description:
      'Manage the persistent Antigravity Workstation Bridge (:8796 PTY/tmux, Desktop noVNC :8792, and synced Station URLs in ~/.vscodroid/stations.json).',
    inputSchema: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['status', 'start', 'stop', 'desktop_start', 'desktop_stop', 'ubuntu_gui_start', 'ubuntu_gui_stop', 'stations', 'set_station'],
          description: 'Action to execute (default status).',
        },
        stationId: { type: 'string', description: 'Station ID for set_station (e.g. ubuntu-tty, ubuntu-gui, kali-tty).' },
        stationName: { type: 'string', description: 'Display name for set_station.' },
        stationUrl: { type: 'string', description: 'Target URL for set_station.' },
        stationKind: { type: 'string', description: 'Kind: terminal | desktop | lab | portal.' },
      },
    },
  },
  {
    name: 'rf_signal_analyze',
    description:
      'Capture live built-in Wi-Fi (ScanResult + raw 802.11 Information Elements -> DLT_IEEE802_11_RADIO PCAP) and 5G NR / 4G LTE / 3G WCDMA / 2G GSM cellular telemetry from Android Antigravity Omni (:8788), then dissect via Kali Linux tshark and audit anomalies.',
    inputSchema: {
      type: 'object',
      properties: {
        triggerScan: { type: 'boolean', description: 'Trigger an active Wi-Fi scan before reading (default false).' },
        runTshark: { type: 'boolean', description: 'Dissect synthesized 802.11 PCAP with Kali Linux tshark (default true).' },
        maxAps: { type: 'number', description: 'Max Wi-Fi APs to include (default 100).' },
      },
    },
  },
  {
    name: 'rf_rawcap_analyze',
    description:
      'Control the separate rootless Android VpnService RawCap tunnel (status | start | stop | analyze) capturing live 5G/4G/Wi-Fi IPv4/IPv6 TCP/UDP/DNS/TLS/HTTP packets and dissecting them in Kali Linux tshark.',
    inputSchema: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['status', 'start', 'stop', 'analyze'],
          description: 'Action to execute (default status).',
        },
        excludeVscodroid: { type: 'boolean', description: 'Exclude com.vscodroid when starting RawCap tunnel.' },
      },
    },
  },
  {
    name: 'phone_sensors',
    description:
      'Sample all 54 Android hardware sensors (IMU, barometer, light, proximity, battery, thermal headroom, NFC, display, audio, GNSS) or actuate torch/haptics via Android Antigravity Omni (:8788/mcp).',
    inputSchema: {
      type: 'object',
      properties: {
        mode: {
          type: 'string',
          enum: ['snapshot', 'torch', 'vibrate'],
          description: 'Action mode (default snapshot).',
        },
        durationMs: { type: 'number', description: 'Sampling or vibration duration in ms (default 250).' },
        rate: { type: 'string', enum: ['fastest', 'game', 'ui', 'normal'], description: 'Sensor sampling rate (default game).' },
        enable: { type: 'boolean', description: 'Enable/disable camera LED torch when mode=torch.' },
      },
    },
  },
  {
    name: 'offline_ai_status',
    description:
      'Inspect the 100% offline Ascend-Qwen2.5-7B AI runtime (~/models/*.gguf, Cortex-A78 affinity, Adreno 710 Vulkan, llama-server :11435, Ollama :11434).',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  },
  {
    name: 'offline_ai_chat',
    description:
      'Run local offline inference on Ascend-Qwen2.5-7B via 127.0.0.1:11435 (auto-starts detached Cortex-A78 server if idle). Zero external network required.',
    inputSchema: {
      type: 'object',
      properties: {
        prompt: { type: 'string', description: 'Prompt or coding task to run offline.' },
        filePath: { type: 'string', description: 'Optional workspace file path to attach as context.' },
        maxTokens: { type: 'number', description: 'Max generated tokens (default 256).' },
      },
      required: ['prompt'],
    },
  },
  {
    name: 'pyramide_bridge_control',
    description:
      'Control the permanent offline Pyramide <-> Antigravity bridge (127.0.0.1:8795 + /sdcard/PyramideBridge/) for Tensor, Quantum, OffSec/RE, and Offline AI.',
    inputSchema: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['status', 'start', 'stop', 'launch_pyramide'],
          description: 'Action to perform on the Pyramide bridge.',
        },
      },
      required: ['action'],
    },
  },
  {
    name: 'dual_antigravity_bridge',
    description:
      'Connect and orchestrate the installed Google Antigravity Android app (com.google.android.apps.antigravity) with this VSCodroid Antigravity workstation via Phone-MCP (:8788), 2-Way Bridge (:8790), and official antigravity.google Remote Control links.',
    inputSchema: {
      type: 'object',
      properties: {
        action: {
          type: 'string',
          enum: ['status', 'launch', 'launch_gemini', 'return_home', 'handoff', 'inbox', 'open_remote', 'offline_ask', 'linux_exec', 'omni_inbound', 'capture_reply'],
          description: 'Bidirectional Tri-Brain + Offline LLM + 3-Linux Omni Relay action.',
        },
        sender: {
          type: 'string',
          description: 'Origin brain for action="omni_inbound" (e.g. "mobile-gemini", "android-antigravity", "offline-llm").',
        },
        brain: {
          type: 'string',
          enum: ['antigravity', 'gemini'],
          description: 'Target brain to capture latest reply from (for action="capture_reply").',
        },
        prompt: {
          type: 'string',
          description: 'Task or message to hand off (for action="handoff" or "offline_ask").',
        },
        env: {
          type: 'string',
          enum: ['fhs', 'ubuntu', 'kali'],
          description: 'Target Linux environment (for action="linux_exec", default "fhs").',
        },
        command: {
          type: 'string',
          description: 'Shell command to run inside the selected Linux environment (for action="linux_exec").',
        },
        mode: {
          type: 'string',
          enum: ['bridge', 'ui'],
          description: 'Handoff delivery mode (default "bridge").',
        },
        url: {
          type: 'string',
          description: 'Official https://antigravity.google/r/... Remote Control URL (for action="open_remote").',
        },
        limit: {
          type: 'number',
          description: 'Max messages to return (for action="inbox", default 10).',
        },
      },
      required: ['action'],
    },
  },
];

const RESOURCES = [
  {
    uri: 'antigravity://workstation/status',
    name: 'Workstation Status',
    description: 'Live JSON health snapshot of the Android Antigravity workstation, daemon, and bridges.',
    mimeType: 'application/json',
  },
  {
    uri: 'antigravity://bridge/timeline',
    name: 'Gemini Phone Bridge Timeline',
    description: 'Recent 2-way messages exchanged between the phone Gemini app / Bridge PWA and Antigravity.',
    mimeType: 'application/json',
  },
  {
    uri: 'antigravity://memory/all',
    name: 'Persistent Mobile Memories',
    description: 'All cross-conversation persistent memory notes stored in mobile_hub.db.',
    mimeType: 'application/json',
  },
];

async function executeTool(name, args = {}) {
  switch (name) {
    case 'workstation_status':
      return await getWorkstationStatus();
    case 'background_job_start':
      return startBackgroundJob(args);
    case 'background_job_status':
      return getBackgroundJobStatus(args);
    case 'background_job_stop':
      return stopBackgroundJob(args);
    case 'memory_save':
      return store.saveMemory(args.key, args.value, args.tags || []);
    case 'memory_search':
      return store.searchMemories(args.query || '', args.tag || '', args.limit || 50);
    case 'memory_delete':
      return { deleted: store.deleteMemory(args.key), key: args.key };
    case 'gemini_bridge_inbox': {
      const direction = args.direction || 'inbound';
      const status = args.status || 'unread';
      const messages = store.listBridgeMessages({ direction, status, limit: args.limit || 20 });
      if (args.markRead && messages.length > 0) {
        const inboundIds = messages.filter((m) => m.direction === 'inbound' && m.status === 'unread').map((m) => m.id);
        store.markBridgeMessagesStatus(inboundIds, 'read');
      }
      return { counts: store.getBridgeCounts(), messages };
    }
    case 'gemini_bridge_send': {
      const msg = store.addBridgeMessage({
        direction: 'outbound',
        source: 'antigravity-mcp',
        sender: 'antigravity',
        content: args.content,
        metadata: { target: args.target || 'gemini-app' },
        status: 'sent',
        conversationId: process.env.ANTIGRAVITY_CONVERSATION_ID || null,
      });
      const result = { sent: msg };
      if (args.openInGeminiApp) {
        result.appLaunch = tryOpenGeminiApp();
      }
      if (args.askGeminiApi) {
        const apiReply = await askGeminiInteractionsApi(args.content, args.model || 'gemini-4-hydrogen');
        result.geminiApi = apiReply;
        if (apiReply.ok && apiReply.text) {
          result.recordedReply = store.addBridgeMessage({
            direction: 'inbound',
            source: 'gemini-api',
            sender: args.model || 'gemini-4-hydrogen',
            content: apiReply.text,
            metadata: { interactionId: apiReply.interactionId, inReplyTo: msg.id },
            status: 'read',
            conversationId: process.env.ANTIGRAVITY_CONVERSATION_ID || null,
          });
        }
      }
      // Notify running Bridge HTTP hub so live SSE clients update immediately
      await httpRequestJson(`http://127.0.0.1:${BRIDGE_PORT}/api/notify`, {
        method: 'POST',
        body: { event: 'message', message: msg },
        timeoutMs: 800,
      });
      return result;
    }
    case 'phone_mcp_call':
      return await callPhoneMcp(args);
    case 'pc_browser_control':
      return await controlPcBrowser(args);
    case 'ida_workbench_control':
      return await controlIdaWorkbench(args);
    case 'workstation_bridge_control':
      return await controlWorkstationBridge(args);
    case 'rf_signal_analyze': {
      const pyBin = path.join(WORKSPACE, '.venv', 'bin', 'python');
      const script = path.join(WORKSPACE, 'tools', 'rf_analyzer.py');
      const cliArgs = [script];
      if (args.triggerScan) cliArgs.push('--scan');
      if (args.runTshark === false) cliArgs.push('--no-tshark');
      if (args.maxAps) cliArgs.push('--max-aps', String(args.maxAps));
      const out = execFileSync(pyBin, cliArgs, { encoding: 'utf8', timeout: 60000 });
      return JSON.parse(out);
    }
    case 'rf_rawcap_analyze': {
      const pyBin = path.join(WORKSPACE, '.venv', 'bin', 'python');
      const script = path.join(WORKSPACE, 'tools', 'rf_analyzer.py');
      const action = args.action || 'status';
      const cliArgs = [script, '--rawcap', action];
      if (args.excludeVscodroid) cliArgs.push('--exclude-vscodroid');
      const out = execFileSync(pyBin, cliArgs, { encoding: 'utf8', timeout: 60000 });
      return JSON.parse(out);
    }
    case 'phone_sensors': {
      const mode = args.mode || 'snapshot';
      if (mode === 'torch' || mode === 'vibrate') {
        return await callPhoneMcp({
          method: 'tools/call',
          params: {
            name: 'hardware_sensor_actuate',
            arguments: {
              action: mode,
              enable: args.enable === false ? 'false' : 'true',
              duration_ms: String(args.durationMs || 180),
            },
          },
        });
      }
      return await callPhoneMcp({
        method: 'tools/call',
        params: {
          name: 'sensor_snapshot',
          arguments: {
            duration_ms: String(args.durationMs || 250),
            rate: String(args.rate || 'game'),
          },
        },
      });
    }
    case 'offline_ai_status': {
      const pyBin = path.join(WORKSPACE, '.venv', 'bin', 'python');
      const script = path.join(WORKSPACE, 'tools', 'offline_ai_engine.py');
      const out = execFileSync(pyBin, [script, 'status'], { encoding: 'utf8', timeout: 15000 });
      return JSON.parse(out);
    }
    case 'offline_ai_chat': {
      const pyBin = path.join(WORKSPACE, '.venv', 'bin', 'python');
      const script = path.join(WORKSPACE, 'tools', 'offline_ai_engine.py');
      const cliArgs = [script, 'chat', String(args.prompt || ''), '--max-tokens', String(args.maxTokens || 256), '--json'];
      if (args.filePath) cliArgs.push('--file', String(args.filePath));
      const out = execFileSync(pyBin, cliArgs, { encoding: 'utf8', timeout: 300000 });
      return JSON.parse(out);
    }
    case 'pyramide_bridge_control': {
      const action = String(args.action || 'status');
      if (action === 'launch_pyramide') {
        return await callPhoneMcp({
          method: 'tools/call',
          params: { name: 'app_launch', arguments: { package_name: 'iiec.pyramide.python' } },
        });
      }
      if (action === 'start') {
        const pyBin = path.join(WORKSPACE, '.venv', 'bin', 'python');
        const script = path.join(WORKSPACE, 'tools', 'pyramide_bridge.py');
        const job = startBackgroundJob({
          name: 'pyramide-bridge',
          command: `${pyBin} ${script} serve`,
        });
        return { started: true, port: PYRAMIDE_BRIDGE_PORT, job };
      }
      if (action === 'stop') {
        return stopBackgroundJob({ name: 'pyramide-bridge' });
      }
      const res = await httpRequestJson(`http://127.0.0.1:${PYRAMIDE_BRIDGE_PORT}/health`, { timeoutMs: 2500 });
      return { online: res.ok, port: PYRAMIDE_BRIDGE_PORT, health: res.json || null, error: res.error || null };
    }
    case 'dual_antigravity_bridge': {
      const pyBin = path.join(WORKSPACE, '.venv', 'bin', 'python');
      const script = path.join(WORKSPACE, 'tools', 'dual_antigravity_bridge.py');
      const action = String(args.action || 'status');
      const cliArgs = [script];
      if (action === 'status') {
        cliArgs.push('status');
      } else if (action === 'launch') {
        cliArgs.push('launch');
      } else if (action === 'launch_gemini') {
        cliArgs.push('launch-gemini');
      } else if (action === 'return_home') {
        cliArgs.push('return-home');
      } else if (action === 'open_remote') {
        cliArgs.push('open-remote', String(args.url || ''));
      } else if (action === 'handoff') {
        cliArgs.push('handoff', String(args.prompt || ''), '--mode', String(args.mode || 'bridge'));
      } else if (action === 'inbox') {
        cliArgs.push('inbox', '--limit', String(args.limit || 10));
      } else if (action === 'offline_ask') {
        cliArgs.push('offline-ask', String(args.prompt || ''));
      } else if (action === 'linux_exec') {
        cliArgs.push('linux-exec', '--env', String(args.env || 'fhs'), String(args.command || ''));
      } else if (action === 'omni_inbound') {
        const relayScript = path.join(WORKSPACE, 'tools', 'omni_relay.py');
        const out = execFileSync(
          pyBin,
          [relayScript, 'inbound', '--sender', String(args.sender || 'external-brain'), String(args.prompt || args.command || '')],
          { encoding: 'utf8', timeout: 60000 }
        );
        return JSON.parse(out);
      } else if (action === 'capture_reply') {
        const relayScript = path.join(WORKSPACE, 'tools', 'omni_relay.py');
        const out = execFileSync(
          pyBin,
          [relayScript, 'capture-reply', '--brain', String(args.brain || 'antigravity')],
          { encoding: 'utf8', timeout: 20000 }
        );
        return JSON.parse(out);
      } else {
        throw new Error(`Unsupported dual_antigravity_bridge action: ${action}`);
      }
      const out = execFileSync(pyBin, cliArgs, { encoding: 'utf8', timeout: 15000 });
      return JSON.parse(out);
    }
    default:
      throw new Error(`Unknown tool: ${name}`);
  }
}

async function readResource(uri) {
  if (uri === 'antigravity://workstation/status') {
    const data = await getWorkstationStatus();
    return [{ uri, mimeType: 'application/json', text: JSON.stringify(data, null, 2) }];
  }
  if (uri === 'antigravity://bridge/timeline') {
    const data = store.listBridgeMessages({ direction: 'all', status: 'all', limit: 50 });
    return [{ uri, mimeType: 'application/json', text: JSON.stringify(data, null, 2) }];
  }
  if (uri === 'antigravity://memory/all') {
    const data = store.searchMemories('', '', 200);
    return [{ uri, mimeType: 'application/json', text: JSON.stringify(data, null, 2) }];
  }
  throw new Error(`Unknown resource URI: ${uri}`);
}

function sendJson(obj) {
  process.stdout.write(JSON.stringify(obj) + '\n');
}

async function handleRequest(req) {
  const { id, method, params } = req || {};
  // Notifications carry no id and expect no response
  const isNotification = id === undefined || id === null;

  try {
    if (method === 'initialize') {
      if (!isNotification) {
        sendJson({
          jsonrpc: '2.0',
          id,
          result: {
            protocolVersion: params?.protocolVersion || PROTOCOL_VERSION,
            capabilities: {
              tools: { listChanged: false },
              resources: { subscribe: false, listChanged: false },
            },
            serverInfo: SERVER_INFO,
          },
        });
      }
      return;
    }
    if (method === 'notifications/initialized' || method === 'notifications/cancelled') {
      return;
    }
    if (method === 'ping') {
      if (!isNotification) sendJson({ jsonrpc: '2.0', id, result: {} });
      return;
    }
    if (method === 'tools/list') {
      if (!isNotification) sendJson({ jsonrpc: '2.0', id, result: { tools: TOOLS } });
      return;
    }
    if (method === 'tools/call') {
      const toolName = params?.name;
      const toolArgs = params?.arguments || {};
      try {
        const output = await executeTool(toolName, toolArgs);
        if (!isNotification) {
          sendJson({
            jsonrpc: '2.0',
            id,
            result: {
              content: [{ type: 'text', text: JSON.stringify(output, null, 2) }],
              isError: false,
            },
          });
        }
      } catch (err) {
        if (!isNotification) {
          sendJson({
            jsonrpc: '2.0',
            id,
            result: {
              content: [{ type: 'text', text: `Tool error (${toolName}): ${err?.message || String(err)}` }],
              isError: true,
            },
          });
        }
      }
      return;
    }
    if (method === 'resources/list') {
      if (!isNotification) sendJson({ jsonrpc: '2.0', id, result: { resources: RESOURCES } });
      return;
    }
    if (method === 'resources/read') {
      const contents = await readResource(params?.uri);
      if (!isNotification) sendJson({ jsonrpc: '2.0', id, result: { contents } });
      return;
    }
    if (!isNotification) {
      sendJson({
        jsonrpc: '2.0',
        id,
        error: { code: -32601, message: `Method not found: ${method}` },
      });
    }
  } catch (err) {
    if (!isNotification) {
      sendJson({
        jsonrpc: '2.0',
        id,
        error: { code: -32603, message: err?.message || String(err) },
      });
    }
  }
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  let parsed;
  try {
    parsed = JSON.parse(trimmed);
  } catch (err) {
    sendJson({ jsonrpc: '2.0', id: null, error: { code: -32700, message: `Parse error: ${err.message}` } });
    return;
  }
  handleRequest(parsed);
});

process.on('SIGINT', () => {
  try { store.close(); } catch {}
  process.exit(0);
});
process.on('SIGTERM', () => {
  try { store.close(); } catch {}
  process.exit(0);
});
