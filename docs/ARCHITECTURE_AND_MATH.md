# Architecture, Engineering Tweaks & Verified Mathematics

This companion document records the exact mathematical equations, hardware measurements, OS-level constraints, and workarounds established directly on silicon during development. Every constant and throughput metric comes directly from executed runs on **Android 15 (`aarch64`, Snapdragon 7s Gen 2, Qualcomm Adreno 710, 11.11 GB RAM + 8.33 GB swap)** and **Huawei Cloud Ascend 910B3 (`64 GiB HBM`, CANN `9.2.0`)**.

---

## 1. Exact LoRA & Distillation Parameter Math

We distilled **Qwen3.6-27B** (teacher running on Ascend 910B3 NPU) into **Qwen2.5-7B-Instruct** (student) across **558** curated coding/systems/JSON-tool rows mixed with **4,000** Alpaca rows (`5,674` tokenized ChatML training sequences after length filtering).

Qwen2.5-7B architecture constants:
- Layers $L = 28$
- Hidden dimension $d = 3584$
- MLP intermediate dimension $d_{\text{ff}} = 18944$
- Attention query heads $h_q = 28$, GQA key/value heads $h_{\text{kv}} = 4$, head dimension $d_{\text{head}} = 128 \implies d_{\text{kv}} = 4 \times 128 = 512$

With LoRA rank $r = 32$, $\alpha = 64$, applying low-rank adapters $\Delta W = \frac{\alpha}{r} B A = 2.0 (B A)$ to all seven linear projections per block (`q_proj`, `k_proj`, `v_proj`, `o_proj`, `gate_proj`, `up_proj`, `down_proj`):

$$P_{\text{attn}} = r \cdot \big[(d + d) + (d + d_{\text{kv}}) + (d + d_{\text{kv}}) + (d + d)\big] = 32 \cdot (7168 + 4096 + 4096 + 7168) = 720{,}896$$

$$P_{\text{mlp}} = r \cdot \big[2(d + d_{\text{ff}}) + (d_{\text{ff}} + d)\big] = 32 \cdot \big[3 \times (3584 + 18944)\big] = 32 \cdot 67{,}584 = 2{,}162{,}688$$

$$P_{\text{block}} = P_{\text{attn}} + P_{\text{mlp}} = 2{,}883{,}584$$

$$P_{\text{LoRA, total}} = 28 \times 2{,}883{,}584 = \mathbf{80{,}740{,}352 \text{ trainable parameters}} \ (\approx 80.74\text{M},\ 1.05\% \text{ of } 7.70\text{B total})$$

Training schedule on Ascend 910B3 (`torch_npu`, BF16, gradient checkpointing, per-device batch $= 2$, gradient accumulation $= 8 \implies B_{\text{eff}} = 16$):

$$\text{Steps} = \left\lceil \frac{5674}{16} \right\rceil \times 2 \text{ epochs} = 355 \times 2 = \mathbf{710 \text{ optimizer steps}}$$

---

## 2. GGUF Quantization & Mobile Memory Bandwidth Ceiling

After merging (`model.merge_and_unload()`) and exporting FP16 GGUF via `llama.cpp/convert_hf_to_gguf.py`:

$$\text{Compression Ratio} = \frac{14{,}526.27\text{ MiB (FP16)}}{4{,}460.45\text{ MiB (Q4\_K\_M)}} = \mathbf{3.257\times}$$

Measured GGUF density: **4.9132 bits per weight (BPW)** ($4{,}683{,}080{,}192$ bytes total).

Unified FP16 KV-cache footprint at context length $C = 4096$ (`-np 1` single active slot):

$$\text{KV}_{\text{bytes}} = 2\ (\text{K \& V}) \times L \times h_{\text{kv}} \times d_{\text{head}} \times C \times 2\text{ B} = 2 \times 28 \times 4 \times 128 \times 4096 \times 2 = 234{,}881{,}024\text{ B} = \mathbf{224\text{ MiB}}$$

Setting `-np 1` instead of `llama-server`'s default `n_slots = 4` drops initial KV allocation from $896\text{ MiB}$ down to $224\text{ MiB}$, saving **$672\text{ MiB}$** of scarce Android RAM.

During single-token autoregressive decode ($B=1$), every weight byte ($4.36\text{ GiB}$) must stream from LPDDR5 per token. With Cortex-A78 performance-core affinity (`2.75 tokens/s`):

$$\text{BW}_{\text{sustained}} \ge 2.75\text{ tok/s} \times 4.36\text{ GiB} = \mathbf{11.99\text{ GiB/s}} \ (12.87\text{ GB/s})$$

Compare against unpinned 8-core scheduling (`-t 8`), where slow Cortex-A55 efficiency cores (`CPU part 0xd05`) bottleneck barrier synchronization down to $1.17\text{ tok/s}$ ($\mathbf{5.10\text{ GiB/s}}$ — a **2.35x regression**).

---

## 3. Root-Cause Hardware & Android OS Tweaks

### Tweak 1: Android 15 SELinux `app_data_file` `noexec` & Wrapper Trampolines
Android 15 SELinux blocks direct `execve()` on writable files under app home/cache paths and Termux prefix binaries unpacked at runtime. All compiled native tools (`clang`, `rustc`, `go`, `zig`, `llama-cli`, `llama-server`, `ollama`, `gh`) run safely via `/system/bin/linker64 <binary>` or `pc-elf-run` (`LD_PRELOAD` with `libvscodroid-procself.so` to restore `/proc/self/exe` resolution) registered inside `tools/ida-workbench/setup_wrappers.py`.

### Tweak 2: Qualcomm Adreno 710 Vulkan Unlock (`LD_PRELOAD=/system/lib64/libvulkan.so`)
Bundled Termux libraries include Khronos `libvulkan.so.1.4.371` paired only with Lavapipe CPU rasterization (`lvp_icd.aarch64.json`), hiding the hardware GPU when `RUNPATH` points to `/data/data/com.vscodroid/pc/usr/lib`.
- Preloading `/system/lib64/libvulkan.so` via `LD_PRELOAD` exposes:
  `Vulkan0: Adreno (TM) 710 (Qualcomm Technologies Inc. Adreno Vulkan Driver) | uma: 1 | rebar: 1 | fp16: 1 | warp size: 64` (`15471 MiB` UMA address space).
- **Important Driver Constraint Found Empirically**:
  - `Q4_0` and `Q8_0` GGUFs compile and run cleanly on Adreno 710 Vulkan (verified on `tiny_selftest_q8_0.gguf` and `tiny_q4_0.gguf`: `pp16 = 13,445.38 t/s`, `tg8 = 1,540.24 t/s`).
  - `Q4_K` superblock decode shader `mul_mat_vec_q4_k_f32_f32` fails inside Qualcomm's proprietary Adreno Vulkan compiler with `vk::Device::createComputePipeline: ErrorUnknown`.
- `tools/offline_ai_engine.py` therefore auto-routes K-quant models (`Q4_K_M`) to `Cortex-A78` strict affinity (`taskset f0 -C 0xf0 --cpu-strict 1 -t 4 -fa on --poll 50 -ngl 0`), while automatically enabling `-ngl 99` Vulkan GPU offload for `Q4_0`/`Q8_0`/`F16` GGUFs.

### Tweak 3: Multi-Turn Prefix KV Caching (`cache_prompt: true`)
Keeping a lean system prompt (~85 tokens) and enabling `cache_prompt: true` on `llama-server` (`127.0.0.1:11435`) reuses `152` cached prompt tokens across turns, cutting observed end-to-end turn latency from **$49.30\text{ s}$** (cold) down to **$10.41\text{ s}$** (**$4.74\times$ speedup**).

### Tweak 4: Resilient Ascend Cloud Control & Chunked GitHub Transport
- Huawei HiDevLab gateway drops HTTP/2 streams intermittently on mobile networks; `tools/hidevlab_ascend.py` enforces `--http1.1` with retry/backoff, `60s` timeout, and 3-minute WebSSH jump-token caching.
- OpenSSH `ControlMaster` Unix sockets hang under Android SELinux, so SSH uses direct `ProxyCommand` without `ControlMaster`.
- Because jump-proxy SCP throttled to ~17–30 KB/s, the `4.68 GB` GGUF was split into three `1.6 GB` chunks and transferred via private GitHub Release assets with full SHA-256 verification.
