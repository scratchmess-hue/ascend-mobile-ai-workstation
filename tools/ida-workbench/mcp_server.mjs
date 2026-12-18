#!/usr/bin/env node
/**
 * IDA Reverse Engineering & Polyglot Compiler MCP Server (Stdio JSON-RPC 2.0)
 *
 * Exposes native aarch64 compilers (Rust, Go, Zig, Clang, TCC, NASM, Wasm, Kotlin, Java, Lua),
 * IDA-class disassembly/CFG/decompilation (radare2, rizin, jadx, apktool, procyon, wabt),
 * CPU emulation (Unicorn + QEMU), YARA/binwalk/UPX scanning, and multi-protocol decoders.
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WORKSPACE = process.env.WORKSPACE || '/data/user/0/com.vscodroid/files/projects';
const VENV_PY = path.join(WORKSPACE, '.venv', 'bin', 'python');
const ENGINE_PY = path.join(__dirname, 're_engine.py');
const QML_PY = path.join(__dirname, 'quantum_ml_lab.py');
const PROOT_PY = path.join(__dirname, 'proot_linux.py');
const SERVER_INFO = { name: 'ida-polyglot-workbench', version: '1.1.0' };
const PROTOCOL_VERSION = '2025-03-26';

function runScript(scriptPath, args, timeoutMs = 60000) {
  return new Promise((resolve, reject) => {
    const py = fs.existsSync(VENV_PY) ? VENV_PY : 'python3';
    const child = spawn(py, [scriptPath, ...args], {
      cwd: WORKSPACE,
      env: { ...process.env, WORKSPACE },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    const out = [];
    const err = [];
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL'); } catch {}
      reject(new Error(`${path.basename(scriptPath)} timed out after ${timeoutMs}ms`));
    }, timeoutMs);
    child.stdout.on('data', (c) => out.push(c));
    child.stderr.on('data', (c) => err.push(c));
    child.on('error', (e) => {
      clearTimeout(timer);
      reject(e);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      const stdout = Buffer.concat(out).toString('utf8').trim();
      const stderr = Buffer.concat(err).toString('utf8').trim();
      if (!stdout) {
        reject(new Error(stderr || `${path.basename(scriptPath)} exited with code ${code}`));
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

const TOOLS = [
  {
    name: 're_toolchain_inventory',
    description: 'List all available compilers, languages, reverse-engineering tools, debuggers, decoders, and QEMU emulators.',
    inputSchema: { type: 'object', properties: {} },
  },
  {
    name: 're_analyze_binary',
    description: 'IDA-style full static triage of ELF, PE, Mach-O, APK, DEX, JAR, Class, or WebAssembly files (functions, sections, imports, exports, strings, security flags).',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to the binary file.' },
      },
      required: ['path'],
    },
  },
  {
    name: 're_disassemble',
    description: 'Disassemble a function or address in an executable/library using radare2/rizin/wabt.',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to binary.' },
        target: { type: 'string', description: 'Function name or hex address (default entry0).' },
        count: { type: 'number', description: 'Instruction count fallback (default 120).' },
      },
      required: ['path'],
    },
  },
  {
    name: 're_decompile',
    description: 'Decompile a native function (radare2 pseudo-C), WebAssembly (.wasm -> wasm2c C), Java (.jar/.class -> Procyon), or Android (.apk/.dex -> jadx).',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to binary/APK/JAR/Wasm.' },
        target: { type: 'string', description: 'Function name, address, or Java class filter (default entry0).' },
      },
      required: ['path'],
    },
  },
  {
    name: 're_cfg_graph',
    description: 'Extract basic-block Control Flow Graph (nodes + jump/fail edges) for a function (IDA Graph View data).',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to binary.' },
        target: { type: 'string', description: 'Function name or address (default main).' },
      },
      required: ['path'],
    },
  },
  {
    name: 're_hexdump',
    description: 'Read a formatted hex + ASCII dump slice of a binary file.',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string' },
        offset: { type: 'number', description: 'Byte offset (default 0).' },
        length: { type: 'number', description: 'Byte length up to 4096 (default 512).' },
      },
      required: ['path'],
    },
  },
  {
    name: 're_scan_signatures',
    description: 'Run YARA pattern rules, binwalk firmware carving scan, UPX packer check, and exiftool metadata scan on a file.',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string' },
        yaraRule: { type: 'string', description: 'Optional custom YARA rule text.' },
      },
      required: ['path'],
    },
  },
  {
    name: 're_decode_payload',
    description: 'Universal decoder for Base64/32/85, Hex, URL, JWT, Raw Protobuf (no .proto needed), ASN.1 DER/BER, Gzip/Zlib/Zstd/LZMA, and XOR brute-force/key.',
    inputSchema: {
      type: 'object',
      properties: {
        mode: {
          type: 'string',
          enum: ['base64', 'base32', 'base85', 'hex', 'url', 'jwt', 'protobuf', 'asn1', 'cbor', 'msgpack', 'x509', 'xor_bruteforce', 'xor_key', 'gzip', 'zlib', 'zstd', 'lzma'],
        },
        data: { type: 'string', description: 'Encoded input (UTF-8, hex, or base64).' },
        inputFormat: { type: 'string', enum: ['auto', 'utf8', 'hex', 'base64'], description: 'Input encoding (default auto).' },
        key: { type: 'string', description: 'Optional key for xor_key.' },
      },
      required: ['mode', 'data'],
    },
  },
  {
    name: 're_asm_disasm',
    description: 'Assemble or disassemble raw machine code across ARM64, ARM, Thumb, x86_64, x86, RISC-V 64, and MIPS.',
    inputSchema: {
      type: 'object',
      properties: {
        action: { type: 'string', enum: ['disasm', 'assemble'] },
        arch: { type: 'string', enum: ['arm64', 'arm', 'thumb', 'x86_64', 'x86', 'riscv64', 'mips'] },
        input: { type: 'string', description: 'Hex bytes (for disasm) or assembly instructions (for assemble).' },
      },
      required: ['action', 'arch', 'input'],
    },
  },
  {
    name: 're_unicorn_emulate',
    description: 'Emulate raw machine code bytes in Unicorn Engine CPU emulator (ARM64, x86_64, x86, ARM, Thumb, RISC-V 64) and inspect final registers.',
    inputSchema: {
      type: 'object',
      properties: {
        arch: { type: 'string', enum: ['arm64', 'x86_64', 'x86', 'arm', 'thumb', 'riscv64'] },
        codeHex: { type: 'string', description: 'Machine code hex bytes.' },
        initRegs: { type: 'object', description: 'Optional map of register -> integer value (e.g. {"X0": 5, "X1": 7}).' },
        maxInsns: { type: 'number', description: 'Maximum instructions to step (default 64).' },
      },
      required: ['arch', 'codeHex'],
    },
  },
  {
    name: 'polyglot_compile_run',
    description: 'Compile and execute source code in C (Clang/TCC), C++, Rust, Go, Zig, NASM x86_64 (via QEMU), WebAssembly (WAT->Wasm->Wasmtime), Lua/LuaJIT, Kotlin, or Java.',
    inputSchema: {
      type: 'object',
      properties: {
        language: {
          type: 'string',
          enum: ['c', 'tcc', 'cpp', 'rust', 'go', 'zig', 'nasm_x86_64', 'wat', 'lua', 'luajit', 'kotlin', 'java'],
        },
        code: { type: 'string', description: 'Source code to compile and run.' },
        stdin: { type: 'string', description: 'Optional standard input.' },
      },
      required: ['language', 'code'],
    },
  },
  {
    name: 're_run_binary',
    description: 'Run any native Android ARM64 ELF, Linux x86_64/i386/RISC-V/ARM ELF (via QEMU), WebAssembly (.wasm), JAR, Lua, Python, or Node/TS script.',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to executable or artifact.' },
        args: { type: 'array', items: { type: 'string' }, description: 'CLI arguments.' },
      },
      required: ['path'],
    },
  },
  {
    name: 'quantum_simulate_qasm',
    description: 'Simulate an OpenQASM 2.0/3.0 quantum circuit on ARMv8.2 NEON statevector/density-matrix simulator (probabilities, shots, Bloch vectors, entanglement entropy).',
    inputSchema: {
      type: 'object',
      properties: {
        qasm: { type: 'string', description: 'OpenQASM 2.0/3.0 program.' },
        shots: { type: 'number', description: 'Measurement shots (default 1024).' },
        noise: { type: 'number', description: 'Optional depolarizing noise probability per gate (0..0.2).' },
      },
      required: ['qasm'],
    },
  },
  {
    name: 'quantum_run_algorithm',
    description: 'Run built-in quantum algorithms: bell, ghz, teleport, bernstein_vazirani, grover, qft, or vqe.',
    inputSchema: {
      type: 'object',
      properties: {
        algorithm: { type: 'string', enum: ['bell', 'ghz', 'teleport', 'bernstein_vazirani', 'grover', 'qft', 'vqe'] },
        qubits: { type: 'number' },
        target: { type: 'string', description: 'Secret/marked bitstring for BV or Grover.' },
        shots: { type: 'number' },
        noise: { type: 'number' },
      },
      required: ['algorithm'],
    },
  },
  {
    name: 'ai_ml_inventory',
    description: 'Inspect local AI/ML engines (PyTorch, ONNX Runtime, TFLite, SciPy, Tinygrad, llama.cpp Vulkan, Ollama Vulkan, GGUF models).',
    inputSchema: { type: 'object', properties: {} },
  },
  {
    name: 'ml_train_eval',
    description: 'Train and benchmark local neural models using ARMv8.2 NEON (mlp_xor) or native PyTorch (pytorch_cnn).',
    inputSchema: {
      type: 'object',
      properties: {
        task: { type: 'string', enum: ['mlp_xor', 'pytorch_cnn'] },
        epochs: { type: 'number' },
      },
    },
  },
  {
    name: 'linux_proot_exec',
    description: 'Run commands in standard Linux FHS ("fhs"), persistent Ubuntu 24.04 ("ubuntu"), or persistent Kali Rolling ("kali") PRoot environment.',
    inputSchema: {
      type: 'object',
      properties: {
        command: { type: 'string', description: 'Shell command to execute inside PRoot.' },
        cwd: { type: 'string', description: 'Working dir inside PRoot (default /workspace).' },
        distro: { type: 'string', enum: ['fhs', 'ubuntu', 'kali'], description: 'Target PRoot distro (default fhs).' },
      },
      required: ['command'],
    },
  },
  {
    name: 'system_agent_status',
    description: 'Inspect authorized whole-system agentic channels: PRoot Linux FHS, Wireless Debugging ADB, Android Antigravity Omni Phone-MCP, PC Browser, and IDA Workbench.',
    inputSchema: { type: 'object', properties: {} },
  },
];

async function callTool(name, args = {}) {
  switch (name) {
    case 're_toolchain_inventory':
      return await runEngine(['inventory']);
    case 're_analyze_binary':
      return await runEngine(['analyze', String(args.path)]);
    case 're_disassemble':
      return await runEngine(['disasm', String(args.path), '--func', String(args.target || 'entry0'), '--count', String(args.count || 120)]);
    case 're_decompile':
      return await runEngine(['decompile', String(args.path), '--func', String(args.target || 'entry0')]);
    case 're_cfg_graph':
      return await runEngine(['cfg', String(args.path), '--func', String(args.target || 'main')]);
    case 're_hexdump':
      return await runEngine(['hex', String(args.path), '--offset', String(args.offset || 0), '--length', String(args.length || 512)]);
    case 're_scan_signatures':
      return await runEngine(['scan', String(args.path), '--yara', String(args.yaraRule || '')]);
    case 're_decode_payload':
      return await runEngine(['decode', String(args.mode), String(args.data), '--fmt', String(args.inputFormat || 'auto'), '--key', String(args.key || '')]);
    case 're_asm_disasm':
      return await runEngine([args.action === 'assemble' ? 'asm-build' : 'asm-disasm', String(args.arch), String(args.input)]);
    case 're_unicorn_emulate':
      return await runEngine(['emulate', String(args.arch), String(args.codeHex), '--regs', JSON.stringify(args.initRegs || {}), '--steps', String(args.maxInsns || 64)]);
    case 'polyglot_compile_run':
      return await runEngine(['compile-run', String(args.language), String(args.code), '--stdin', String(args.stdin || '')], 90000);
    case 're_run_binary':
      return await runEngine(['run', String(args.path), ...(Array.isArray(args.args) ? args.args.map(String) : [])]);
    case 'quantum_simulate_qasm':
      return await runScript(QML_PY, ['qasm', String(args.qasm), '--shots', String(args.shots || 1024), '--noise', String(args.noise || 0)]);
    case 'quantum_run_algorithm':
      return await runScript(QML_PY, ['qalg', String(args.algorithm), '--qubits', String(args.qubits || 3), '--target', String(args.target || ''), '--shots', String(args.shots || 1024), '--noise', String(args.noise || 0)]);
    case 'ai_ml_inventory':
      return await runScript(QML_PY, ['inventory']);
    case 'ml_train_eval':
      return await runScript(QML_PY, ['ml', '--task', String(args.task || 'mlp_xor'), '--epochs', String(args.epochs || 400)]);
    case 'linux_proot_exec':
      return await runScript(PROOT_PY, ['exec', String(args.command), '--cwd', String(args.cwd || '/workspace'), '--distro', String(args.distro || 'fhs')], 120000);
    case 'system_agent_status':
      return await runScript(PROOT_PY, ['status']);
    default:
      throw new Error(`Unknown tool: ${name}`);
  }
}

function sendJson(obj) {
  process.stdout.write(JSON.stringify(obj) + '\n');
}

async function handleRequest(req) {
  const { id, method, params } = req || {};
  const isNotification = id === undefined || id === null;
  try {
    if (method === 'initialize') {
      if (!isNotification) {
        sendJson({
          jsonrpc: '2.0',
          id,
          result: {
            protocolVersion: params?.protocolVersion || PROTOCOL_VERSION,
            capabilities: { tools: { listChanged: false } },
            serverInfo: SERVER_INFO,
          },
        });
      }
      return;
    }
    if (method === 'notifications/initialized' || method === 'notifications/cancelled') return;
    if (method === 'ping') {
      if (!isNotification) sendJson({ jsonrpc: '2.0', id, result: {} });
      return;
    }
    if (method === 'tools/list') {
      if (!isNotification) sendJson({ jsonrpc: '2.0', id, result: { tools: TOOLS } });
      return;
    }
    if (method === 'tools/call') {
      try {
        const out = await callTool(params?.name, params?.arguments || {});
        if (!isNotification) {
          sendJson({
            jsonrpc: '2.0',
            id,
            result: { content: [{ type: 'text', text: JSON.stringify(out, null, 2) }], isError: false },
          });
        }
      } catch (err) {
        if (!isNotification) {
          sendJson({
            jsonrpc: '2.0',
            id,
            result: { content: [{ type: 'text', text: `Tool error: ${err?.message || err}` }], isError: true },
          });
        }
      }
      return;
    }
    if (!isNotification) {
      sendJson({ jsonrpc: '2.0', id, error: { code: -32601, message: `Method not found: ${method}` } });
    }
  } catch (err) {
    if (!isNotification) {
      sendJson({ jsonrpc: '2.0', id, error: { code: -32603, message: err?.message || String(err) } });
    }
  }
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  const t = line.trim();
  if (!t) return;
  try {
    handleRequest(JSON.parse(t));
  } catch (err) {
    sendJson({ jsonrpc: '2.0', id: null, error: { code: -32700, message: `Parse error: ${err.message}` } });
  }
});
