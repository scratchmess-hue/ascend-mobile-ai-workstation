#!/usr/bin/env node
/**
 * Antigravity <-> Phone Gemini App Permanent Two-Way Bridge Server
 *
 * Single lightweight Node.js v24 HTTP + SSE + Streamable-MCP server:
 *   - Shares ~/.gemini/antigravity/mobile_hub.db (WAL SQLite) with antigravity-mobile-hub MCP
 *   - Real-time Server-Sent Events (/api/events) for permanent 2-way live flow
 *   - Auto-dispatches inbound prompts directly into Antigravity ConversationService (CreateConversation)
 *   - Mobile-first PWA UI with Android Web Share Target (/share) so sharing from the
 *     installed Google Gemini Android app lands directly in Antigravity
 *   - 1-tap "Continue in Gemini App" handoff + clipboard copy on outbound Antigravity replies
 *   - Streamable HTTP MCP endpoint (/mcp) for Android Antigravity Omni & external MCP clients
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { MobileHubStore } from '../antigravity-mcp/store.mjs';

const HOME = process.env.HOME || os.homedir() || '/tmp';
const WORKSPACE = process.env.WORKSPACE || '/data/user/0/com.vscodroid/files/projects';
const DAEMON_DIR = path.join(HOME, '.gemini', 'antigravity', 'daemon');
const HOST = process.env.ANTIGRAVITY_BRIDGE_HOST || '127.0.0.1';
const PORT = Number(process.env.ANTIGRAVITY_BRIDGE_PORT || 8790);

function getLatestAntigravityHub() {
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
    for (const item of files) {
      try {
        const d = JSON.parse(fs.readFileSync(item.full, 'utf8'));
        if (d && d.httpPort && d.csrfToken) return d;
      } catch {}
    }
  } catch {}
  return null;
}

function dispatchToAntigravityConversation({ title, promptText, model = 'flash' }) {
  return new Promise((resolve) => {
    const hub = getLatestAntigravityHub();
    if (!hub) {
      resolve({ ok: false, error: 'Antigravity hub not found' });
      return;
    }
    const body = JSON.stringify({
      title: (title || promptText).slice(0, 64),
      model,
      tags: ['gemini-bridge'],
      prompt: [{ text: promptText }],
    });
    const req = http.request(
      {
        host: '127.0.0.1',
        port: hub.httpPort,
        path: '/product.v1.ConversationService/CreateConversation',
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Connect-Protocol-Version': '1',
          'x-antigravity-csrf-token': hub.csrfToken,
          'Content-Length': Buffer.byteLength(body),
        },
        timeout: 8000,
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
          resolve({
            ok: res.statusCode >= 200 && res.statusCode < 300,
            status: res.statusCode,
            conversationId: json?.conversation?.id || null,
            response: json || text,
          });
        });
      }
    );
    req.on('timeout', () => {
      req.destroy();
      resolve({ ok: false, error: 'Antigravity hub timeout' });
    });
    req.on('error', (err) => {
      resolve({ ok: false, error: err?.message || 'Antigravity hub unreachable' });
    });
    req.write(body);
    req.end();
  });
}

function readBody(req, maxBytes = 512 * 1024) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (c) => {
      total += c.length;
      if (total > maxBytes) {
        req.destroy();
        reject(new Error('Payload too large'));
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

function sendJson(res, status, data) {
  const payload = JSON.stringify(data);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(payload);
}

const MANIFEST_JSON = JSON.stringify(
  {
    name: 'Antigravity Gemini Bridge',
    short_name: 'AG Bridge',
    start_url: '/',
    display: 'standalone',
    background_color: '#0b0f17',
    theme_color: '#0b0f17',
    description: 'Permanent 2-way bridge between the installed Google Gemini phone app and Antigravity.',
    share_target: {
      action: '/share',
      method: 'GET',
      params: {
        title: 'title',
        text: 'text',
        url: 'url',
      },
    },
  },
  null,
  2
);

const UI_HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover" />
<meta name="theme-color" content="#0b0f17" />
<link rel="manifest" href="/manifest.webmanifest" />
<title>Antigravity ⇄ Gemini Bridge</title>
<style>
  :root { --bg:#0b0f17; --card:#131a27; --border:#233047; --text:#eef3ff; --muted:#93a4c3; --accent:#4f8cff; --green:#22c55e; --amber:#f59e0b; }
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
  body { margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); display:flex; flex-direction:column; min-height:100dvh; }
  header { position:sticky; top:0; z-index:10; background:rgba(11,15,23,.94); backdrop-filter:blur(10px); border-bottom:1px solid var(--border); padding:12px 14px; display:flex; align-items:center; justify-content:space-between; gap:8px; }
  header h1 { margin:0; font-size:16px; font-weight:700; letter-spacing:.2px; }
  .pill { font-size:11px; padding:4px 8px; border-radius:999px; background:#172235; color:var(--muted); border:1px solid var(--border); display:inline-flex; align-items:center; gap:5px; }
  .dot { width:7px; height:7px; border-radius:50%; background:var(--amber); }
  .dot.ok { background:var(--green); }
  main { flex:1; padding:12px 14px 110px; display:flex; flex-direction:column; gap:10px; max-width:760px; width:100%; margin:0 auto; }
  .bar { display:flex; gap:8px; flex-wrap:wrap; }
  .btn { border:1px solid var(--border); background:var(--card); color:var(--text); border-radius:10px; padding:8px 12px; font-size:13px; font-weight:600; cursor:pointer; text-decoration:none; display:inline-flex; align-items:center; gap:6px; }
  .btn.primary { background:var(--accent); border-color:var(--accent); color:#fff; }
  .msg { background:var(--card); border:1px solid var(--border); border-radius:14px; padding:11px 13px; display:flex; flex-direction:column; gap:6px; }
  .msg.inbound { border-left:3px solid var(--green); }
  .msg.outbound { border-left:3px solid var(--accent); }
  .meta { font-size:11px; color:var(--muted); display:flex; justify-content:space-between; gap:8px; }
  .content { white-space:pre-wrap; word-break:break-word; font-size:14px; line-height:1.45; }
  .actions { display:flex; gap:6px; flex-wrap:wrap; margin-top:2px; }
  .mini { font-size:11px; padding:5px 9px; border-radius:8px; background:#1a2438; border:1px solid var(--border); color:var(--text); cursor:pointer; }
  footer { position:fixed; left:0; right:0; bottom:0; background:rgba(11,15,23,.97); border-top:1px solid var(--border); padding:10px 12px calc(10px + env(safe-area-inset-bottom)); }
  .composer { max-width:760px; margin:0 auto; display:flex; flex-direction:column; gap:8px; }
  .row { display:flex; gap:8px; align-items:flex-end; }
  textarea { flex:1; resize:none; min-height:44px; max-height:130px; background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:12px; padding:10px 12px; font:inherit; font-size:14px; }
  .opts { display:flex; align-items:center; justify-content:space-between; font-size:12px; color:var(--muted); gap:10px; }
  label { display:inline-flex; align-items:center; gap:6px; }
  .empty { text-align:center; color:var(--muted); padding:32px 16px; font-size:13px; }
</style>
</head>
<body>
<header>
  <h1>Antigravity ⇄ Gemini Bridge</h1>
  <span class="pill"><span id="sseDot" class="dot"></span><span id="statusText">Connecting…</span></span>
</header>
<main>
  <div class="bar">
    <a class="btn" href="https://gemini.google.com/app" target="_blank" rel="noopener">Open Gemini App</a>
    <button class="btn" id="pasteBtn" type="button">Paste from Gemini</button>
    <button class="btn" id="refreshBtn" type="button">Sync</button>
  </div>
  <div id="timeline"></div>
</main>
<footer>
  <div class="composer">
    <div class="row">
      <textarea id="input" rows="1" placeholder="Send from Phone Gemini App → Antigravity…"></textarea>
      <button class="btn primary" id="sendBtn" type="button">Send</button>
    </div>
    <div class="opts">
      <label><input type="checkbox" id="autoDispatch" checked /> Auto-run in Antigravity</label>
      <span id="hubBadge">Hub: checking…</span>
    </div>
  </div>
</footer>
<script>
const timeline = document.getElementById('timeline');
const input = document.getElementById('input');
const sseDot = document.getElementById('sseDot');
const statusText = document.getElementById('statusText');
const hubBadge = document.getElementById('hubBadge');
const autoDispatch = document.getElementById('autoDispatch');
let messages = [];

function esc(s) {
  return String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

function render() {
  if (!messages.length) {
    timeline.innerHTML = '<div class="empty">No bridge messages yet.<br/>Share text from the Gemini app or type below to send directly to Antigravity.</div>';
    return;
  }
  timeline.innerHTML = messages.map(m => {
    const dirLabel = m.direction === 'inbound' ? 'Phone / Gemini → Antigravity' : 'Antigravity → Phone Gemini';
    const time = m.createdAt ? new Date(m.createdAt).toLocaleTimeString() : '';
    const extraBtn = m.direction === 'outbound'
      ? '<button class="mini" onclick="handoffToGemini(' + m.id + ')">Copy & Open Gemini App</button>'
      : '';
    return '<div class="msg ' + m.direction + '">'
      + '<div class="meta"><span>' + esc(dirLabel) + ' · ' + esc(m.source) + '</span><span>' + esc(time) + '</span></div>'
      + '<div class="content">' + esc(m.content) + '</div>'
      + '<div class="actions"><button class="mini" onclick="copyMsg(' + m.id + ')">Copy</button>' + extraBtn + '</div>'
      + '</div>';
  }).join('');
}

window.copyMsg = async (id) => {
  const m = messages.find(x => x.id === id);
  if (!m) return;
  try { await navigator.clipboard.writeText(m.content); } catch {}
};

window.handoffToGemini = async (id) => {
  await window.copyMsg(id);
  window.open('https://gemini.google.com/app', '_blank', 'noopener');
};

async function loadAll() {
  const [hRes, mRes] = await Promise.all([fetch('/api/health'), fetch('/api/messages?limit=60')]);
  if (hRes.ok) {
    const h = await hRes.json();
    hubBadge.textContent = h.antigravityHubOnline ? ('Hub: :' + h.antigravityHubPort) : 'Hub: standby';
  }
  if (mRes.ok) {
    const data = await mRes.json();
    messages = data.messages || [];
    render();
  }
}

async function sendInbound() {
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  const res = await fetch('/api/inbound', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      source: 'gemini-phone-pwa',
      sender: 'phone-gemini',
      content: text,
      autoDispatch: autoDispatch.checked,
    }),
  });
  if (res.ok) await loadAll();
}

document.getElementById('sendBtn').onclick = sendInbound;
document.getElementById('refreshBtn').onclick = loadAll;
document.getElementById('pasteBtn').onclick = async () => {
  try {
    const clip = await navigator.clipboard.readText();
    if (clip) input.value = clip;
  } catch {}
};
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) sendInbound();
});

function connectSSE() {
  const es = new EventSource('/api/events');
  es.onopen = () => { sseDot.classList.add('ok'); statusText.textContent = 'Live 2-Way'; };
  es.onmessage = () => loadAll();
  es.onerror = () => { sseDot.classList.remove('ok'); statusText.textContent = 'Reconnecting…'; };
}

loadAll();
connectSSE();
</script>
</body>
</html>`;

export function createBridgeServer({ dbPath, host = HOST, port = PORT } = {}) {
  const store = new MobileHubStore(dbPath);
  let apiToken = store.getKV('bridge_api_token', null);
  if (!apiToken) {
    apiToken = crypto.randomBytes(24).toString('hex');
    store.setKV('bridge_api_token', apiToken);
  }

  const sseClients = new Set();

  function broadcastEvent(eventName, payload) {
    const frame = `event: ${eventName}\ndata: ${JSON.stringify(payload)}\n\n`;
    for (const res of sseClients) {
      try {
        res.write(frame);
      } catch {
        sseClients.delete(res);
      }
    }
  }

  // Keep SSE connections permanently alive across mobile proxies/sleep
  const sseHeartbeat = setInterval(() => {
    for (const res of sseClients) {
      try {
        res.write(': ping\n\n');
      } catch {
        sseClients.delete(res);
      }
    }
  }, 25000);
  if (typeof sseHeartbeat.unref === 'function') sseHeartbeat.unref();

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || '/', `http://${req.headers.host || '127.0.0.1'}`);
    const pathname = url.pathname;

    try {
      if (req.method === 'GET' && pathname === '/') {
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(UI_HTML);
        return;
      }

      if (req.method === 'GET' && pathname === '/manifest.webmanifest') {
        res.writeHead(200, { 'Content-Type': 'application/manifest+json; charset=utf-8' });
        res.end(MANIFEST_JSON);
        return;
      }

      // Android Web Share Target endpoint: Share from Gemini App -> AG Bridge PWA
      if (req.method === 'GET' && pathname === '/share') {
        const parts = [
          url.searchParams.get('title'),
          url.searchParams.get('text'),
          url.searchParams.get('url'),
        ]
          .map((x) => (x || '').trim())
          .filter(Boolean);
        if (parts.length > 0) {
          const content = parts.join('\n\n');
          const msg = store.addBridgeMessage({
            direction: 'inbound',
            source: 'android-share-target',
            sender: 'gemini-app',
            content,
            status: 'unread',
          });
          broadcastEvent('message', msg);
        }
        res.writeHead(302, { Location: '/' });
        res.end();
        return;
      }

      if (req.method === 'GET' && pathname === '/api/health') {
        const hub = getLatestAntigravityHub();
        sendJson(res, 200, {
          status: 'ok',
          service: 'antigravity-gemini-bridge',
          version: '1.0.0',
          port: server.address()?.port || port,
          sseClients: sseClients.size,
          counts: store.getBridgeCounts(),
          antigravityHubOnline: Boolean(hub),
          antigravityHubPort: hub?.httpPort || null,
        });
        return;
      }

      if (req.method === 'GET' && pathname === '/api/events') {
        res.writeHead(200, {
          'Content-Type': 'text/event-stream',
          'Cache-Control': 'no-cache, no-transform',
          Connection: 'keep-alive',
        });
        res.write(`event: connected\ndata: ${JSON.stringify({ ok: true, ts: new Date().toISOString() })}\n\n`);
        sseClients.add(res);
        req.on('close', () => sseClients.delete(res));
        return;
      }

      if (req.method === 'GET' && pathname === '/api/messages') {
        const direction = url.searchParams.get('direction') || 'all';
        const status = url.searchParams.get('status') || 'all';
        const limit = Number(url.searchParams.get('limit') || 40);
        const sinceId = Number(url.searchParams.get('sinceId') || 0);
        sendJson(res, 200, {
          counts: store.getBridgeCounts(),
          messages: store.listBridgeMessages({ direction, status, limit, sinceId }),
        });
        return;
      }

      if (req.method === 'POST' && pathname === '/api/inbound') {
        const raw = await readBody(req);
        const body = raw ? JSON.parse(raw) : {};
        const content = String(body.content || body.text || '').trim();
        if (!content) {
          sendJson(res, 400, { error: 'content is required' });
          return;
        }
        let dispatchResult = null;
        if (body.autoDispatch === true) {
          dispatchResult = await dispatchToAntigravityConversation({
            title: body.title || `Gemini Bridge: ${content.slice(0, 42)}`,
            promptText: `[Inbound from Phone Gemini Bridge (${body.source || 'gemini-app'})]\n\n${content}`,
            model: body.model || 'flash',
          });
        }
        const msg = store.addBridgeMessage({
          direction: 'inbound',
          source: body.source || 'gemini-app',
          sender: body.sender || 'gemini-app',
          content,
          metadata: {
            ...(body.metadata || {}),
            dispatched: Boolean(dispatchResult?.ok),
            dispatchError: dispatchResult && !dispatchResult.ok ? dispatchResult.error : undefined,
          },
          status: dispatchResult?.ok ? 'dispatched' : 'unread',
          conversationId: dispatchResult?.conversationId || body.conversationId || null,
        });
        broadcastEvent('message', msg);
        sendJson(res, 201, { message: msg, dispatch: dispatchResult });
        return;
      }

      if (req.method === 'POST' && pathname === '/api/outbound') {
        const raw = await readBody(req);
        const body = raw ? JSON.parse(raw) : {};
        const content = String(body.content || '').trim();
        if (!content) {
          sendJson(res, 400, { error: 'content is required' });
          return;
        }
        const msg = store.addBridgeMessage({
          direction: 'outbound',
          source: body.source || 'antigravity',
          sender: body.sender || 'antigravity',
          content,
          metadata: body.metadata || {},
          status: 'sent',
          conversationId: body.conversationId || null,
        });
        broadcastEvent('message', msg);
        sendJson(res, 201, { message: msg });
        return;
      }

      if (req.method === 'POST' && pathname === '/api/notify') {
        const raw = await readBody(req);
        const body = raw ? JSON.parse(raw) : {};
        broadcastEvent(body.event || 'message', body.message || body);
        sendJson(res, 200, { ok: true, clients: sseClients.size });
        return;
      }

      // Streamable HTTP MCP endpoint for Android Antigravity Omni / external MCP clients
      if (req.method === 'POST' && pathname === '/mcp') {
        const authHeader = req.headers.authorization || '';
        const provided = authHeader.startsWith('Bearer ') ? authHeader.slice(7).trim() : '';
        if (provided !== apiToken) {
          sendJson(res, 401, { jsonrpc: '2.0', id: null, error: { code: -32001, message: 'Unauthorized: Bearer token required' } });
          return;
        }
        const raw = await readBody(req);
        const rpc = raw ? JSON.parse(raw) : {};
        const { id = null, method, params = {} } = rpc;

        if (method === 'initialize') {
          sendJson(res, 200, {
            jsonrpc: '2.0',
            id,
            result: {
              protocolVersion: params.protocolVersion || '2025-03-26',
              capabilities: { tools: { listChanged: false } },
              serverInfo: { name: 'antigravity-gemini-bridge-mcp', version: '1.0.0' },
            },
          });
          return;
        }
        if (method === 'tools/list') {
          sendJson(res, 200, {
            jsonrpc: '2.0',
            id,
            result: {
              tools: [
                {
                  name: 'send_to_antigravity',
                  description: 'Deliver an inbound message from Phone Gemini / Omni directly into Antigravity.',
                  inputSchema: {
                    type: 'object',
                    properties: {
                      content: { type: 'string' },
                      autoDispatch: { type: 'boolean' },
                    },
                    required: ['content'],
                  },
                },
                {
                  name: 'list_bridge_messages',
                  description: 'Read the 2-way Antigravity <-> Phone Gemini timeline.',
                  inputSchema: {
                    type: 'object',
                    properties: { limit: { type: 'number' } },
                  },
                },
              ],
            },
          });
          return;
        }
        if (method === 'tools/call') {
          if (params.name === 'send_to_antigravity') {
            const content = String(params.arguments?.content || '').trim();
            if (!content) {
              sendJson(res, 200, {
                jsonrpc: '2.0',
                id,
                result: { content: [{ type: 'text', text: 'content is required' }], isError: true },
              });
              return;
            }
            const dispatch = params.arguments?.autoDispatch
              ? await dispatchToAntigravityConversation({ promptText: content })
              : null;
            const msg = store.addBridgeMessage({
              direction: 'inbound',
              source: 'streamable-mcp',
              sender: 'omni-client',
              content,
              status: dispatch?.ok ? 'dispatched' : 'unread',
              conversationId: dispatch?.conversationId || null,
            });
            broadcastEvent('message', msg);
            sendJson(res, 200, {
              jsonrpc: '2.0',
              id,
              result: { content: [{ type: 'text', text: JSON.stringify({ message: msg, dispatch }) }], isError: false },
            });
            return;
          }
          if (params.name === 'list_bridge_messages') {
            const list = store.listBridgeMessages({ limit: params.arguments?.limit || 25 });
            sendJson(res, 200, {
              jsonrpc: '2.0',
              id,
              result: { content: [{ type: 'text', text: JSON.stringify(list) }], isError: false },
            });
            return;
          }
          sendJson(res, 200, {
            jsonrpc: '2.0',
            id,
            result: { content: [{ type: 'text', text: `Unknown tool: ${params.name}` }], isError: true },
          });
          return;
        }
        sendJson(res, 200, { jsonrpc: '2.0', id, error: { code: -32601, message: `Method not found: ${method}` } });
        return;
      }

      sendJson(res, 404, { error: 'Not found' });
    } catch (err) {
      sendJson(res, 500, { error: err?.message || 'Internal error' });
    }
  });

  function closeAll() {
    clearInterval(sseHeartbeat);
    for (const client of sseClients) {
      try { client.end(); } catch {}
    }
    sseClients.clear();
    return new Promise((resolve) => {
      server.close(() => {
        try { store.close(); } catch {}
        resolve();
      });
    });
  }

  return {
    server,
    store,
    apiToken,
    listen: () =>
      new Promise((resolve, reject) => {
        server.once('error', reject);
        server.listen(port, host, () => {
          server.removeListener('error', reject);
          resolve(server.address());
        });
      }),
    closeAll,
  };
}

function realOrResolve(p) {
  try {
    return fs.realpathSync(p);
  } catch {
    return path.resolve(p);
  }
}
const isMain = Boolean(process.argv[1]) && realOrResolve(process.argv[1]) === realOrResolve(new URL(import.meta.url).pathname);
if (isMain) {
  const bridge = createBridgeServer();
  bridge
    .listen()
    .then((addr) => {
      console.log(`[antigravity-gemini-bridge] listening on http://${addr.address}:${addr.port}`);
      console.log(`[antigravity-gemini-bridge] Streamable MCP endpoint: http://${addr.address}:${addr.port}/mcp`);
    })
    .catch((err) => {
      console.error(`[antigravity-gemini-bridge] startup failed: ${err.message}`);
      process.exit(1);
    });

  process.on('SIGINT', async () => {
    await bridge.closeAll();
    process.exit(0);
  });
  process.on('SIGTERM', async () => {
    await bridge.closeAll();
    process.exit(0);
  });
}
