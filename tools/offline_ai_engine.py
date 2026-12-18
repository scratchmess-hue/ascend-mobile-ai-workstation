#!/data/user/0/com.vscodroid/files/projects/.venv/bin/python
"""High-Speed Offline LLM Engine & Hardware Scheduler for VSCodroid (Adreno 710 + Cortex-A78).

Manages the locally distilled Qwen2.5-7B GGUF model (and any other local GGUFs)
100% offline inside detached tmux daemons using:
  - OpenAI-compatible streaming llama-server (http://127.0.0.1:11435/v1)
  - Ollama daemon integration (http://127.0.0.1:11434) with OLLAMA_NO_CLOUD=1
  - Qualcomm Adreno 710 Vulkan unlock via LD_PRELOAD=/system/lib64/libvulkan.so
  - big.LITTLE Cortex-A78 performance-core affinity pinning (taskset f0 / -C 0xf0)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("HOME", "/data/user/0/com.vscodroid/files/home"))
WORKSPACE = Path(os.environ.get("WORKSPACE", "/data/user/0/com.vscodroid/files/projects"))
TMP_DIR = Path(os.environ.get("TMPDIR", "/data/user/0/com.vscodroid/cache/tmp"))

HOME_MODELS_DIR = HOME / "models"
PROJECT_MODELS_DIR = WORKSPACE / "models"
DEFAULT_MODEL_NAME = "ascend-qwen2.5-7b-Q4_K_M.gguf"
DEFAULT_ALIAS = "ascend-qwen2.5-7b"

LLAMA_SERVER_PORT = int(os.environ.get("OFFLINE_AI_PORT", "11435"))
OLLAMA_PORT = int(os.environ.get("OLLAMA_PORT", "11434"))
LLAMA_TMUX_SESSION = "ascend_llama"
OLLAMA_TMUX_SESSION = "ascend_ollama"

PC_USR = Path("/data/data/com.vscodroid/pc/usr")
LLAMA_SERVER_BIN = PC_USR / "bin" / "llama-server"
LLAMA_CLI_BIN = PC_USR / "bin" / "llama-cli"
OLLAMA_LLAMA_SERVER_BIN = PC_USR / "lib" / "ollama" / "llama-server"
OLLAMA_BIN = PC_USR / "bin" / "ollama"
TMUX_BIN = "/data/user/0/com.vscodroid/files/usr/bin/tmux"
LINKER64 = "/system/bin/linker64"
SYS_VULKAN = "/system/lib64/libvulkan.so"

LLAMA_LOG = TMP_DIR / "ascend-llama-server.log"
OLLAMA_LOG = TMP_DIR / "ascend-ollama.log"


def detect_cpu_topology() -> dict[str, Any]:
    """Inspect /proc/cpuinfo for big.LITTLE Cortex-A78 (0xd41) vs Cortex-A55 (0xd05) cores."""
    perf_cores: list[int] = []
    eff_cores: list[int] = []
    cur_proc: int | None = None
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("processor"):
                m = re.search(r":\s*(\d+)", line)
                cur_proc = int(m.group(1)) if m else None
            elif line.startswith("CPU part") and cur_proc is not None:
                m = re.search(r":\s*(0x[0-9a-fA-F]+)", line)
                part = (m.group(1).lower() if m else "")
                # Cortex-A78=0xd41, Cortex-X1=0xd44, Cortex-A710=0xd47, Cortex-X2=0xd48
                if part in {"0xd41", "0xd44", "0xd46", "0xd47", "0xd48", "0xd4d", "0xd4e"}:
                    perf_cores.append(cur_proc)
                else:
                    eff_cores.append(cur_proc)
    except OSError:
        pass

    if not perf_cores:
        count = os.cpu_count() or 4
        perf_cores = list(range(max(0, count - 4), count))
    mask_int = sum(1 << c for c in perf_cores)
    all_mask_int = (1 << (os.cpu_count() or 8)) - 1
    return {
        "totalCores": os.cpu_count() or 8,
        "perfCores": perf_cores,
        "effCores": eff_cores,
        "perfMaskHex": f"0x{mask_int:x}",
        "tasksetHex": f"{mask_int:x}",
        "allMaskHex": f"0x{all_mask_int:x}",
        "perfThreads": max(1, len(perf_cores)),
    }


def probe_vulkan_gpu() -> dict[str, Any]:
    """Check whether Adreno Vulkan is exposed through /system/lib64/libvulkan.so."""
    if not Path(SYS_VULKAN).exists():
        return {"available": False, "device": None, "reason": "system libvulkan.so missing"}
    server_bin = OLLAMA_LLAMA_SERVER_BIN if OLLAMA_LLAMA_SERVER_BIN.exists() else LLAMA_SERVER_BIN
    if not server_bin.exists():
        return {"available": False, "device": None, "reason": "llama-server binary missing"}
    env = dict(os.environ, LD_PRELOAD=SYS_VULKAN)
    try:
        res = subprocess.run(
            [LINKER64, str(server_bin), "--list-devices"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        out = (res.stdout or "") + "\n" + (res.stderr or "")
        for line in out.splitlines():
            if "Vulkan0:" in line or "Adreno" in line:
                return {"available": True, "device": line.strip(), "raw": out.strip()}
        return {"available": False, "device": None, "raw": out.strip()}
    except Exception as exc:
        return {"available": False, "device": None, "reason": str(exc)}


def discover_models() -> list[dict[str, Any]]:
    """Find deduplicated GGUF models across ~/models and workspace models/."""
    seen_real: set[str] = set()
    models: list[dict[str, Any]] = []
    for base in (HOME_MODELS_DIR, PROJECT_MODELS_DIR):
        if not base.is_dir():
            continue
        for p in sorted(base.glob("*.gguf")):
            if "tiny_selftest" in p.name:
                continue
            try:
                real = str(p.resolve())
            except OSError:
                real = str(p)
            if real in seen_real:
                continue
            seen_real.add(real)
            size_bytes = Path(real).stat().st_size
            is_k_quant = bool(re.search(r"Q[23456]_K", p.name, re.I))
            models.append(
                {
                    "name": p.stem,
                    "filename": p.name,
                    "path": real,
                    "sizeBytes": size_bytes,
                    "sizeGb": round(size_bytes / 1e9, 2),
                    "sizeGib": round(size_bytes / (1024**3), 2),
                    "quantFamily": "k-quant" if is_k_quant else "standard",
                    "recommendedGpuLayers": 0 if is_k_quant else 99,
                    "note": (
                        "Uses Cortex-A78 perf-core affinity (-C 0xf0 -t 4 -fa on); Qualcomm Adreno 710 Vulkan driver fails mul_mat_vec_q4_k SPIR-V compile."
                        if is_k_quant
                        else "Full Adreno 710 Vulkan GPU offload (-ngl 99 -fa on)."
                    ),
                }
            )
    return models


def resolve_model_path(model_arg: str | None = None) -> Path:
    """Resolve explicit model path, stem, or default ascend-qwen2.5-7b GGUF."""
    if model_arg:
        cand = Path(model_arg)
        if cand.is_file():
            return cand.resolve()
        for d in (HOME_MODELS_DIR, PROJECT_MODELS_DIR):
            for suffix in ("", ".gguf"):
                p = d / f"{model_arg}{suffix}"
                if p.is_file():
                    return p.resolve()
    for d in (HOME_MODELS_DIR, PROJECT_MODELS_DIR):
        p = d / DEFAULT_MODEL_NAME
        if p.is_file():
            return p.resolve()
    found = discover_models()
    if found:
        return Path(found[0]["path"])
    raise FileNotFoundError(
        f"No GGUF model found in {HOME_MODELS_DIR} or {PROJECT_MODELS_DIR}"
    )


def build_workspace_system_prompt() -> str:
    """Concise grounded system prompt describing local VSCodroid + Ascend model capabilities."""
    return (
        "System facts: Device=Android 15 aarch64 VSCodroid; CPU=4x Cortex-A78 + 4x Cortex-A55; "
        "GPU=Qualcomm Adreno 710 (Vulkan 1.3 / GLES 3.2); RAM=11.1 GB; Offline AI=ascend-qwen2.5-7b on "
        "127.0.0.1:11435 (llama-server) and 127.0.0.1:11434 (Ollama); Workspace=/data/user/0/com.vscodroid/files/projects "
        "(Python 3.14 .venv, Node 24, Java 25, Clang/Rust/Go/Zig/Wasm, radare2/QEMU, Ubuntu/Kali PRoot, DFIR Studio, "
        "RF Sentinel 5G :8798, IDA Workbench :8794, PC Browser :8792, Omni Phone-MCP :8788, Workstation Bridge :8796). "
        "Be concise, factual, and never invent unlisted paths or ports."
    )


def http_get_json(url: str, timeout: float = 2.0) -> dict[str, Any] | None:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def http_post_json(url: str, payload: dict[str, Any], timeout: float = 180.0) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def tmux_has_session(name: str) -> bool:
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    res = subprocess.run(
        [TMUX_BIN, "has-session", "-t", name],
        env=env,
        capture_output=True,
        check=False,
    )
    return res.returncode == 0


def start_llama_server(
    model_arg: str | None = None,
    port: int = LLAMA_SERVER_PORT,
    ctx_size: int = 4096,
    gpu_layers: int | None = None,
    threads: int | None = None,
    wait_ready_s: int = 90,
) -> dict[str, Any]:
    """Start detached high-performance llama-server tuned for Cortex-A78 + Adreno 710."""
    health = http_get_json(f"http://127.0.0.1:{port}/health", timeout=1.5)
    if health and health.get("status") == "ok":
        return {"ok": True, "alreadyRunning": True, "port": port, "health": health}

    model_path = resolve_model_path(model_arg)
    topo = detect_cpu_topology()
    server_bin = OLLAMA_LLAMA_SERVER_BIN if OLLAMA_LLAMA_SERVER_BIN.exists() else LLAMA_SERVER_BIN
    if not server_bin.exists():
        return {"ok": False, "error": f"llama-server not found at {server_bin}"}

    is_k_quant = bool(re.search(r"Q[23456]_K", model_path.name, re.I))
    if gpu_layers is None:
        gpu_layers = 0 if is_k_quant else 99
    if threads is None:
        threads = topo["perfThreads"]

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    if tmux_has_session(LLAMA_TMUX_SESSION):
        subprocess.run([TMUX_BIN, "kill-session", "-t", LLAMA_TMUX_SESSION], env=env, check=False)
        time.sleep(0.3)

    preload_prefix = f"LD_PRELOAD={SYS_VULKAN} " if (gpu_layers > 0 and Path(SYS_VULKAN).exists()) else ""
    cmd_parts = [
        f"taskset {topo['tasksetHex']}",
        f"{preload_prefix}{LINKER64}",
        str(server_bin),
        "-m", str(model_path),
        "--alias", DEFAULT_ALIAS,
        "--host", "127.0.0.1",
        "--port", str(port),
        "-np", "1",
        "-c", str(ctx_size),
        "-ngl", str(gpu_layers),
        "-t", str(threads),
        "-tb", str(threads),
        "-C", topo["perfMaskHex"],
        "-Cb", topo["perfMaskHex"],
        "--cpu-strict", "1",
        "--poll", "50",
        "-fa", "on",
    ]
    shell_cmd = f"exec {' '.join(cmd_parts)} > {LLAMA_LOG} 2>&1"
    subprocess.run(
        [TMUX_BIN, "new-session", "-d", "-s", LLAMA_TMUX_SESSION, shell_cmd],
        env=env,
        check=True,
    )

    deadline = time.monotonic() + wait_ready_s
    while time.monotonic() < deadline:
        h = http_get_json(f"http://127.0.0.1:{port}/health", timeout=1.5)
        if h and h.get("status") == "ok":
            return {
                "ok": True,
                "started": True,
                "port": port,
                "url": f"http://127.0.0.1:{port}",
                "model": str(model_path),
                "alias": DEFAULT_ALIAS,
                "gpuLayers": gpu_layers,
                "threads": threads,
                "cpuMask": topo["perfMaskHex"],
                "logPath": str(LLAMA_LOG),
            }
        if not tmux_has_session(LLAMA_TMUX_SESSION):
            break
        time.sleep(1.0)

    tail = ""
    if LLAMA_LOG.exists():
        tail = "\n".join(LLAMA_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-25:])
    return {"ok": False, "error": "llama-server failed to become ready", "logTail": tail}


def stop_llama_server() -> dict[str, Any]:
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    was_running = tmux_has_session(LLAMA_TMUX_SESSION)
    if was_running:
        subprocess.run([TMUX_BIN, "kill-session", "-t", LLAMA_TMUX_SESSION], env=env, check=False)
    return {"ok": True, "stopped": was_running, "session": LLAMA_TMUX_SESSION}


def start_ollama_daemon(wait_ready_s: int = 20) -> dict[str, Any]:
    tags = http_get_json(f"http://127.0.0.1:{OLLAMA_PORT}/api/tags", timeout=1.5)
    if tags is not None:
        return {"ok": True, "alreadyRunning": True, "port": OLLAMA_PORT, "models": tags.get("models", [])}
    if not OLLAMA_BIN.exists():
        return {"ok": False, "error": f"ollama binary missing at {OLLAMA_BIN}"}

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    if tmux_has_session(OLLAMA_TMUX_SESSION):
        subprocess.run([TMUX_BIN, "kill-session", "-t", OLLAMA_TMUX_SESSION], env=env, check=False)
        time.sleep(0.3)

    shell_cmd = (
        f"OLLAMA_NO_CLOUD=1 OLLAMA_FLASH_ATTENTION=1 OLLAMA_HOST=http://127.0.0.1:{OLLAMA_PORT} "
        f"OLLAMA_VULKAN=1 LD_PRELOAD={SYS_VULKAN} exec {LINKER64} {OLLAMA_BIN} serve > {OLLAMA_LOG} 2>&1"
    )
    subprocess.run(
        [TMUX_BIN, "new-session", "-d", "-s", OLLAMA_TMUX_SESSION, shell_cmd],
        env=env,
        check=True,
    )
    deadline = time.monotonic() + wait_ready_s
    while time.monotonic() < deadline:
        t = http_get_json(f"http://127.0.0.1:{OLLAMA_PORT}/api/tags", timeout=1.5)
        if t is not None:
            return {"ok": True, "started": True, "port": OLLAMA_PORT, "models": t.get("models", [])}
        time.sleep(0.8)
    return {"ok": False, "error": "ollama failed to become ready"}


def stop_ollama_daemon() -> dict[str, Any]:
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    was_running = tmux_has_session(OLLAMA_TMUX_SESSION)
    if was_running:
        subprocess.run([TMUX_BIN, "kill-session", "-t", OLLAMA_TMUX_SESSION], env=env, check=False)
    return {"ok": True, "stopped": was_running, "session": OLLAMA_TMUX_SESSION}


def get_status() -> dict[str, Any]:
    topo = detect_cpu_topology()
    vulkan = probe_vulkan_gpu()
    models = discover_models()
    llama_health = http_get_json(f"http://127.0.0.1:{LLAMA_SERVER_PORT}/health", timeout=1.2)
    ollama_tags = http_get_json(f"http://127.0.0.1:{OLLAMA_PORT}/api/tags", timeout=1.2)
    registered_ollama: list[str] = []
    for m_dir in (HOME / ".ollama" / "models" / "manifests-v2", HOME / ".ollama" / "models" / "manifests"):
        if m_dir.is_dir():
            for p in m_dir.rglob("*"):
                if p.is_file():
                    registered_ollama.append(str(p.relative_to(m_dir)))
    return {
        "ok": True,
        "offlineReady": bool(models),
        "cpu": topo,
        "vulkan": vulkan,
        "models": models,
        "llamaServer": {
            "online": bool(llama_health and llama_health.get("status") == "ok"),
            "port": LLAMA_SERVER_PORT,
            "url": f"http://127.0.0.1:{LLAMA_SERVER_PORT}/v1",
            "tmuxSession": LLAMA_TMUX_SESSION,
            "health": llama_health,
        },
        "ollama": {
            "online": ollama_tags is not None,
            "port": OLLAMA_PORT,
            "url": f"http://127.0.0.1:{OLLAMA_PORT}",
            "registeredManifests": registered_ollama,
            "liveTags": ollama_tags.get("models", []) if ollama_tags else [],
        },
    }


def chat_completion(
    prompt: str,
    *,
    system: str | None = None,
    max_tokens: int = 512,
    temperature: float = 0.35,
    file_path: str | None = None,
    auto_start: bool = True,
) -> dict[str, Any]:
    """Run an offline chat completion via fast llama-server (:11435), auto-starting if stopped."""
    health = http_get_json(f"http://127.0.0.1:{LLAMA_SERVER_PORT}/health", timeout=1.5)
    if (not health or health.get("status") != "ok") and auto_start:
        boot = start_llama_server()
        if not boot.get("ok"):
            return boot

    user_content = prompt
    if file_path:
        fp = Path(file_path)
        if fp.is_file():
            snippet = fp.read_text(encoding="utf-8", errors="replace")[:8000]
            user_content = f"Context file `{fp}`:\n```\n{snippet}\n```\n\n{prompt}"

    messages = [
        {"role": "system", "content": system or build_workspace_system_prompt()},
        {"role": "user", "content": user_content},
    ]
    t0 = time.monotonic()
    resp = http_post_json(
        f"http://127.0.0.1:{LLAMA_SERVER_PORT}/v1/chat/completions",
        {
            "model": DEFAULT_ALIAS,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "cache_prompt": True,
            "stream": False,
        },
        timeout=300.0,
    )
    elapsed = time.monotonic() - t0
    choice = (resp.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content", "")
    timings = resp.get("timings") or {}
    usage = resp.get("usage") or {}
    return {
        "ok": True,
        "model": resp.get("model", DEFAULT_ALIAS),
        "text": text,
        "usage": usage,
        "timings": timings,
        "promptTokensPerSec": round(float(timings.get("prompt_per_second", 0.0)), 2),
        "genTokensPerSec": round(float(timings.get("predicted_per_second", 0.0)), 2),
        "elapsedSec": round(elapsed, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline AI Engine for VSCodroid (Ascend Qwen2.5-7B)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")

    p_start = sub.add_parser("start")
    p_start.add_argument("--model", default=None)
    p_start.add_argument("--ctx", type=int, default=4096)
    p_start.add_argument("--port", type=int, default=LLAMA_SERVER_PORT)
    p_start.add_argument("--ollama", action="store_true", help="Also start local Ollama daemon")

    p_stop = sub.add_parser("stop")
    p_stop.add_argument("--ollama", action="store_true", help="Also stop local Ollama daemon")

    p_chat = sub.add_parser("chat")
    p_chat.add_argument("prompt")
    p_chat.add_argument("--file", default=None)
    p_chat.add_argument("--max-tokens", type=int, default=512)
    p_chat.add_argument("--temperature", type=float, default=0.35)
    p_chat.add_argument("--json", action="store_true")

    args = parser.parse_args()
    if args.cmd == "status":
        print(json.dumps(get_status(), indent=2))
        return 0
    if args.cmd == "start":
        res = {"llamaServer": start_llama_server(model_arg=args.model, port=args.port, ctx_size=args.ctx)}
        if args.ollama:
            res["ollama"] = start_ollama_daemon()
        print(json.dumps(res, indent=2))
        return 0 if res["llamaServer"].get("ok") else 1
    if args.cmd == "stop":
        res = {"llamaServer": stop_llama_server()}
        if args.ollama:
            res["ollama"] = stop_ollama_daemon()
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "chat":
        out = chat_completion(
            args.prompt,
            max_tokens=args.max_tokens,
            temperature=args.temperature,
            file_path=args.file,
        )
        if args.json:
            print(json.dumps(out, indent=2))
        else:
            if not out.get("ok"):
                print(json.dumps(out, indent=2), file=sys.stderr)
                return 1
            print(out["text"])
            print(
                f"\n[offline {out['model']} | pp={out['promptTokensPerSec']} t/s | "
                f"gen={out['genTokensPerSec']} t/s | {out['elapsedSec']}s]",
                file=sys.stderr,
            )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
