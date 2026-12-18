import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import WebSocket from 'ws';
import { createSandboxDaemon } from '../src/server.ts';

function sendAndWait(ws, kind, payload, id = `req-${Math.random().toString(36).slice(2, 8)}`) {
  return new Promise((resolve, reject) => {
    const onMsg = (raw) => {
      const env = JSON.parse(raw.toString('utf8'));
      if (env.correlationId === id) {
        ws.off('message', onMsg);
        resolve(env);
      }
    };
    ws.on('message', onMsg);
    ws.once('error', reject);
    ws.send(JSON.stringify({ protocolVersion: '1.0', id, timestampMs: Date.now(), kind, payload }));
  });
}

test('sandbox-daemon authenticates, enforces path jail, runs fs + ripgrep + PTY', async () => {
  const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), 'omni-sandbox-'));
  const token = 'test-secret-token-2026';
  const daemon = createSandboxDaemon({
    host: '127.0.0.1',
    port: 0,
    workspaceRoot: tmpDir,
    bearerToken: token,
  });

  const port = await daemon.start();
  try {
    // 1. Reject invalid token
    const badWs = new WebSocket(`ws://127.0.0.1:${port}`);
    await new Promise((r) => badWs.once('open', r));
    const badResp = await sendAndWait(badWs, 'auth.hello', { deviceId: 'dev1', bearerToken: 'wrong', clientVersion: '1.0' });
    assert.equal(badResp.kind, 'auth.error');

    // 2. Authenticate cleanly
    const ws = new WebSocket(`ws://127.0.0.1:${port}`);
    await new Promise((r) => ws.once('open', r));
    const authResp = await sendAndWait(ws, 'auth.hello', { deviceId: 'dev1', bearerToken: token, clientVersion: '1.0' });
    assert.equal(authResp.kind, 'auth.ok');

    // 3. Write & read file + ripgrep search
    const writeResp = await sendAndWait(ws, 'fs.write', {
      path: 'src/Checkout.kt',
      content: 'fun computeTotal(items: List<Int>): Int = items.sum()\n',
    });
    assert.equal(writeResp.kind, 'rpc.response');

    const rgResp = await sendAndWait(ws, 'fs.search_ripgrep', { pattern: 'computeTotal' });
    assert.equal(rgResp.kind, 'rpc.response');
    assert.ok(rgResp.payload.matches.some((line) => line.includes('computeTotal')));

    // 4. Reject path traversal escape
    const escapeResp = await sendAndWait(ws, 'fs.read', { path: '../../../etc/passwd' });
    assert.equal(escapeResp.kind, 'rpc.error');
    assert.match(escapeResp.payload.message, /escapes workspace root/i);

    // 5. PTY execution streams output
    const ptyOut = [];
    ws.on('message', (raw) => {
      const env = JSON.parse(raw.toString('utf8'));
      if (env.kind === 'pty.output') ptyOut.push(env.payload.data);
    });
    const ptyResp = await sendAndWait(ws, 'pty.open', { sessionId: 'p1', command: 'sh', args: ['-c', 'echo OMNI_PTY_OK'] });
    assert.equal(ptyResp.kind, 'rpc.response');
    await new Promise((r) => setTimeout(r, 250));
    assert.ok(ptyOut.join('').includes('OMNI_PTY_OK'));

    ws.close();
  } finally {
    await daemon.stop();
    await fs.rm(tmpDir, { recursive: true, force: true });
  }
});
