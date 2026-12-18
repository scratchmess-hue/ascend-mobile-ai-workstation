#!/usr/bin/env node
/**
 * Lazy-boot MCP wrapper around chrome-devtools-mcp for Antigravity on VSCodroid.
 *
 * - Responds immediately to initialize / tools/list without spawning Chromium at idle.
 * - On the first tools/call, ensures pc-browser (browser_server.mjs + Xvnc + Chromium CDP :9222)
 *   is running and healthy before forwarding the JSON-RPC request to chrome-devtools-mcp.
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const BROWSER_SERVER = path.join(__dirname, 'browser_server.mjs');
const CDP_MCP_BIN = path.join(
  __dirname,
  'node_modules',
  'chrome-devtools-mcp',
  'out',
  'Default',
  'gen',
  'src',
  'bin',
  'chrome-devtools-mcp.js'
);

const PORT = Number(process.env.PC_BROWSER_PORT || 8792);
const CDP_PORT = Number(process.env.PC_BROWSER_CDP_PORT || 9222);
const TMP_DIR = process.env.TMPDIR || '/data/user/0/com.vscodroid/cache/tmp';
const HOME_DIR = process.env.HOME || '/data/user/0/com.vscodroid/files/home';
if (!process.env.TMPDIR) process.env.TMPDIR = TMP_DIR;
if (!process.env.HOME) process.env.HOME = HOME_DIR;
fs.mkdirSync(TMP_DIR, { recursive: true });
const LOG_PATH = path.join(TMP_DIR, 'pc-browser-server.log');

function httpJson(urlPath, method = 'GET', body = null, timeoutMs = 15000) {
  return new Promise((resolve) => {
    const payload = body != null ? JSON.stringify(body) : null;
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port: PORT,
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
    req.on('error', (err) => resolve({ ok: false, error: err?.message || 'error' }));
    if (payload) req.write(payload);
    req.end();
  });
}

async function ensurePcBrowserReady() {
  const health = await httpJson('/api/health', 'GET', null, 1500);
  if (health.ok && health.json?.cdpUp) return;

  if (!health.ok) {
    fs.mkdirSync(TMP_DIR, { recursive: true });
    const outFd = fs.openSync(LOG_PATH, 'a');
    const srv = spawn(process.execPath, [BROWSER_SERVER], {
      detached: true,
      stdio: ['ignore', outFd, outFd],
      env: { ...process.env },
    });
    srv.unref();
    fs.closeSync(outFd);

    const deadline = Date.now() + 6000;
    while (Date.now() < deadline) {
      const h = await httpJson('/api/health', 'GET', null, 800);
      if (h.ok) break;
      await new Promise((r) => setTimeout(r, 150));
    }
  }

  const started = await httpJson('/api/start', 'POST', { mode: process.env.PC_BROWSER_MODE || 'gui' }, 25000);
  if (!started.ok || !started.json?.cdpUp) {
    throw new Error(`Failed to start PC Browser: ${JSON.stringify(started)}`);
  }
}

const child = spawn(
  process.execPath,
  [
    CDP_MCP_BIN,
    `--browserUrl=http://127.0.0.1:${CDP_PORT}`,
    '--viewport=1280x800',
    '--categoryExperimentalWebmcp',
    '--no-usage-statistics',
    '--no-performance-crux',
    '--allowUnrestrictedPaths',
    ...process.argv.slice(2),
  ],
  { stdio: ['pipe', 'pipe', 'pipe'] }
);

child.stdout.pipe(process.stdout);
child.stderr.on('data', (chunk) => process.stderr.write(chunk));
child.on('exit', (code) => process.exit(code ?? 0));

let chain = Promise.resolve();
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });

rl.on('line', (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  chain = chain.then(async () => {
    let parsed = null;
    try {
      parsed = JSON.parse(trimmed);
    } catch {}
    if (parsed?.method === 'tools/call') {
      try {
        await ensurePcBrowserReady();
      } catch (err) {
        if (parsed.id !== undefined && parsed.id !== null) {
          process.stdout.write(
            JSON.stringify({
              jsonrpc: '2.0',
              id: parsed.id,
              result: {
                content: [{ type: 'text', text: `PC Browser startup failed: ${err?.message || err}` }],
                isError: true,
              },
            }) + '\n'
          );
          return;
        }
      }
    }
    child.stdin.write(line + '\n');
  });
});

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => {
    try { child.kill(sig); } catch {}
    process.exit(0);
  });
}
