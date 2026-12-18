import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import fssync from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { WebSocketServer, type WebSocket } from 'ws';

export interface SandboxEnvelope {
  protocolVersion: '1.0';
  id: string;
  correlationId?: string;
  timestampMs: number;
  kind: string;
  payload?: Record<string, unknown>;
}

export interface DaemonConfig {
  host: string;
  port: number;
  workspaceRoot: string;
  bearerToken: string;
  tlsCertPath?: string;
  tlsKeyPath?: string;
  tlsCaPath?: string;
}

interface ActivePty {
  sessionId: string;
  proc: ChildProcessWithoutNullStreams;
}

interface ActiveBrowser {
  sessionId: string;
  browser: { close: () => Promise<void> };
  page: {
    goto: (url: string) => Promise<unknown>;
    mouse: { click: (x: number, y: number) => Promise<void>; wheel: (dx: number, dy: number) => Promise<void> };
    keyboard: { type: (text: string) => Promise<void>; press: (key: string) => Promise<void> };
    screenshot: (opts: { type: 'jpeg'; quality: number }) => Promise<Buffer>;
    title: () => Promise<string>;
    url: () => string;
  };
  seq: number;
  cursorX: number;
  cursorY: number;
}

function timingSafeTokenEquals(a: string, b: string): boolean {
  const ab = Buffer.from(a, 'utf8');
  const bb = Buffer.from(b, 'utf8');
  if (ab.length !== bb.length) return false;
  return crypto.timingSafeEqual(ab, bb);
}

export function safeResolve(workspaceRoot: string, relOrAbs: string): string {
  const root = path.resolve(workspaceRoot);
  const candidate = path.resolve(root, relOrAbs || '.');
  if (candidate !== root && !candidate.startsWith(root + path.sep)) {
    throw new Error(`Path escapes workspace root: ${relOrAbs}`);
  }
  return candidate;
}

function runProcess(
  command: string,
  args: string[],
  cwd: string,
  timeoutMs = 30_000
): Promise<{ exitCode: number; stdout: string; stderr: string }> {
  return new Promise((resolve) => {
    const child = spawn(command, args, { cwd, env: process.env });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
    }, timeoutMs);

    child.stdout.on('data', (chunk) => {
      stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk.toString('utf8');
    });
    child.on('error', (err) => {
      clearTimeout(timer);
      resolve({ exitCode: -1, stdout, stderr: err.message });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ exitCode: code ?? -1, stdout, stderr });
    });
  });
}

function makeEnvelope(kind: string, payload: Record<string, unknown>, correlationId?: string): SandboxEnvelope {
  return {
    protocolVersion: '1.0',
    id: `srv-${crypto.randomUUID().slice(0, 8)}`,
    correlationId,
    timestampMs: Date.now(),
    kind,
    payload,
  };
}

export function createSandboxDaemon(config: DaemonConfig) {
  const server =
    config.tlsCertPath && config.tlsKeyPath
      ? https.createServer({
          cert: fssync.readFileSync(config.tlsCertPath),
          key: fssync.readFileSync(config.tlsKeyPath),
          ca: config.tlsCaPath ? fssync.readFileSync(config.tlsCaPath) : undefined,
          requestCert: Boolean(config.tlsCaPath),
          rejectUnauthorized: Boolean(config.tlsCaPath),
        })
      : http.createServer((_req, res) => {
          res.writeHead(200, { 'content-type': 'application/json' });
          res.end(JSON.stringify({ status: 'ok', service: 'antigravity-omni-sandbox-daemon', protocolVersion: '1.0' }));
        });

  const wss = new WebSocketServer({ server });

  wss.on('connection', (ws: WebSocket) => {
    let authenticated = false;
    const ptys = new Map<string, ActivePty>();
    const browsers = new Map<string, ActiveBrowser>();
    const mcpProcesses = new Map<string, ChildProcessWithoutNullStreams>();

    const send = (env: SandboxEnvelope) => {
      if (ws.readyState === ws.OPEN) {
        ws.send(JSON.stringify(env));
      }
    };

    const replyOk = (reqId: string, payload: Record<string, unknown>) =>
      send(makeEnvelope('rpc.response', payload, reqId));

    const replyErr = (reqId: string, message: string) =>
      send(makeEnvelope('rpc.error', { message }, reqId));

    ws.on('close', async () => {
      for (const p of ptys.values()) {
        p.proc.kill('SIGTERM');
      }
      ptys.clear();
      for (const b of browsers.values()) {
        await b.browser.close().catch(() => undefined);
      }
      browsers.clear();
      for (const m of mcpProcesses.values()) {
        m.kill('SIGTERM');
      }
      mcpProcesses.clear();
    });

    ws.on('message', async (raw) => {
      let msg: SandboxEnvelope;
      try {
        msg = JSON.parse(raw.toString('utf8')) as SandboxEnvelope;
      } catch {
        replyErr('parse', 'Malformed JSON envelope');
        return;
      }

      const payload = (msg.payload ?? {}) as Record<string, unknown>;

      if (msg.kind === 'heartbeat.ping') {
        send(makeEnvelope('heartbeat.pong', { serverTimeMs: Date.now() }, msg.id));
        return;
      }

      if (msg.kind === 'auth.hello') {
        const token = String(payload.bearerToken ?? '');
        if (!timingSafeTokenEquals(token, config.bearerToken)) {
          send(makeEnvelope('auth.error', { message: 'Invalid sandbox bearer token' }, msg.id));
          ws.close(4001, 'Unauthorized');
          return;
        }
        authenticated = true;
        send(
          makeEnvelope(
            'auth.ok',
            {
              workspaceRoot: path.resolve(config.workspaceRoot),
              capabilities: ['pty', 'fs', 'ripgrep', 'git', 'playwright', 'apk_build', 'mcp_stdio'],
            },
            msg.id
          )
        );
        return;
      }

      if (!authenticated) {
        send(makeEnvelope('auth.error', { message: 'Authenticate with auth.hello first' }, msg.id));
        return;
      }

      try {
        switch (msg.kind) {
          case 'fs.read': {
            const target = safeResolve(config.workspaceRoot, String(payload.path ?? ''));
            const content = await fs.readFile(target, 'utf8');
            replyOk(msg.id, { path: payload.path, content });
            break;
          }

          case 'fs.write': {
            const target = safeResolve(config.workspaceRoot, String(payload.path ?? ''));
            await fs.mkdir(path.dirname(target), { recursive: true });
            const content = String(payload.content ?? '');
            await fs.writeFile(target, content, 'utf8');
            replyOk(msg.id, { path: payload.path, bytesWritten: Buffer.byteLength(content, 'utf8') });
            break;
          }

          case 'fs.list': {
            const dir = safeResolve(config.workspaceRoot, String(payload.path ?? '.'));
            const entries = await fs.readdir(dir, { withFileTypes: true });
            replyOk(msg.id, {
              entries: entries.map((e) => ({ name: e.name, isDir: e.isDirectory() })),
            });
            break;
          }

          case 'fs.search_ripgrep': {
            const pattern = String(payload.pattern ?? '');
            const searchPath = safeResolve(config.workspaceRoot, String(payload.path ?? '.'));
            const maxResults = Number(payload.maxResults ?? 100);
            const args = ['--line-number', '--no-heading', '--max-count', String(maxResults)];
            if (!payload.caseSensitive) args.push('-i');
            if (payload.glob) args.push('--glob', String(payload.glob));
            args.push(pattern, searchPath);
            const res = await runProcess('rg', args, config.workspaceRoot, 15_000);
            const lines = res.stdout.split('\n').filter(Boolean).slice(0, maxResults);
            replyOk(msg.id, { matches: lines, exitCode: res.exitCode });
            break;
          }

          case 'git.status': {
            const res = await runProcess('git', ['status', '--short', '--branch'], config.workspaceRoot);
            replyOk(msg.id, res);
            break;
          }

          case 'git.diff': {
            const args = ['diff'];
            if (payload.staged) args.push('--cached');
            const res = await runProcess('git', args, config.workspaceRoot);
            replyOk(msg.id, res);
            break;
          }

          case 'git.checkpoint': {
            const label = String(payload.label ?? `omni-cp-${Date.now()}`);
            const stash = await runProcess('git', ['stash', 'create', label], config.workspaceRoot);
            const head = await runProcess('git', ['rev-parse', 'HEAD'], config.workspaceRoot);
            const ref = stash.stdout.trim() || head.stdout.trim();
            replyOk(msg.id, { checkpointRef: ref, label });
            break;
          }

          case 'git.rollback': {
            const ref = String(payload.ref ?? 'HEAD');
            const res = await runProcess('git', ['reset', '--hard', ref], config.workspaceRoot);
            replyOk(msg.id, res);
            break;
          }

          case 'git.commit': {
            const message = String(payload.message ?? 'Antigravity Omni commit');
            await runProcess('git', ['add', '-A'], config.workspaceRoot);
            const res = await runProcess('git', ['commit', '-m', message], config.workspaceRoot);
            replyOk(msg.id, res);
            break;
          }

          case 'pty.open': {
            const sessionId = String(payload.sessionId ?? `pty-${crypto.randomUUID().slice(0, 6)}`);
            const cwd = safeResolve(config.workspaceRoot, String(payload.cwd ?? '.'));
            const cmd = String(payload.command ?? (process.platform === 'win32' ? 'cmd.exe' : 'sh'));
            const args = Array.isArray(payload.args) ? payload.args.map(String) : [];
            const proc = spawn(cmd, args, { cwd, env: process.env });
            ptys.set(sessionId, { sessionId, proc });

            proc.stdout.on('data', (d) =>
              send(makeEnvelope('pty.output', { sessionId, stream: 'stdout', data: d.toString('utf8') }))
            );
            proc.stderr.on('data', (d) =>
              send(makeEnvelope('pty.output', { sessionId, stream: 'stderr', data: d.toString('utf8') }))
            );
            proc.on('close', (code) => {
              ptys.delete(sessionId);
              send(makeEnvelope('pty.exit', { sessionId, exitCode: code ?? 0 }));
            });
            replyOk(msg.id, { sessionId, started: true });
            break;
          }

          case 'pty.input': {
            const sessionId = String(payload.sessionId ?? '');
            const active = ptys.get(sessionId);
            if (!active) {
              replyErr(msg.id, `Unknown PTY session: ${sessionId}`);
              break;
            }
            active.proc.stdin.write(String(payload.data ?? ''));
            replyOk(msg.id, { sessionId, written: true });
            break;
          }

          case 'browser.start': {
            const sessionId = String(payload.sessionId ?? `br-${crypto.randomUUID().slice(0, 6)}`);
            const startUrl = String(payload.url ?? 'about:blank');
            try {
              const pw = (await import('playwright' as string)) as {
                chromium: { launch: (o: { headless: boolean }) => Promise<{ newPage: (v: { viewport: { width: number; height: number } }) => Promise<ActiveBrowser['page']>; close: () => Promise<void> }> };
              };
              const browser = await pw.chromium.launch({ headless: true });
              const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
              await page.goto(startUrl);
              const holder: ActiveBrowser = { sessionId, browser, page, seq: 0, cursorX: 640, cursorY: 400 };
              browsers.set(sessionId, holder);
              const jpeg = await page.screenshot({ type: 'jpeg', quality: 72 });
              send(
                makeEnvelope('browser.frame', {
                  sessionId,
                  seq: ++holder.seq,
                  url: page.url(),
                  title: await page.title(),
                  width: 1280,
                  height: 800,
                  cursorX: holder.cursorX,
                  cursorY: holder.cursorY,
                  mimeType: 'image/jpeg',
                  dataBase64: jpeg.toString('base64'),
                })
              );
              replyOk(msg.id, { sessionId, url: page.url() });
            } catch (err) {
              replyErr(msg.id, `Playwright unavailable in host environment: ${(err as Error).message}`);
            }
            break;
          }

          case 'browser.action': {
            const sessionId = String(payload.sessionId ?? '');
            const holder = browsers.get(sessionId);
            if (!holder) {
              replyErr(msg.id, `Browser session not found: ${sessionId}`);
              break;
            }
            const action = String(payload.action ?? '');
            if (action === 'navigate') await holder.page.goto(String(payload.url ?? 'about:blank'));
            else if (action === 'click') {
              holder.cursorX = Number(payload.x ?? 0);
              holder.cursorY = Number(payload.y ?? 0);
              await holder.page.mouse.click(holder.cursorX, holder.cursorY);
            } else if (action === 'type') {
              await holder.page.keyboard.type(String(payload.text ?? ''));
            } else if (action === 'scroll') {
              await holder.page.mouse.wheel(0, Number(payload.deltaY ?? 300));
            }
            const jpeg = await holder.page.screenshot({ type: 'jpeg', quality: 72 });
            send(
              makeEnvelope('browser.frame', {
                sessionId,
                seq: ++holder.seq,
                url: holder.page.url(),
                title: await holder.page.title(),
                width: 1280,
                height: 800,
                cursorX: holder.cursorX,
                cursorY: holder.cursorY,
                mimeType: 'image/jpeg',
                dataBase64: jpeg.toString('base64'),
              })
            );
            replyOk(msg.id, { sessionId, seq: holder.seq });
            break;
          }

          case 'browser.stop': {
            const sessionId = String(payload.sessionId ?? '');
            const holder = browsers.get(sessionId);
            if (holder) {
              await holder.browser.close().catch(() => undefined);
              browsers.delete(sessionId);
            }
            replyOk(msg.id, { sessionId, stopped: true });
            break;
          }

          case 'apk.build': {
            const projectPath = safeResolve(config.workspaceRoot, String(payload.projectPath ?? '.'));
            const gradleTask = String(payload.gradleTask ?? ':app:assembleDebug');
            const chunkSize = Math.min(Math.max(Number(payload.chunkSizeBytes ?? 262_144), 16_384), 1_048_576);
            const buildId = `apk-${crypto.randomUUID().slice(0, 8)}`;

            send(makeEnvelope('apk.progress', { buildId, stage: 'compiling', task: gradleTask }, msg.id));
            const gradlew = path.join(projectPath, process.platform === 'win32' ? 'gradlew.bat' : 'gradlew');
            const buildRes = fssync.existsSync(gradlew)
              ? await runProcess(gradlew, [gradleTask, '--no-daemon'], projectPath, 300_000)
              : { exitCode: -1, stdout: '', stderr: `Gradle wrapper not found at ${gradlew}` };

            if (buildRes.exitCode !== 0) {
              replyErr(msg.id, `Gradle build failed (${buildRes.exitCode}): ${buildRes.stderr.slice(-800)}`);
              break;
            }

            const apkCandidate = String(
              payload.outputApkPath ?? path.join(projectPath, 'app/build/outputs/apk/debug/app-debug.apk')
            );
            const apkBytes = await fs.readFile(apkCandidate);
            const sha256 = crypto.createHash('sha256').update(apkBytes).digest('hex');
            const totalChunks = Math.ceil(apkBytes.length / chunkSize);

            for (let i = 0; i < totalChunks; i++) {
              const slice = apkBytes.subarray(i * chunkSize, (i + 1) * chunkSize);
              send(
                makeEnvelope(
                  'apk.chunk',
                  {
                    buildId,
                    chunkIndex: i,
                    totalChunks,
                    sha256,
                    dataBase64: slice.toString('base64'),
                  },
                  msg.id
                )
              );
            }
            send(makeEnvelope('apk.ready', { buildId, sha256, totalBytes: apkBytes.length, totalChunks }, msg.id));
            replyOk(msg.id, { buildId, sha256, totalBytes: apkBytes.length });
            break;
          }

          case 'mcp.bridge_request': {
            const serverKey = String(payload.serverId ?? 'default');
            const command = String(payload.command ?? '');
            const args = Array.isArray(payload.args) ? payload.args.map(String) : [];
            const rpcBody = JSON.stringify(payload.rpc ?? {});
            let proc = mcpProcesses.get(serverKey);
            if (!proc && command) {
              proc = spawn(command, args, { cwd: config.workspaceRoot, env: process.env });
              mcpProcesses.set(serverKey, proc);
            }
            if (!proc) {
              replyErr(msg.id, `MCP stdio server '${serverKey}' not started and no command provided`);
              break;
            }
            const responseLine = await new Promise<string>((resolve, reject) => {
              const onData = (chunk: Buffer) => {
                const line = chunk.toString('utf8').trim();
                if (line) {
                  proc!.stdout.off('data', onData);
                  resolve(line);
                }
              };
              const timer = setTimeout(() => {
                proc!.stdout.off('data', onData);
                reject(new Error('MCP stdio bridge response timed out'));
              }, 10_000);
              proc!.stdout.on('data', (chunk: Buffer) => {
                clearTimeout(timer);
                onData(chunk);
              });
              proc!.stdin.write(rpcBody + '\n');
            });
            send(makeEnvelope('mcp.bridge_response', { serverId: serverKey, rawJson: responseLine }, msg.id));
            replyOk(msg.id, { serverId: serverKey, rawJson: responseLine });
            break;
          }

          default:
            replyErr(msg.id, `Unsupported sandbox kind: ${msg.kind}`);
        }
      } catch (err) {
        replyErr(msg.id, (err as Error).message || 'Unhandled sandbox error');
      }
    });
  });

  return {
    server,
    wss,
    start: () =>
      new Promise<number>((resolve) => {
        server.listen(config.port, config.host, () => {
          const addr = server.address();
          resolve(typeof addr === 'object' && addr ? addr.port : config.port);
        });
      }),
    stop: () =>
      new Promise<void>((resolve) => {
        wss.close(() => server.close(() => resolve()));
      }),
  };
}

// Direct CLI entry point
if (import.meta.url === `file://${process.argv[1]}`) {
  const token = process.env.SANDBOX_TOKEN || crypto.randomBytes(24).toString('hex');
  const workspaceRoot = process.env.WORKSPACE_ROOT || process.cwd();
  const port = Number(process.env.SANDBOX_PORT || 8787);
  const host = process.env.SANDBOX_HOST || '127.0.0.1';

  const daemon = createSandboxDaemon({
    host,
    port,
    workspaceRoot,
    bearerToken: token,
    tlsCertPath: process.env.TLS_CERT_PATH,
    tlsKeyPath: process.env.TLS_KEY_PATH,
    tlsCaPath: process.env.TLS_CA_PATH,
  });

  daemon.start().then((boundPort) => {
    console.log(`[antigravity-sandbox] Listening on ${host}:${boundPort} (workspace=${workspaceRoot})`);
    if (!process.env.SANDBOX_TOKEN) {
      console.log(`[antigravity-sandbox] Generated ephemeral session token (length=${token.length})`);
    }
  });
}
