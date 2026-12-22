# Ascend-Distilled Offline AI & Full-Stack Mobile Engineering Workstation (VSCodroid)

**Zero-root, offline-first mobile engineering workstation inside Android 15 (`aarch64`, VSCodroid)** featuring a custom **Qwen2.5-7B (`Q4_K_M`, 4.68 GB)** model distilled from **Qwen3.6-27B** on **Huawei Cloud Ascend 910B3 NPU (`64 GiB HBM`)**, tuned for Qualcomm Snapdragon 7s Gen 2 (**4x Cortex-A78 + Qualcomm Adreno 710 GPU**), and hardwired into VS Code / VSCodroid alongside verified mobile engineering toolkits.

![Distillation Architecture and Verified Mathematics](docs/images/distillation_math_pipeline.png)

---

## Table of Contents
1. [Honest Scope & Capabilities](#1-honest-scope--capabilities)
2. [Tutorial: Building & Running Everything from Android](#2-tutorial-building--running-everything-from-android)
3. [Measured Performance Benchmarks](#3-measured-performance-benchmarks)
4. [Offline Hardwiring Inside VSCodroid & MCP](#4-offline-hardwiring-inside-vscodroid--mcp)
5. [Verified Projects Included in This Repository](#5-verified-projects-included-in-this-repository)
6. [Security, Privacy & Android Sandbox Hygiene](#6-security-privacy--android-sandbox-hygiene)
7. [Future Scope](#7-future-scope)

---

## 1. Honest Scope & Capabilities

- **What this repository gives you 100% offline on an Android phone:**
  - Embedded **Ascend Offline AI Studio** VS Code Webview (`tools/ascend-offline-ai/`, shortcut `Ctrl+Alt+O`, status bar pill `Ascend AI`) with live SSE token streaming, active file/selection attachment, workspace awareness, and 1-click code insertion.
  - High-speed loopback OpenAI-compatible **`llama-server`** (`http://127.0.0.1:11435/v1`) and local **Ollama** (`http://127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`) managed by `tools/offline_ai_engine.py` and exposed to agents via `tools/antigravity-mcp/server.mjs` (`offline_ai_status`, `offline_ai_chat`).
  - Complete verified mobile engineering labs: **Pocket DFIR Studio**, **IDA Reverse Engineering & Polyglot Workbench**, **RF Sentinel 5G**, **PC Browser (Desktop Chromium `aarch64`)**, **Android Antigravity Omni / Workstation Bridge**, and **Educational Android Studio Suites**.
- **Explicit cloud/proprietary boundary:** Proprietary IDE cloud model pickers (such as Gemini 4 / Claude cloud selectors inside Google's closed-source extension) authenticate strictly to remote servers and cannot host local weights directly. Rather than modifying closed binaries, local weights run side-by-side through `local.ascend-offline-ai`, `llama-server :11435`, Ollama `:11434`, and `antigravity-mobile-hub` MCP.

---

## 2. Tutorial: Building & Running Everything from Android

### Step 1: Hardware Probe & CPU+GPU Verification
Verify ARMv8.2 NEON (`asimd`, `fphp`, `asimddp`) and Qualcomm Adreno 710 Vulkan (`1.3.284`) access from Android user-space:

```bash
.venv/bin/python tools/mobile_compute.py --bench
```

See [docs/ARCHITECTURE_AND_MATH.md](docs/ARCHITECTURE_AND_MATH.md) for the full `LD_PRELOAD=/system/lib64/libvulkan.so` unlock and Android 15 SELinux `linker64` trampoline details.

### Step 2: Provision & Link Huawei Cloud Ascend 910B3 from Mobile
`tools/hidevlab_ascend.py` automates HiDevLab API control (`--http1.1` + retry/backoff for mobile network stability) and OpenSSH `ProxyCommand` over WebSSH without `ControlMaster` Unix-socket hangs:

```bash
# Check NPU instances and remaining card-hours
python3 tools/hidevlab_ascend.py status

# Start Ascend instance, verify Ed25519 SSH, and open shell
python3 tools/hidevlab_ascend.py start
python3 tools/hidevlab_ascend.py ssh
```

> **Quota discipline:** Always stop cloud NPU instances immediately after training/export (`python3 tools/hidevlab_ascend.py stop`). During this build, stopping immediately after GGUF transfer preserved **41.37 / 100.0** card-hours.

### Step 3: Teacher Distillation & LoRA SFT on Ascend 910B3
1. **Stage 1 (`tools/cook_distill.py`)**: Synthesize **558** curated coding, systems debugging, and JSON tool-calling answers using `Qwen3.6-27B` on `npu:0`, combined with **4,000** Alpaca samples into **5,674** ChatML sequences.
2. **Stage 2 (`tools/cook_train_and_gguf.py`)**: Train `Qwen2.5-7B-Instruct` in `bfloat16` on `npu:0` using LoRA (`r=32`, `alpha=64`, all 7 attention + MLP linear layers = **$80{,}740{,}352$ trainable parameters**) for **710** cosine steps ($2$ epochs, effective batch size $16$).
3. **Merge & Quantize**: Merge adapters with `merge_and_unload()`, convert to FP16 GGUF (**14,526.27 MiB**), and quantize via `llama-quantize` to **`Q4_K_M`** (**4,460.45 MiB**, **4.9132 BPW**, **$3.257\times$ compression**).

### Step 4: Verify Integrity & Run Offline on Phone
After downloading split release chunks to the phone, verify the SHA-256 checksum, register in local Ollama, and launch the Cortex-A78 optimized OpenAI server:

```bash
# 1. Start high-speed local OpenAI server (:11435)
.venv/bin/python tools/offline_ai_engine.py start

# 2. Check hardware scheduler, Vulkan probe, and models
.venv/bin/python tools/offline_ai_engine.py status

# 3. Ask a workspace-aware question 100% offline
.venv/bin/python tools/offline_ai_engine.py chat "Write a 1-line bash command to list TCP listening ports."
```

---

## 3. Measured Performance Benchmarks

All benchmarks below were measured on-device (`llama-bench` `-p 64/128`, `-n 16/32`, `r=1`, plus `llama-server :11435` JSON timings):

![On-Device Snapdragon 7s Gen 2 Benchmarks](docs/images/benchmark_throughput.png)

| Configuration | Prefill (`pp64`) | Decode (`tg16`) | Speedup vs `-t 8` | Notes |
| --- | --- | --- | --- | --- |
| `-t 8 -fa 1` (all cores) | `4.07 t/s` | `1.17 t/s` | `1.00x` | Blocked by Cortex-A55 (`0xd05`) sync lag |
| `-t 6 -fa 1` (mixed) | `5.01 t/s` | `2.38 t/s` | `2.03x` | Partial core contention |
| `-t 4 -fa 1` (unpinned) | `3.79 t/s` | `2.58 t/s` | `2.21x` | Scheduler migrates threads across clusters |
| **`taskset f0 -t 4 -fa 1`** | **`5.36 t/s`** | **`2.75 t/s`** | **`2.35x`** | Strict 4x Cortex-A78 (`0xd41`) pinning |

- **KV-Cache Optimization:** Turn 1 (`173` prompt tokens, `0` cached) completed in **`49.30 s`**; Turn 2 (`152` cached tokens, `18` new tokens via `cache_prompt: true`) completed in **`10.41 s`** (**`4.74x` faster**). Using `-np 1` trims FP16 KV memory at `ctx=4096` from `896 MiB` to **`224 MiB`**.
- **Qualcomm Adreno 710 Vulkan Finding:** Preloading `/system/lib64/libvulkan.so` unlocks `Adreno (TM) 710` (`15471 MiB`, `uma: 1`, `fp16: 1`). `Q4_0` and `Q8_0` shaders compile and run cleanly on Adreno 710 (`tiny_q4_0.gguf` `-ngl 99`: `pp16 = 13,445.38 t/s`, `tg8 = 1,540.24 t/s`), whereas `Q4_K` triggers `vk::Device::createComputePipeline: ErrorUnknown` on `mul_mat_vec_q4_k_f32_f32`. Our scheduler automatically inspects model quant type and selects the fastest error-free hardware path.

---

## 4. Offline Hardwiring Inside VSCodroid & MCP

![Ascend Offline AI Studio UI](docs/images/offline_ai_studio_ui.png)

- **VS Code Extension (`tools/ascend-offline-ai/`)**: Build and install with `.venv/bin/python tools/ascend-offline-ai/build_vsix.py` (or `tools/restore_workstation.py`). Opens with `Ctrl+Alt+O`, status bar pill **`Ascend AI`**, or `Nav` quick-pick inside `tools/antigravity-fullscreen/`. Zero external CDNs.
- **MCP Integration (`tools/antigravity-mcp/server.mjs`)**: Exposes `offline_ai_status` and `offline_ai_chat` JSON-RPC tools directly over stdio MCP.
- **Self-Healing Persistence (`tools/restore_workstation.py`)**: Restores extension VSIXs, `.vscode`/Machine/User settings, `tcbin`/`pcbin` trampolines, `~/.bashrc` helpers, and safely cleans caches (`--clean`) without deleting keystores, `proot` distros, or models.

---

## 5. Verified Projects Included in This Repository

Every project staged here passed automated verification tests on Android 15 VSCodroid:

| Project | Highlights | Verification Status | Screenshot |
| --- | --- | --- | --- |
| **Offline AI Engine & VSIX** (`tools/offline_ai_engine.py`, `tools/ascend-offline-ai/`) | Cortex-A78 pinned `llama-server`, Ollama `:11434`, VSIX Webview, MCP tools | `tests/test_offline_ai.py`: **3 passed** | [UI Preview](docs/images/offline_ai_studio_ui.png) |
| **Pocket DFIR Studio** (`dfir_studio/`) | Adreno 710 GLES 3.2 entropy compute, file carving, SQLite deleted recovery, APK IOC triage, Java NEON GGUF | `tests/test_dfir_studio.py`: **PASS** | ![DFIR Studio](docs/images/dfir_studio_ui.png) |
| **IDA Reverse Engineering & Polyglot Workbench** (`tools/ida-workbench/`) | `r2`/`rizin`/Capstone/Unicorn/QEMU, C/C++/Rust/Go/Zig/NASM/Wasmtime, Quantum OpenQASM simulator, PRoot Ubuntu & Kali | `tests/test_ida_workbench.py`: **6 passed** | ![IDA Workbench](docs/images/ida_workbench_ui.png) |
| **RF Sentinel 5G** (`rf-sentinel-5g/`) | 3GPP `n1..n261` / LTE bands, Adaptive Kalman + Hampel DSP, Levenberg-Marquardt multilateration, FastAPI geo-map | `rf-sentinel-5g/tests/`: **18 passed** | ![RF Sentinel 5G](docs/images/rf_sentinel_5g_ui.png) |
| **PC Browser (`aarch64` Chromium)** (`tools/pc-browser/`) | Native Desktop Chromium + Xvnc + noVNC `:8792` + CDP `:9222` + Playwright | `tests/test_pc_browser.py`: **PASS** | — |
| **Antigravity Standalone & Mobile Hub** (`tools/antigravity-fullscreen/`, `antigravity-mcp/`, `gemini-bridge/`, `workstation_bridge.py`) | Glitch-free fullscreen mobile controller, SQLite memory, tmux jobs, 2-way Gemini bridge, 3-station bridge | `tests/test_antigravity_fullscreen.py`, `test_mobile_hub.py`, `test_workstation_stack.py`: **PASS** | — |
| **Android Apps (`android-antigravity-omni/`, `antigravity-workstation/`, `cloud-skills-studio/`, `netacad-ciscou-pro/`, `unity-spark-mobile/`)** | On-device D8 + AOSP AXML + `apksig` v1/v2/v3 APKs, Cisco IOS / RF Fresnel packet engine (`test_packet_engine.mjs`) | `tests/test_skills_and_netacad_apps.py` & `test_packet_engine.mjs`: **PASS** | — |

---

## 6. Security, Privacy & Android Sandbox Hygiene

- **Zero secrets committed**: `.gitignore` excludes `.env`, `*.keystore`, `*.jks`, `*.pem`, `*.key`, `*.db`, `*.gguf`, `*.apk`, `*.vsix`, `*session*.json`, and `*token*`.
- **Automated leak verification**: All staged files pass regex & domain checks confirming **0 personal emails, 0 API keys, 0 OAuth cookies, 0 passwords, and 0 real RF/GPS coordinates**.
- **Synthetic placeholder tokens**: Any UI/security unit-test fixtures that demonstrate secret-redaction regexes use clearly synthetic placeholders (`EXAMPLE_API_KEY_PLACEHOLDER_0000`).

---

## 7. Future Scope

1. **Clean `Q4_0` Export from Merged FP16 Weights**: Export `ascend-qwen2.5-7b-Q4_0.gguf` (`--pure --output-tensor-type q8_0 --token-embedding-type q8_0`) directly from FP16 on Ascend 910B3 so **7B weights execute end-to-end on Qualcomm Adreno 710 Vulkan (`-ngl 29`)** without triggering Qualcomm's `mul_mat_vec_q4_k` SPIR-V compiler error.
2. **Speculative Decoding on Mobile**: Pair `ascend-qwen2.5-7b` with a quantized `0.5B` draft model (`--model-draft`, `--draft-max 6`) to lift Cortex-A78 decode throughput above `4.5–5.5 t/s` for structured code generation.
3. **Q8_0 KV Cache + FlashAttention Tuning on GPU**: Once Adreno 710 executes `Q4_0` directly, pair `-ngl 29 -fa on` with Vulkan host-visible ring buffers for long (`8k–16k`) offline codebase context windows.
4. **Offline Tool-Use Agent Loop**: Wire `tools/antigravity-mcp/server.mjs` tool definitions directly into `offline_ai_engine.py` (`tools` schema -> `<tool_call>` parser -> sandboxed execution) so offline VS Code sessions can edit files and run unit tests autonomously without internet access.
---

## Tri-Brain AI + Offline LLM + 3x Linux Mesh: Complete A-to-Z Beginner's Guide

Turn your Android 15 phone into a **zero-root, multi-brain AI engineering powerhouse** where **all 4 AI brains** and **all 3 Linux environments** talk to each other seamlessly over MCP and local loopback bridges:

- **Brain 1 — VSCodroid Antigravity Workstation:** Full IDE, MCP hub, native compilers (`clang`, `rustc`, `go`, `zig`, `java`), IDA Reverse Engineering, RF Sentinel 5G, and Adreno 710 Vulkan compute.
- **Brain 2 — Google Antigravity Android App (`com.google.android.apps.antigravity`):** Pocket commander + encrypted WebRTC Remote Control from anywhere.
- **Brain 3 — Mobile Gemini App (`com.google.android.apps.bard`):** Fast conversational & multimodal mobile AI wired directly into the mesh.
- **Brain 4 — 100% Offline Local LLM (`Ascend-Qwen2.5-7B`):** On-demand offline reasoning & coding on 4x Cortex-A78 / Adreno 710 Vulkan (`:11435` / Ollama `:11434`) whenever you have zero internet.
- **3 Connected Linux Environments:** **Linux FHS (`linux-sh`)**, **Ubuntu 24.04 Noble (`ubuntu-sh`)**, and **Kali Rolling (`kali-sh`)** — all callable from any brain via `linux-exec` or MCP!

### Real Screenshots (Captured Live on Android 15 `aarch64` — Zero Sensitive Data)

| 1. Android Antigravity Ready (MCP) | 2. Android Antigravity Live Round-Trip | 3. Mobile Gemini 3rd Brain Live |
| :---: | :---: | :---: |
| ![Android Antigravity Ready](docs/images/dual_antigravity_ready.jpg) | ![Live Dual-Antigravity Round-Trip](docs/images/dual_antigravity_live.jpg) | ![Mobile Gemini 3rd Brain Live](docs/images/tri_brain_gemini_live.jpg) |

---

### A-to-Z Setup Guide (Anyone Can Follow in 5 Minutes)

#### Step A — What You Need (Zero Root)
1. **Android 14 or 15 phone** (`aarch64`).
2. **Google Antigravity** (`com.google.android.apps.antigravity`) and **Google Gemini** (`com.google.android.apps.bard`) installed from Google Play.
3. **VSCodroid** with this workstation repository and `.venv` ready.
4. **Antigravity Omni** (`com.antigravity.omni`) installed for the local Phone-MCP bridge (`http://127.0.0.1:8788/mcp`).

#### Step B — Enable Accessibility & Prevent Android 15 From Killing It
1. Open **Android Settings -> Accessibility -> Antigravity Omni Control Engine** and toggle it **ON** -> tap **Allow**.
   - *Android 13–15 Restricted Setting tip:* Open **Settings -> Apps -> Antigravity Omni -> ⋮ (top-right) -> Allow restricted settings**, then toggle Accessibility ON.
   - *If it says "This service is malfunctioning":* Toggle **Use Antigravity Omni Control Engine** **OFF**, wait 1 second, and toggle it back **ON**.
2. Open **Settings -> Apps -> Antigravity Omni -> App battery usage** -> choose **Unrestricted** (and turn **Manage app if unused** **OFF**).

#### Step C — Verify All 4 Brains + All 3 Linux Environments in One Command
```bash
.venv/bin/python tools/dual_antigravity_bridge.py status
```
Confirms `androidAntigravity.installed`, `mobileGemini.installed`, `offlineLlm.offlineReady`, `linuxEnvironments` (`fhs`, `ubuntu`, `kali`), and `phoneMcp.accessibilityConnected: true`.

#### Step D — Talk Between Android Antigravity, Mobile Gemini & Offline LLM
```bash
# 1. Live round-trip to Android Antigravity (launch -> inject -> screenshot -> return)
.venv/bin/python tools/dual_antigravity_bridge.py roundtrip   "Hello from VSCodroid Antigravity Workstation!" --out docs/images/dual_antigravity_live.jpg

# 2. Live round-trip to Mobile Gemini (3rd Brain)
.venv/bin/python tools/dual_antigravity_bridge.py gemini-roundtrip   "Hello from VSCodroid Antigravity! Tri-Brain Mesh is LIVE." --out docs/images/tri_brain_gemini_live.jpg

# 3. Query the 100% Offline LLM on demand (zero internet required)
.venv/bin/python tools/dual_antigravity_bridge.py offline-ask   "Write a fast ARMv8 NEON dot-product loop in C."

# 4. Run commands in any of the 3 connected Linux environments (fhs, ubuntu, kali)
.venv/bin/python tools/dual_antigravity_bridge.py linux-exec --env fhs "uname -srm"
.venv/bin/python tools/dual_antigravity_bridge.py linux-exec --env ubuntu "lsb_release -ds"
.venv/bin/python tools/dual_antigravity_bridge.py linux-exec --env kali "nmap --version | head -n 1"
```

#### Step E — Pair Encrypted Remote Control From Anywhere (Wi-Fi / 5G)
Enable **Settings -> Environments -> Remote Control** in VSCodroid Antigravity and pair with the Android Antigravity app's QR scanner — or open an official `https://antigravity.google/r/...` link via:
```bash
.venv/bin/python tools/dual_antigravity_bridge.py open-remote "https://antigravity.google/r/<your-session-id>"
```

#### Step F — Native MCP Orchestration
`tools/antigravity-mcp/server.mjs` exposes `dual_antigravity_bridge` on `antigravity-mobile-hub` with actions: `status`, `launch`, `launch_gemini`, `return_home`, `handoff`, `inbox`, `open_remote`, `offline_ask`, and `linux_exec`.

---

#### Step G — True Bidirectional Omni Relay (External Brains -> VSCodroid Workspace)
Every external brain (Android Antigravity, Mobile Gemini, or Offline LLM) can now talk **back** into this workspace via `tools/omni_relay.py` (or MCP `omni_inbound` / `capture_reply`) using safe `@ws` directives:

```bash
# Execute an inbound command sent by Mobile Gemini, Android Antigravity, or Offline LLM
.venv/bin/python tools/omni_relay.py inbound --sender mobile-gemini "@ws linux fhs uname -srm"
.venv/bin/python tools/omni_relay.py inbound --sender android-antigravity "@ws pytest tests/test_omni_relay.py"
.venv/bin/python tools/omni_relay.py inbound --sender offline-llm "@ws read README.md"

# Pull the latest visible reply from Android Antigravity or Mobile Gemini back into the workspace
.venv/bin/python tools/omni_relay.py capture-reply --brain antigravity
.venv/bin/python tools/omni_relay.py log --limit 10
```
*(Strict path confinement blocks `..` traversal, `.env`, keystores, tokens, and private keys automatically.)*

#### Step H — Zero-Touch Background Auto-Interceptor (`ag_omni_watcher`)
Start the background watcher daemon in `tmux` so whenever Mobile Gemini or Android Antigravity emits an `@ws ...` directive on screen, VSCodroid automatically executes it locally and injects the real `[OMNI RESULT ...]` right back into the chat:

```bash
tmux new-session -d -s ag_omni_watcher ".venv/bin/python tools/omni_relay.py watch --interval 2.5"
```

![Live Auto-Intercepted @ws status Result Injected Into Mobile Gemini](docs/images/omni_watcher_live.jpg)

### Security & Privacy Guarantee
- **Zero Secrets in Code or Screenshots:** No API keys, OAuth cookies, bearer tokens, or personal emails are ever printed, logged, or committed.
- **Strict Loopback & Domain Locking:** Local bridges bind to `127.0.0.1` only; `open-remote` strictly validates `https://antigravity.google/`.
- **Automated Verification:** Unit-tested (`tests/test_dual_antigravity_bridge.py` — 7/7 passing) and verified with automated secret-leak scans before every push.

---

**Tags & Community:**
`#GoogleAntigravity` `#GoogleGemini` `#TriBrainAI` `#Android15` `#MCP` `#ModelContextProtocol` `#AIAgents` `#MobileWorkstation` `#VSCodroid` `#ZeroRoot` `#EdgeAI` `#OfflineLLM` `#KaliLinux` `#Ubuntu` `#OpenSource`
