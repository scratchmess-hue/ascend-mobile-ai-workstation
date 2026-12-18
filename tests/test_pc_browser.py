"""End-to-end verification for the VSCodroid PC Browser (Desktop Chromium + Xvnc + noVNC + MCP + Playwright)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.request

WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
PC_ROOT = Path("/data/data/com.vscodroid/pc")
PC_BROWSER_DIR = WORKSPACE / "tools" / "pc-browser"
EXT_DIR = Path.home() / ".vscodroid" / "extensions"
HUB_MCP = WORKSPACE / "tools" / "antigravity-mcp" / "server.mjs"
CACHE_TMP = Path("/data/user/0/com.vscodroid/cache/tmp")


def test_runtime_and_extension_installed() -> None:
    manifest_path = PC_ROOT / "manifest.json"
    assert manifest_path.is_file(), "PC Browser runtime manifest missing"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["chromiumVersion"].startswith("158.")
    assert (PC_ROOT / "usr" / "lib" / "chromium" / "chrome").is_file()
    assert (PC_ROOT / "usr" / "bin" / "Xvnc").is_file()
    assert (PC_ROOT / "usr" / "bin" / "openbox").is_file()
    assert (PC_ROOT / "usr" / "lib" / "libvscodroid-procself.so").is_file()

    assert (EXT_DIR / "local.pc-browser-1.0.0" / "package.json").is_file()
    assert (EXT_DIR / "local.pc-browser-1.0.0" / "extension.js").is_file()


def test_antigravity_hub_exposes_pc_browser_control() -> None:
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, ANTIGRAVITY_HUB_DB=str(Path(d) / "hub.db"))
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "pc_browser_control", "arguments": {"action": "status"}}},
        ]
        out = subprocess.run(
            ["node", str(HUB_MCP)],
            input="\n".join(json.dumps(m) for m in msgs) + "\n",
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
            check=True,
        ).stdout
        by_id = {r["id"]: r for r in (json.loads(line) for line in out.splitlines() if line.strip())}
        names = {t["name"] for t in by_id[2]["result"]["tools"]}
        assert "pc_browser_control" in names
        status_payload = json.loads(by_id[3]["result"]["content"][0]["text"])
        assert status_payload["runtimeInstalled"] is True


def test_browser_server_novnc_playwright_and_mcp_e2e() -> None:
    script = f"""
import http from 'node:http';
import {{ spawn }} from 'node:child_process';
import readline from 'node:readline';
import WebSocket from '{PC_BROWSER_DIR / "node_modules" / "ws" / "index.js"}';
import {{ chromium }} from '{PC_BROWSER_DIR / "playwright.mjs"}';

// Local deterministic test site
const testSite = http.createServer((req, res) => {{
  res.writeHead(200, {{ 'Content-Type': 'text/html; charset=utf-8' }});
  res.end(`<!doctype html><html><head><title>PC Browser Test Page</title></head>
  <body>
    <h1 id="hdr">Desktop Agent Ready</h1>
    <input id="q" type="text" />
    <button id="go" onclick="document.getElementById('out').textContent = 'HI:' + document.getElementById('q').value">Run</button>
    <div id="out"></div>
  </body></html>`);
}});
await new Promise((r) => testSite.listen(0, '127.0.0.1', r));
const sitePort = testSite.address().port;

const mcp = spawn(process.execPath, ['{PC_BROWSER_DIR / "mcp_entry.mjs"}'], {{
  stdio: ['pipe', 'pipe', 'pipe'],
  env: {{ ...process.env, PC_BROWSER_PORT: '8792', PC_BROWSER_CDP_PORT: '9222' }}
}});
const pending = new Map();
const rl = readline.createInterface({{ input: mcp.stdout }});
rl.on('line', (line) => {{
  try {{
    const m = JSON.parse(line);
    if (m.id && pending.has(m.id)) {{
      pending.get(m.id)(m);
      pending.delete(m.id);
    }}
  }} catch {{}}
}});
let seq = 1;
const rpc = (method, params = {{}}) => new Promise((resolve) => {{
  const id = seq++;
  pending.set(id, resolve);
  mcp.stdin.write(JSON.stringify({{ jsonrpc: '2.0', id, method, params }}) + '\\n');
}});

try {{
  const init = await rpc('initialize', {{ protocolVersion: '2025-03-26', capabilities: {{}}, clientInfo: {{ name: 'pytest', version: '1' }} }});
  if (init.result?.serverInfo?.name !== 'chrome_devtools') throw new Error('unexpected serverInfo');
  mcp.stdin.write(JSON.stringify({{ jsonrpc: '2.0', method: 'notifications/initialized' }}) + '\\n');

  const tools = await rpc('tools/list');
  const toolNames = new Set((tools.result?.tools || []).map((t) => t.name));
  for (const reqTool of ['new_page', 'navigate_page', 'take_snapshot', 'take_screenshot', 'click', 'fill', 'evaluate_script']) {{
    if (!toolNames.has(reqTool)) throw new Error('missing MCP tool ' + reqTool);
  }}

  const url = `http://127.0.0.1:${{sitePort}}/`;
  const np = await rpc('tools/call', {{ name: 'new_page', arguments: {{ url }} }});
  const npText = np.result?.content?.[0]?.text || '';
  if (!npText.includes('PC Browser Test Page')) throw new Error('new_page did not load title: ' + npText);

  // Verify noVNC Web UI HTTP 200 & zero external CDNs
  const uiHtml = await (await fetch('http://127.0.0.1:8792/')).text();
  if (!uiHtml.includes('/novnc/core/rfb.js')) throw new Error('missing noVNC import');
  if (/<(script|link)[^>]+src=["']https?:/i.test(uiHtml)) throw new Error('external CDN script found');
  const rfbResp = await fetch('http://127.0.0.1:8792/novnc/core/rfb.js');
  if (rfbResp.status !== 200) throw new Error('noVNC rfb.js status ' + rfbResp.status);

  // Verify WebSocket /websockify receives RFB handshake from Xvnc
  const rfbBanner = await new Promise((resolve, reject) => {{
    const ws = new WebSocket('ws://127.0.0.1:8792/websockify');
    const t = setTimeout(() => reject(new Error('VNC RFB timeout')), 5000);
    ws.on('message', (data) => {{
      clearTimeout(t);
      const txt = Buffer.from(data).toString('ascii');
      ws.close();
      resolve(txt);
    }});
    ws.on('error', reject);
  }});
  if (!rfbBanner.startsWith('RFB 003.')) throw new Error('bad RFB banner: ' + rfbBanner);

  // Verify Playwright connectOverCDP + DOM interaction + Desktop UA
  const browser = await chromium.connectOverCDP('http://127.0.0.1:9222');
  const ctx = browser.contexts()[0];
  const page = ctx.pages().find((p) => p.url().includes(`127.0.0.1:${{sitePort}}`)) || (await ctx.newPage());
  if (!page.url().includes(`127.0.0.1:${{sitePort}}`)) await page.goto(url);
  await page.fill('#q', 'Antigravity');
  await page.click('#go');
  const outText = await page.textContent('#out');
  if (outText !== 'HI:Antigravity') throw new Error('unexpected DOM output: ' + outText);
  const ua = await page.evaluate(() => navigator.userAgent);
  if (!ua.includes('X11; Linux') || !ua.includes('Chrome/158')) throw new Error('unexpected UA: ' + ua);
  await browser.close();

  console.log('E2E_PC_BROWSER_OK');
}} finally {{
  await fetch('http://127.0.0.1:8792/api/shutdown', {{ method: 'POST' }}).catch(() => {{}});
  mcp.kill('SIGTERM');
  testSite.close();
}}
"""
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, dir=str(CACHE_TMP)) as tf:
        tf.write(script)
        script_path = tf.name
    try:
        res = subprocess.run(["node", script_path], capture_output=True, text=True, timeout=60)
        assert res.returncode == 0, res.stdout + "\n" + res.stderr
        assert "E2E_PC_BROWSER_OK" in res.stdout, res.stdout + "\n" + res.stderr
    finally:
        Path(script_path).unlink(missing_ok=True)
        # Ensure clean state if test aborted early
        try:
            urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8792/api/shutdown", method="POST"), timeout=2)
        except Exception:
            pass
