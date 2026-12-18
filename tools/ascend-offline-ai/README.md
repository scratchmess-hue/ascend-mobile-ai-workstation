# Ascend Offline AI (`local.ascend-offline-ai`)

Built-in 100% offline coding and reasoning assistant inside VSCodroid alongside Google Antigravity (`Ctrl+Alt+O` or status bar pill **`Ascend AI`**).

- **Model**: `ascend-qwen2.5-7b-Q4_K_M.gguf` (distilled on Huawei Cloud Ascend 910B3) + any `.gguf` in `~/models/` or `projects/models/`
- **Local Loopback API**: `http://127.0.0.1:11435/v1` (`llama-server` OpenAI SSE streaming) + Ollama (`http://127.0.0.1:11434`)
- **Hardware Tuning**: Cortex-A78 performance-core affinity (`-C 0xf0 --cpu-strict 1 -fa on --poll 100`) and Adreno 710 Vulkan (`LD_PRELOAD=/system/lib64/libvulkan.so`) for compatible quants
- **Zero External Network Calls**: All UI HTML/CSS/JS and inference stay on `127.0.0.1`.
