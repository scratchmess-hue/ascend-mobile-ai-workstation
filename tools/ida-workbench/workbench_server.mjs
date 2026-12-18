#!/usr/bin/env node
/**
 * IDA Reverse Engineering & Polyglot Workbench HTTP Server (127.0.0.1:8794)
 *
 * Serves the interactive IDA-Pro-style Web UI inside VS Code (local.ida-workbench)
 * and proxies real native analysis, disassembly, decompilation, CFG extraction,
 * Unicorn CPU emulation, YARA/binwalk scanning, decoders, and polyglot compilers
 * to tools/ida-workbench/re_engine.py.
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const UI_PATH = path.join(__dirname, 'ui', 'index.html');
const ENGINE_PY = path.join(__dirname, 're_engine.py');
const QML_PY = path.join(__dirname, 'quantum_ml_lab.py');
const PROOT_PY = path.join(__dirname, 'proot_linux.py');
const WORKSPACE = process.env.WORKSPACE || '/data/user/0/com.vscodroid/files/projects';
const VENV_PY = path.join(WORKSPACE, '.venv', 'bin', 'python');
const HOME_DIR = process.env.HOME || '/data/user/0/com.vscodroid/files/home';
const TMP_DIR = process.env.TMPDIR || '/data/user/0/com.vscodroid/cache/tmp';
const LAB_DIR = path.join(TMP_DIR, 'ida_lab');
const HOST = process.env.IDA_WORKBENCH_HOST || '127.0.0.1';
const PORT = Number(process.env.IDA_WORKBENCH_PORT || 8794);
const BINARY_EXTS = new Set(['.so', '.elf', '.o', '.exe', '.dll', '.apk', '.dex', '.jar', '.class', '.wasm', '.bin', '.out', '.a']);

function runScript(scriptPath, args, timeoutMs = 60000) {
  return new Promise((resolve) => {
    const py = fs.existsSync(VENV_PY) ? VENV_PY : 'python3';
    const child = spawn(py, [scriptPath, ...args], {
      cwd: WORKSPACE,
      env: { ...process.env, WORKSPACE, HOME: HOME_DIR, TMPDIR: TMP_DIR },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    const out = [];
    const err = [];
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL'); } catch {}
      resolve({ ok: false, error: `Engine timeout (${timeoutMs}ms)` });
    }, timeoutMs);
    child.stdout.on('data', (c) => out.push(c));
    child.stderr.on('data', (c) => err.push(c));
    child.on('error', (e) => {
      clearTimeout(timer);
      resolve({ ok: false, error: e?.message || String(e) });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      const stdout = Buffer.concat(out).toString('utf8').trim();
      const stderr = Buffer.concat(err).toString('utf8').trim();
      if (!stdout) {
        resolve({ ok: false, error: stderr || `Exit code ${code}` });
        return;
      }
      try {
        resolve(JSON.parse(stdout));
      } catch {
        resolve({ ok: code === 0, raw: stdout, stderr });
      }
    });
  });
}

function runEngine(args, timeoutMs = 60000) {
  return runScript(ENGINE_PY, args, timeoutMs);
}

function listWorkspaceBinaries() {
  const results = [];
  const skipDirs = new Set(['.git', 'node_modules', '.venv', '__pycache__', '.pytest_cache', '.gradle']);
  function walk(dir, depth = 0) {
    if (depth > 4 || results.length >= 120) return;
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const ent of entries) {
      if (results.length >= 120) break;
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (!skipDirs.has(ent.name)) walk(full, depth + 1);
      } else if (ent.isFile()) {
        const ext = path.extname(ent.name).toLowerCase();
        let include = BINARY_EXTS.has(ext);
        if (!include && !ext) {
          try {
            const fd = fs.openSync(full, 'r');
            const buf = Buffer.alloc(4);
            fs.readSync(fd, buf, 0, 4, 0);
            fs.closeSync(fd);
            if (buf[0] === 0x7f && buf[1] === 0x45 && buf[2] === 0x4c && buf[3] === 0x46) include = true;
          } catch {}
        }
        if (include) {
          const st = fs.statSync(full);
          results.push({ path: full, rel: path.relative(WORKSPACE, full), size: st.size });
        }
      }
    }
  }
  walk(WORKSPACE, 0);
  if (fs.existsSync(LAB_DIR)) {
    for (const f of fs.readdirSync(LAB_DIR)) {
      const full = path.join(LAB_DIR, f);
      try {
        const st = fs.statSync(full);
        if (st.isFile() && !f.includes('.')) {
          results.unshift({ path: full, rel: `[Lab] ${f}`, size: st.size });
        } else if (st.isDirectory()) {
          for (const sub of fs.readdirSync(full)) {
            const sf = path.join(full, sub);
            if (fs.statSync(sf).isFile() && (BINARY_EXTS.has(path.extname(sub)) || !path.extname(sub))) {
              results.unshift({ path: sf, rel: `[Lab] ${f}/${sub}`, size: fs.statSync(sf).size });
            }
          }
        }
      } catch {}
    }
  }
  return results;
}

function readBodyJson(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (c) => {
      total += c.length;
      if (total > 2 * 1024 * 1024) {
        reject(new Error('Body too large'));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => {
      try {
        const txt = Buffer.concat(chunks).toString('utf8').trim();
        resolve(txt ? JSON.parse(txt) : {});
      } catch (e) {
        reject(e);
      }
    });
    req.on('error', reject);
  });
}

function sendJson(res, status, data) {
  const payload = JSON.stringify(data);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(payload),
    'Cache-Control': 'no-store',
  });
  res.end(payload);
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url || '/', `http://${HOST}:${PORT}`);
  try {
    if (req.method === 'GET' && url.pathname === '/') {
      const html = fs.readFileSync(UI_PATH, 'utf8');
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      res.end(html);
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/health') {
      sendJson(res, 200, { ok: true, service: 'ida-workbench', port: PORT });
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/inventory') {
      sendJson(res, 200, await runEngine(['inventory']));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/files') {
      sendJson(res, 200, { ok: true, files: listWorkspaceBinaries() });
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/aiml/inventory') {
      sendJson(res, 200, await runScript(QML_PY, ['inventory']));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/system/status') {
      sendJson(res, 200, await runScript(PROOT_PY, ['status']));
      return;
    }
    if (req.method === 'POST') {
      const body = await readBodyJson(req);
      if (url.pathname === '/api/analyze') {
        sendJson(res, 200, await runEngine(['analyze', String(body.path || '')]));
        return;
      }
      if (url.pathname === '/api/disasm') {
        sendJson(res, 200, await runEngine(['disasm', String(body.path || ''), '--func', String(body.target || 'entry0'), '--count', String(body.count || 120)]));
        return;
      }
      if (url.pathname === '/api/decompile') {
        sendJson(res, 200, await runEngine(['decompile', String(body.path || ''), '--func', String(body.target || 'entry0')]));
        return;
      }
      if (url.pathname === '/api/cfg') {
        sendJson(res, 200, await runEngine(['cfg', String(body.path || ''), '--func', String(body.target || 'main')]));
        return;
      }
      if (url.pathname === '/api/hex') {
        sendJson(res, 200, await runEngine(['hex', String(body.path || ''), '--offset', String(body.offset || 0), '--length', String(body.length || 512)]));
        return;
      }
      if (url.pathname === '/api/scan') {
        sendJson(res, 200, await runEngine(['scan', String(body.path || ''), '--yara', String(body.yaraRule || '')]));
        return;
      }
      if (url.pathname === '/api/decode') {
        sendJson(res, 200, await runEngine(['decode', String(body.mode || 'base64'), String(body.data || ''), '--fmt', String(body.inputFormat || 'auto'), '--key', String(body.key || '')]));
        return;
      }
      if (url.pathname === '/api/asm') {
        sendJson(res, 200, await runEngine([body.action === 'assemble' ? 'asm-build' : 'asm-disasm', String(body.arch || 'arm64'), String(body.input || '')]));
        return;
      }
      if (url.pathname === '/api/emulate') {
        sendJson(res, 200, await runEngine(['emulate', String(body.arch || 'arm64'), String(body.codeHex || ''), '--regs', JSON.stringify(body.initRegs || {}), '--steps', String(body.maxInsns || 64)]));
        return;
      }
      if (url.pathname === '/api/compile-run') {
        const lang = String(body.language || 'c').replace(/[^a-z0-9_+-]/gi, '');
        const keepDir = body.keepBinary ? path.join(LAB_DIR, lang) : '';
        if (keepDir) fs.mkdirSync(keepDir, { recursive: true });
        const args = ['compile-run', lang, String(body.code || ''), '--stdin', String(body.stdin || '')];
        if (keepDir) args.push('--keep-dir', keepDir);
        sendJson(res, 200, await runEngine(args, 90000));
        return;
      }
      if (url.pathname === '/api/handoff-antigravity') {
        const snapPath = path.join(HOME_DIR, '.vscodroid', 'ida_handoff.json');
        fs.mkdirSync(path.dirname(snapPath), { recursive: true });
        fs.writeFileSync(snapPath, JSON.stringify({ timestamp: new Date().toISOString(), ...body }, null, 2) + '\n', 'utf8');
        sendJson(res, 200, { ok: true, savedTo: snapPath });
        return;
      }
      if (url.pathname === '/api/quantum/qasm') {
        sendJson(res, 200, await runScript(QML_PY, ['qasm', String(body.qasm || ''), '--shots', String(body.shots || 1024), '--noise', String(body.noise || 0)]));
        return;
      }
      if (url.pathname === '/api/quantum/alg') {
        sendJson(res, 200, await runScript(QML_PY, ['qalg', String(body.algorithm || 'bell'), '--qubits', String(body.qubits || 3), '--target', String(body.target || ''), '--shots', String(body.shots || 1024), '--noise', String(body.noise || 0)]));
        return;
      }
      if (url.pathname === '/api/aiml/train') {
        sendJson(res, 200, await runScript(QML_PY, ['ml', '--task', String(body.task || 'mlp_xor'), '--epochs', String(body.epochs || 400)]));
        return;
      }
      if (url.pathname === '/api/proot/exec') {
        sendJson(res, 200, await runScript(PROOT_PY, ['exec', String(body.command || 'uname -a'), '--cwd', String(body.cwd || '/workspace')]));
        return;
      }
      if (url.pathname === '/api/shutdown') {
        sendJson(res, 200, { ok: true });
        setTimeout(() => process.exit(0), 50);
        return;
      }
    }
    sendJson(res, 404, { ok: false, error: 'Not found' });
  } catch (err) {
    sendJson(res, 500, { ok: false, error: err?.message || String(err) });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`IDA Workbench server listening on http://${HOST}:${PORT}`);
});
