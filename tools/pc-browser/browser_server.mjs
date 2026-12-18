#!/usr/bin/env node
/**
 * VSCodroid PC Browser Server
 *
 * Manages native aarch64 Desktop Chromium + Xvnc + Openbox inside
 * /data/data/com.vscodroid/pc and exposes:
 *   - HTTP + noVNC Web UI at http://127.0.0.1:8792/
 *   - WebSocket RFB proxy at ws://127.0.0.1:8792/websockify -> 127.0.0.1:5999
 *   - Chrome DevTools Protocol (CDP) at http://127.0.0.1:9222
 *   - Lightweight REST API (/api/health, /api/start, /api/stop, /api/tabs, /api/navigate, ...)
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import WebSocket, { WebSocketServer } from 'ws';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const UI_DIR = path.join(__dirname, 'ui');
const NOVNC_DIR = path.join(__dirname, 'node_modules', '@novnc', 'novnc');

const PC_ROOT = '/data/data/com.vscodroid/pc';
const PC_USR = `${PC_ROOT}/usr`;
const PC_HOME = `${PC_ROOT}/home`;
const PC_TMP = `${PC_USR}/tmp`;
const PROFILE_DIR = `${PC_HOME}/.config/chromium-profile`;
const OPENBOX_RC = `${PC_HOME}/.config/openbox/rc.xml`;

const VSCODROID_LIB = '/data/user/0/com.vscodroid/files/usr/lib';
const EXEC_PRELOAD = `${VSCODROID_LIB}/libtermux-exec.so`;
const PROCSELF_PRELOAD = `${PC_USR}/lib/libvscodroid-procself.so`;
const LINKER = '/system/bin/linker64';

const HTTP_HOST = process.env.PC_BROWSER_HOST || '127.0.0.1';
const HTTP_PORT = Number(process.env.PC_BROWSER_PORT || 8792);
const VNC_DISPLAY = process.env.PC_BROWSER_DISPLAY || ':99';
const VNC_PORT = Number(process.env.PC_BROWSER_VNC_PORT || 5999);
const CDP_PORT = Number(process.env.PC_BROWSER_CDP_PORT || 9222);
const GEOMETRY = process.env.PC_BROWSER_GEOMETRY || '1280x800';

const LOG_DIR = process.env.TMPDIR || '/data/user/0/com.vscodroid/cache/tmp';
const PID_FILE = path.join(LOG_DIR, 'pc-browser-server.pid');

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

const children = {
  xvnc: null,
  openbox: null,
  chromium: null,
};

let startPromise = null;
let currentMode = 'gui';
let proxyRelayServer = null;
let proxyRelayPort = null;

function parseUpstreamProxy() {
  const raw = process.env.HTTPS_PROXY || process.env.https_proxy || process.env.HTTP_PROXY || process.env.http_proxy || '';
  if (!raw) return null;
  try {
    const u = new URL(raw);
    if (!u.hostname || !u.port) return null;
    if (!u.username && !u.password) return { directUrl: `${u.protocol}//${u.hostname}:${u.port}`, authHeader: null, upstream: u };
    const token = Buffer.from(`${decodeURIComponent(u.username)}:${decodeURIComponent(u.password)}`).toString('base64');
    return {
      upstreamHost: u.hostname,
      upstreamPort: Number(u.port),
      authHeader: `Basic ${token}`,
    };
  } catch {
    return null;
  }
}

async function ensureProxyRelay() {
  const info = parseUpstreamProxy();
  if (!info) return null;
  if (info.directUrl) return info.directUrl;
  if (proxyRelayServer && proxyRelayPort) return `http://127.0.0.1:${proxyRelayPort}`;

  const server = http.createServer((req, res) => {
    const headers = { ...req.headers };
    headers['proxy-authorization'] = info.authHeader;
    const up = http.request(
      {
        hostname: info.upstreamHost,
        port: info.upstreamPort,
        method: req.method,
        path: req.url,
        headers,
      },
      (upRes) => {
        res.writeHead(upRes.statusCode || 502, upRes.headers);
        upRes.pipe(res);
      }
    );
    up.on('error', () => {
      if (!res.headersSent) res.writeHead(502);
      res.end();
    });
    req.pipe(up);
  });

  server.on('connect', (req, clientSocket, head) => {
    const upSock = net.connect(info.upstreamPort, info.upstreamHost, () => {
      const lines = [`CONNECT ${req.url} HTTP/1.1`, `Host: ${req.url}`];
      for (let i = 0; i < req.rawHeaders.length; i += 2) {
        const k = req.rawHeaders[i];
        if (!/^proxy-authorization$/i.test(k) && !/^host$/i.test(k)) {
          lines.push(`${k}: ${req.rawHeaders[i + 1]}`);
        }
      }
      lines.push(`Proxy-Authorization: ${info.authHeader}`, '', '');
      upSock.write(lines.join('\r\n'));
      if (head && head.length) upSock.write(head);
    });
    let established = false;
    let buf = Buffer.alloc(0);
    const onData = (chunk) => {
      if (established) return;
      buf = Buffer.concat([buf, chunk]);
      const idx = buf.indexOf('\r\n\r\n');
      if (idx >= 0) {
        const headerPart = buf.slice(0, idx + 4);
        const rest = buf.slice(idx + 4);
        established = true;
        upSock.removeListener('data', onData);
        clientSocket.write(headerPart);
        if (rest.length) clientSocket.write(rest);
        upSock.pipe(clientSocket);
        clientSocket.pipe(upSock);
      }
    };
    upSock.on('data', onData);
    const cleanup = () => {
      try { upSock.destroy(); } catch {}
      try { clientSocket.destroy(); } catch {}
    };
    upSock.on('error', cleanup);
    clientSocket.on('error', cleanup);
  });

  await new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      proxyRelayPort = server.address().port;
      proxyRelayServer = server;
      resolve();
    });
  });
  return `http://127.0.0.1:${proxyRelayPort}`;
}

function findBinary(candidates) {
  for (const cand of candidates) {
    if (fs.existsSync(cand)) return cand;
  }
  return null;
}

function resolveChromiumBin() {
  const manifestBin = findBinary([
    `${PC_USR}/lib/chromium/chrome`,
    `${PC_USR}/lib/chromium/chromium`,
    `${PC_USR}/bin/chromium-browser`,
    `${PC_USR}/bin/chromium`,
  ]);
  if (manifestBin && !isTextWrapper(manifestBin)) return manifestBin;
  // Check ELF binaries inside lib/chromium
  const chrDir = `${PC_USR}/lib/chromium`;
  if (fs.existsSync(chrDir)) {
    for (const name of ['chrome', 'chromium', 'chromium-browser']) {
      const p = path.join(chrDir, name);
      if (fs.existsSync(p) && !isTextWrapper(p)) return p;
    }
  }
  return manifestBin;
}

function isTextWrapper(filePath) {
  try {
    const fd = fs.openSync(filePath, 'r');
    const buf = Buffer.alloc(4);
    fs.readSync(fd, buf, 0, 4, 0);
    fs.closeSync(fd);
    return !(buf[0] === 0x7f && buf[1] === 0x45 && buf[2] === 0x4c && buf[3] === 0x46);
  } catch {
    return false;
  }
}

function buildRuntimeEnv(exePath, extra = {}) {
  const preloads = [];
  if (fs.existsSync(PROCSELF_PRELOAD)) preloads.push(PROCSELF_PRELOAD);
  if (fs.existsSync(EXEC_PRELOAD)) preloads.push(EXEC_PRELOAD);
  return {
    ...process.env,
    HOME: PC_HOME,
    TMPDIR: PC_TMP,
    TEMP: PC_TMP,
    TMP: PC_TMP,
    PREFIX: PC_USR,
    TERMUX__PREFIX: PC_USR,
    TERMUX_APP__DATA_DIR: '/data/user/0/com.vscodroid',
    TERMUX_APP__LEGACY_DATA_DIR: '/data/data/com.vscodroid',
    LD_PRELOAD: preloads.join(':'),
    LD_LIBRARY_PATH: `${PC_USR}/lib/chromium:${PC_USR}/lib:${VSCODROID_LIB}`,
    PATH: `${PC_USR}/bin:/data/user/0/com.vscodroid/files/usr/bin:/system/bin`,
    FONTCONFIG_PATH: `${PC_USR}/etc/fonts`,
    XDG_DATA_DIRS: `${PC_USR}/share`,
    XDG_CONFIG_HOME: `${PC_HOME}/.config`,
    XDG_CACHE_HOME: `${PC_HOME}/.cache`,
    SSL_CERT_FILE: `${PC_USR}/etc/tls/cert.pem`,
    CHROME_EXE_PATH: exePath,
    TERMUX_EXEC__PROC_SELF_EXE: exePath,
    VSCODROID_PROC_SELF_EXE: exePath,
    DISPLAY: VNC_DISPLAY,
    ...extra,
  };
}

function ensureConfigs() {
  fs.mkdirSync(PC_TMP, { recursive: true });
  try {
    fs.chmodSync(PC_TMP, 0o1777);
  } catch {}
  fs.mkdirSync(PROFILE_DIR, { recursive: true });
  fs.mkdirSync(path.dirname(OPENBOX_RC), { recursive: true });
  // Clean stale X locks only if Xvnc is not running
  if (!children.xvnc) {
    const dispNum = VNC_DISPLAY.replace(/^:/, '');
    for (const f of [`${PC_TMP}/.X${dispNum}-lock`, `${PC_TMP}/.X11-unix/X${dispNum}`]) {
      try {
        if (fs.existsSync(f)) fs.unlinkSync(f);
      } catch {}
    }
  }
  // Clean stale Singleton locks if Chromium is not running
  if (!children.chromium) {
    for (const f of ['SingletonLock', 'SingletonCookie', 'SingletonSocket']) {
      try {
        const p = path.join(PROFILE_DIR, f);
        if (fs.existsSync(p) || fs.lstatSync(p)) fs.unlinkSync(p);
      } catch {}
    }
  }
  if (!fs.existsSync(OPENBOX_RC)) {
    fs.writeFileSync(
      OPENBOX_RC,
      `<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <applications>
    <application class="*">
      <decor>no</decor>
      <maximized>yes</maximized>
    </application>
  </applications>
</openbox_config>
`,
      'utf8'
    );
  }
}

function checkTcpPort(port, host = '127.0.0.1', timeoutMs = 400) {
  return new Promise((resolve) => {
    const sock = net.connect({ port, host });
    const done = (ok) => {
      sock.destroy();
      resolve(ok);
    };
    sock.setTimeout(timeoutMs, () => done(false));
    sock.on('connect', () => done(true));
    sock.on('error', () => done(false));
  });
}

function httpGetJson(urlStr, method = 'GET', timeoutMs = 1500) {
  return new Promise((resolve) => {
    let url;
    try {
      url = new URL(urlStr);
    } catch {
      resolve(null);
      return;
    }
    const req = http.request(
      {
        hostname: url.hostname,
        port: url.port,
        path: url.pathname + url.search,
        method,
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          try {
            resolve({ status: res.statusCode, json: JSON.parse(text), text });
          } catch {
            resolve({ status: res.statusCode, json: null, text });
          }
        });
      }
    );
    req.on('timeout', () => {
      req.destroy();
      resolve(null);
    });
    req.on('error', () => resolve(null));
    req.end();
  });
}

async function waitFor(fn, timeoutMs = 15000, intervalMs = 200) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await fn()) return true;
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  return false;
}

function spawnLinked(binPath, args, env, logName) {
  const logPath = path.join(PC_TMP, `${logName}.log`);
  const outFd = fs.openSync(logPath, 'w');
  const child = spawn(LINKER, [binPath, ...args], {
    env,
    stdio: ['ignore', outFd, outFd],
    detached: false,
  });
  fs.closeSync(outFd);
  return child;
}

async function startBrowser({ mode = 'gui', initialUrl = 'about:blank' } = {}) {
  if (startPromise) return startPromise;
  startPromise = (async () => {
    try {
      currentMode = mode;
      ensureConfigs();
      const cdpAlive = await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/version`);
      const vncAlive = mode === 'headless' ? true : await checkTcpPort(VNC_PORT);
      if (cdpAlive?.status === 200 && vncAlive) {
        return await getHealth();
      }

      if (mode !== 'headless') {
        const xvncBin = findBinary([`${PC_USR}/bin/Xvnc`]);
        if (!xvncBin) throw new Error(`Xvnc not found in ${PC_USR}/bin`);
        if (!(await checkTcpPort(VNC_PORT))) {
          const xvncArgs = [
            VNC_DISPLAY,
            '-geometry', GEOMETRY,
            '-depth', '24',
            '-SecurityTypes', 'None',
            '-localhost',
            '-rfbport', String(VNC_PORT),
            '-AlwaysShared=1',
            '-AcceptPointerEvents=1',
            '-AcceptKeyEvents=1',
          ];
          const xkbDir = `${PC_USR}/share/X11/xkb`;
          if (fs.existsSync(xkbDir)) xvncArgs.push('-xkbdir', xkbDir);
          children.xvnc = spawnLinked(xvncBin, xvncArgs, buildRuntimeEnv(xvncBin), 'xvnc');
          children.xvnc.on('exit', () => { children.xvnc = null; });
          const ok = await waitFor(() => checkTcpPort(VNC_PORT), 10000, 150);
          if (!ok) {
            const log = fs.existsSync(`${PC_TMP}/xvnc.log`) ? fs.readFileSync(`${PC_TMP}/xvnc.log`, 'utf8') : '';
            throw new Error(`Xvnc failed to bind port ${VNC_PORT}: ${log.slice(-500)}`);
          }
        }

        const openboxBin = findBinary([`${PC_USR}/bin/openbox`]);
        if (openboxBin && !children.openbox) {
          children.openbox = spawnLinked(
            openboxBin,
            ['--config-file', OPENBOX_RC],
            buildRuntimeEnv(openboxBin),
            'openbox'
          );
          children.openbox.on('exit', () => { children.openbox = null; });
        }
      }

      if (!(await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/version`))) {
        const chromeBin = resolveChromiumBin();
        if (!chromeBin) throw new Error(`Chromium binary not found in ${PC_USR}`);
        const proxyServerFlag = await ensureProxyRelay();
        const [w, h] = GEOMETRY.split('x');
        const disableGpu = process.env.PC_BROWSER_DISABLE_GPU === '1';
        const chromeArgs = [
          '--no-sandbox',
          '--disable-setuid-sandbox',
          '--disable-dev-shm-usage',
          '--disable-gpu-sandbox',
          ...(disableGpu
            ? ['--disable-gpu', '--disable-software-rasterizer']
            : [
                '--use-gl=angle',
                '--use-angle=swiftshader-webgl',
                '--enable-unsafe-swiftshader',
                '--enable-unsafe-webgpu',
                '--ignore-gpu-blocklist',
              ]),
          `--remote-debugging-port=${CDP_PORT}`,
          '--remote-debugging-address=127.0.0.1',
          `--user-data-dir=${PROFILE_DIR}`,
          `--window-size=${w || 1280},${h || 800}`,
          '--window-position=0,0',
          '--no-first-run',
          '--no-default-browser-check',
          '--disable-background-networking',
          '--password-store=basic',
          '--enable-features=WebMCP',
          '--disable-features=AsyncDns',
        ];
        if (proxyServerFlag) {
          chromeArgs.push(`--proxy-server=${proxyServerFlag}`);
          const bypass = process.env.NO_PROXY || process.env.no_proxy || 'localhost,127.0.0.1,::1';
          chromeArgs.push(`--proxy-bypass-list=${bypass.replace(/,/g, ';')}`);
        }
        if (mode === 'headless') {
          chromeArgs.push('--headless=new');
        } else {
          chromeArgs.push('--start-maximized');
        }
        chromeArgs.push(initialUrl);

        const cleanEnv = buildRuntimeEnv(chromeBin, {
          DBUS_SESSION_BUS_ADDRESS: 'unix:path=/dev/null',
          CHROME_DEVEL_SANDBOX: '',
        });
        if (mode === 'headless') {
          delete cleanEnv.DISPLAY;
        }
        if (proxyServerFlag) {
          for (const k of ['HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy', 'ALL_PROXY', 'all_proxy']) {
            delete cleanEnv[k];
          }
        }

        children.chromium = spawnLinked(
          chromeBin,
          chromeArgs,
          cleanEnv,
          'chromium'
        );
        children.chromium.on('exit', () => { children.chromium = null; });

        const ok = await waitFor(async () => {
          const r = await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/version`);
          return r?.status === 200;
        }, 20000, 250);
        if (!ok) {
          const log = fs.existsSync(`${PC_TMP}/chromium.log`) ? fs.readFileSync(`${PC_TMP}/chromium.log`, 'utf8') : '';
          throw new Error(`Chromium failed to expose CDP :${CDP_PORT}: ${log.slice(-800)}`);
        }
      }

      return await getHealth();
    } finally {
      startPromise = null;
    }
  })();
  return startPromise;
}

async function stopBrowser() {
  for (const key of ['chromium', 'openbox', 'xvnc']) {
    const proc = children[key];
    if (proc) {
      try { proc.kill('SIGTERM'); } catch {}
      children[key] = null;
      await new Promise((r) => setTimeout(r, key === 'chromium' ? 500 : 150));
    }
  }
  return await getHealth();
}

async function getHealth() {
  const cdpInfo = await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/version`);
  const tabsRes = cdpInfo?.status === 200 ? await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/list`) : null;
  const vncUp = await checkTcpPort(VNC_PORT);
  const cdpUp = cdpInfo?.status === 200;
  const tabs = Array.isArray(tabsRes?.json) ? tabsRes.json : [];
  return {
    ok: cdpUp && (currentMode === 'headless' || vncUp),
    mode: currentMode,
    runtimeInstalled: fs.existsSync(`${PC_ROOT}/manifest.json`),
    vncUp,
    cdpUp,
    uiUrl: `http://${HTTP_HOST}:${HTTP_PORT}/`,
    cdpUrl: `http://127.0.0.1:${CDP_PORT}`,
    geometry: GEOMETRY,
    browserVersion: cdpInfo?.json?.Browser || null,
    userAgent: cdpInfo?.json?.['User-Agent'] || null,
    tabsCount: tabs.filter((t) => t.type === 'page').length,
    pids: {
      xvnc: children.xvnc?.pid || null,
      openbox: children.openbox?.pid || null,
      chromium: children.chromium?.pid || null,
    },
  };
}

async function cdpSend(tabId, method, params = {}) {
  const tabsRes = await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/list`);
  const pages = Array.isArray(tabsRes?.json) ? tabsRes.json.filter((t) => t.type === 'page') : [];
  const target = (tabId && pages.find((p) => p.id === tabId)) || pages[0];
  if (!target?.webSocketDebuggerUrl) {
    throw new Error('No active browser tab');
  }
  return await new Promise((resolve, reject) => {
    const ws = new WebSocket(target.webSocketDebuggerUrl);
    const id = 1;
    const timer = setTimeout(() => {
      try { ws.close(); } catch {}
      reject(new Error('CDP command timeout'));
    }, 6000);
    ws.on('open', () => {
      ws.send(JSON.stringify({ id, method, params }));
    });
    ws.on('message', (data) => {
      try {
        const msg = JSON.parse(String(data));
        if (msg.id === id) {
          clearTimeout(timer);
          ws.close();
          if (msg.error) reject(new Error(msg.error.message || 'CDP error'));
          else resolve(msg.result || {});
        }
      } catch {}
    });
    ws.on('error', (err) => {
      clearTimeout(timer);
      reject(err);
    });
  });
}

function readJsonBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}'));
      } catch {
        resolve({});
      }
    });
  });
}

function sendJson(res, status, data) {
  const body = JSON.stringify(data, null, 2);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

function serveStatic(res, baseDir, relPath) {
  const safeRel = path.normalize(relPath).replace(/^(\.\.(\/|\\|$))+/, '');
  const fullPath = path.join(baseDir, safeRel);
  if (!fullPath.startsWith(baseDir) || !fs.existsSync(fullPath) || fs.statSync(fullPath).isDirectory()) {
    res.writeHead(404);
    res.end('Not found');
    return;
  }
  const ext = path.extname(fullPath).toLowerCase();
  res.writeHead(200, {
    'Content-Type': MIME_TYPES[ext] || 'application/octet-stream',
    'Cache-Control': 'no-cache',
  });
  fs.createReadStream(fullPath).pipe(res);
}

const server = http.createServer(async (req, res) => {
  const urlObj = new URL(req.url || '/', `http://${HTTP_HOST}:${HTTP_PORT}`);
  const pathname = urlObj.pathname;

  try {
    if (pathname === '/' || pathname === '/index.html') {
      serveStatic(res, UI_DIR, 'index.html');
      return;
    }
    if (pathname.startsWith('/novnc/')) {
      serveStatic(res, NOVNC_DIR, pathname.slice('/novnc/'.length));
      return;
    }
    if (pathname === '/api/health') {
      sendJson(res, 200, await getHealth());
      return;
    }
    if (pathname === '/api/start' && req.method === 'POST') {
      const body = await readJsonBody(req);
      sendJson(res, 200, await startBrowser(body));
      return;
    }
    if (pathname === '/api/stop' && req.method === 'POST') {
      sendJson(res, 200, await stopBrowser());
      return;
    }
    if (pathname === '/api/shutdown' && req.method === 'POST') {
      sendJson(res, 200, await stopBrowser());
      setTimeout(() => {
        try { if (fs.existsSync(PID_FILE)) fs.unlinkSync(PID_FILE); } catch {}
        process.exit(0);
      }, 100);
      return;
    }
    if (pathname === '/api/restart' && req.method === 'POST') {
      const body = await readJsonBody(req);
      await stopBrowser();
      sendJson(res, 200, await startBrowser(body));
      return;
    }
    if (pathname === '/api/tabs') {
      const tabsRes = await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/list`);
      sendJson(res, 200, { tabs: Array.isArray(tabsRes?.json) ? tabsRes.json : [] });
      return;
    }
    if (pathname === '/api/new-tab' && req.method === 'POST') {
      const body = await readJsonBody(req);
      const targetUrl = body.url || 'https://example.com';
      const created = await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/new?${encodeURIComponent(targetUrl)}`, 'PUT');
      sendJson(res, 200, { tab: created?.json || null });
      return;
    }
    if (pathname === '/api/activate' && req.method === 'POST') {
      const body = await readJsonBody(req);
      if (body.id) {
        await httpGetJson(`http://127.0.0.1:${CDP_PORT}/json/activate/${encodeURIComponent(body.id)}`);
      }
      sendJson(res, 200, { ok: true });
      return;
    }
    if (pathname === '/api/navigate' && req.method === 'POST') {
      const body = await readJsonBody(req);
      const result = await cdpSend(body.id, 'Page.navigate', { url: body.url || 'https://example.com' });
      sendJson(res, 200, { ok: true, result });
      return;
    }
    if (pathname === '/api/eval' && req.method === 'POST') {
      const body = await readJsonBody(req);
      const result = await cdpSend(body.id, 'Runtime.evaluate', { expression: body.expression || 'null' });
      sendJson(res, 200, { ok: true, result });
      return;
    }
    if (pathname === '/api/type' && req.method === 'POST') {
      const body = await readJsonBody(req);
      const result = await cdpSend(body.id, 'Input.insertText', { text: String(body.text || '') });
      sendJson(res, 200, { ok: true, result });
      return;
    }
    res.writeHead(404);
    res.end('Not found');
  } catch (err) {
    sendJson(res, 500, { ok: false, error: err?.message || String(err) });
  }
});

const wss = new WebSocketServer({ noServer: true });
server.on('upgrade', (req, socket, head) => {
  const urlObj = new URL(req.url || '/', `http://${HTTP_HOST}:${HTTP_PORT}`);
  if (urlObj.pathname !== '/websockify') {
    socket.destroy();
    return;
  }
  wss.handleUpgrade(req, socket, head, (ws) => {
    const tcp = net.connect(VNC_PORT, '127.0.0.1');
    tcp.on('data', (chunk) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(chunk);
    });
    ws.on('message', (msg) => {
      if (!tcp.destroyed) tcp.write(Buffer.isBuffer(msg) ? msg : Buffer.from(msg));
    });
    const cleanup = () => {
      try { tcp.destroy(); } catch {}
      try { ws.close(); } catch {}
    };
    tcp.on('error', cleanup);
    tcp.on('close', cleanup);
    ws.on('error', cleanup);
    ws.on('close', cleanup);
  });
});

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, async () => {
    await stopBrowser();
    try { if (fs.existsSync(PID_FILE)) fs.unlinkSync(PID_FILE); } catch {}
    process.exit(0);
  });
}

server.on('error', (err) => {
  if (err && err.code === 'EADDRINUSE') {
    console.log(`[pc-browser] port ${HTTP_PORT} already active; exiting duplicate launcher cleanly.`);
    process.exit(0);
  }
  console.error('[pc-browser] server error:', err?.message || err);
  process.exit(1);
});

server.listen(HTTP_PORT, HTTP_HOST, async () => {
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    fs.writeFileSync(PID_FILE, String(process.pid), 'utf8');
  } catch {}
  console.log(`[pc-browser] UI/API listening at http://${HTTP_HOST}:${HTTP_PORT}/`);
  if (process.argv.includes('--autostart')) {
    try {
      const mode = process.argv.includes('--headless') ? 'headless' : 'gui';
      const status = await startBrowser({ mode });
      console.log('[pc-browser] autostart ready:', JSON.stringify(status));
    } catch (err) {
      console.error('[pc-browser] autostart error:', err?.message || err);
    }
  }
});
