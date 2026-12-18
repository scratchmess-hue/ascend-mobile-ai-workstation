#!/usr/bin/env python3
"""Generate a teacher-distilled coding/reasoning/tool-use dataset on Ascend 910B3."""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

import datasets
import torch
import torch_npu  # noqa: F401
from transformers import AutoModelForCausalLM, AutoTokenizer

TEACHER_PATH = "/workspace/shared_assets/models/Qwen/Qwen3.6-27B"
ALPACA_PATH = "/workspace/shared_assets/datasets/tatsu-lab/alpaca"
OUT_DIR = Path("/workspace/cook")
DISTILL_JSONL = OUT_DIR / "distill_train.jsonl"
ALPACA_JSONL = OUT_DIR / "alpaca_mix.jsonl"

SYSTEM_PROMPT = (
    "You are an expert software engineer, systems debugger, and reasoning assistant. "
    "Give accurate, concise, production-ready answers. Verify edge cases, avoid filler, "
    "and format code or JSON cleanly."
)


def build_curated_prompts() -> list[dict]:
    """Create diverse coding, systems, debugging, reasoning, and tool-use prompts."""
    languages = [
        "Python 3.12",
        "TypeScript (Node.js)",
        "Kotlin (Android)",
        "Rust",
        "Go",
        "C++20",
        "Bash",
        "SQL (SQLite/PostgreSQL)",
    ]
    coding_tasks = [
        "Implement a thread-safe LRU cache with O(1) get/put and TTL expiration in {lang}. Include unit tests.",
        "Write a resilient retry helper with exponential backoff, jitter, and cancellation support in {lang}.",
        "Implement a streaming NDJSON parser that handles partial chunks and malformed lines safely in {lang}.",
        "Write a rate limiter using the token-bucket algorithm with per-key state cleanup in {lang}.",
        "Implement a topological sort with cycle detection that reports the exact cycle path in {lang}.",
        "Write a binary diff/patch or line-diff utility with clean error handling in {lang}.",
        "Implement a connection pool with health checks, idle timeout, and graceful shutdown in {lang}.",
        "Write a CLI argument + config file loader that merges env vars, YAML/JSON config, and flags in {lang}.",
        "Implement an async worker queue with bounded concurrency, backpressure, and dead-letter handling in {lang}.",
        "Write a deterministic file checksum & deduplication scanner for large directory trees in {lang}.",
    ]
    systems_topics = [
        "Explain how Linux epoll edge-triggered mode differs from level-triggered mode and show a bug caused by forgetting to drain EAGAIN.",
        "Diagnose why a Python FastAPI service leaks memory under high SSE/WebSocket churn and provide a fix.",
        "Explain Android SELinux app_data_file noexec restrictions and safe ways to execute native/script tooling.",
        "How do you debug an OpenSSH ProxyCommand hanging during banner exchange? List exact diagnostic flags and root causes.",
        "Compare Q4_K_M, Q5_K_M, and Q8_0 GGUF quantization for a 7B model running on 11 GB unified mobile RAM with Vulkan.",
        "Explain KV-cache memory math for GQA (28 heads, 4 KV heads, head_dim=128, 28 layers, ctx=8192) in FP16 vs Q8_0.",
        "Write a production systemd/supervisor health-check watchdog script in Bash that restarts a crashed service with backoff.",
        "Explain SQLite WAL mode vs DELETE journal mode for concurrent mobile readers and writers, including PRAGMA settings.",
        "Describe how LoRA (r=16, alpha=32) works mathematically, which linear projections matter most, and how weight merging works.",
        "Explain Vulkan compute shaders vs CPU NEON SIMD for matrix multiplication on mobile SoCs (bandwidth vs compute bound).",
        "How do you prevent race conditions in multi-process file writes on POSIX filesystems? Show atomic write-and-rename.",
        "Debug a PyTorch out-of-memory error during LoRA training on 64 GB HBM and explain activation checkpointing + grad accumulation.",
    ]
    tool_schemas = [
        (
            "You have tools: `read_file(path, start_line, end_line)`, `rg_search(pattern, path)`, `run_tests(cmd)`. "
            "A user reports `TypeError: object NoneType can't be used in 'await' expression` in `api/auth.py` line 84. "
            "Output a JSON object with `plan` (list of steps) and `first_tool_call` (`name`, `arguments`)."
        ),
        (
            "You have tools: `http_get(url)`, `parse_json(raw)`, `db_upsert(table, rows)`. "
            "Design a strict JSON tool-call sequence to sync paginated `/v1/orders?cursor=` records idempotently, handling HTTP 429."
        ),
        (
            "Convert this messy log snippet into strict JSON matching schema "
            "`{service: string, severity: 'error'|'warn'|'info', root_cause: string, action_items: string[]}`:\n"
            "[2026-12-17 10:02:11] ERROR auth-gw: upstream redis 10.0.2.14:6379 ECONNREFUSED after 3 retries; falling back to 503."
        ),
        (
            "A user asks to delete all `.tmp` files older than 7 days in `/data/cache` safely. "
            "Return a JSON tool call `{tool: 'run_command', command: string, dry_run_command: string, risks: string[]}`."
        ),
        (
            "You have `adb_shell(cmd)`, `pull_file(remote, local)`, `logcat_tail(tag, lines)`. "
            "An Android app crashes on startup with `UnsatisfiedLinkError: dlopen failed: library libfoo.so not found`. "
            "Return a JSON diagnostic plan with the exact first 3 tool calls."
        ),
    ]
    debugging_prompts = [
        "Find and fix all bugs in this Python snippet:\n```python\ndef batch_items(items, size=10, out=[]):\n    for i in range(0, len(items), size):\n        out.append(items[i:i+size])\n    return out\n```",
        "Find the concurrency bug and fix it:\n```python\nimport asyncio\ncounter = 0\nasync def inc():\n    global counter\n    val = counter\n    await asyncio.sleep(0)\n    counter = val + 1\n```",
        "Fix the SQL injection and N+1 query issue in this Python snippet:\n```python\ndef get_user_orders(conn, username):\n    u = conn.execute(f\"SELECT id FROM users WHERE name = '{username}'\").fetchone()\n    orders = []\n    for oid in conn.execute(f\"SELECT id FROM orders WHERE user_id = {u[0]}\"):\n        orders.append(conn.execute(f\"SELECT * FROM items WHERE order_id = {oid[0]}\").fetchall())\n    return orders\n```",
        "Explain why `for i in range(3): funcs.append(lambda: i)` prints `2, 2, 2` and show two clean fixes.",
        "Fix this Bash script so it handles filenames with spaces, empty globs, and nonzero exit codes:\n```bash\nfor f in /tmp/logs/*.log; do\n  gzip $f\ndone\n```",
        "Why does `subprocess.run(['pkill', '-f', 'my_worker'])` inside `bash -c 'pkill -f my_worker'` kill itself? Explain and fix.",
    ]
    math_reasoning_prompts = [
        "A model has 7.6B parameters in BF16. How many GB does it take in BF16, FP8, Q5_K_M (~5.5 bpw), and Q4_K_M (~4.8 bpw)? Show step-by-step math.",
        "Prove by induction that the sum of the first n odd positive integers equals n^2.",
        "You have 53.1 card-hours left. Instance A costs 1.0/hr and Instance B costs 0.25/hr. If you run A for 18 hours and B for 24 hours, how many hours remain?",
        "Given an array of integers nums and an integer k, explain and write an O(n) algorithm to find the number of continuous subarrays whose sum equals k.",
        "Design a lock-free or minimal-contention sharded counter in Python/Rust and analyze its cache-line / GIL behavior.",
        "Compare B-trees vs LSM-trees for write-heavy time-series telemetry vs read-heavy key-value lookups.",
    ]

    prompts: list[dict] = []
    idx = 0
    for lang in languages:
        for tmpl in coding_tasks:
            prompts.append({"id": f"code_{idx}", "category": "coding", "prompt": tmpl.format(lang=lang)})
            idx += 1
    for p in systems_topics:
        prompts.append({"id": f"sys_{idx}", "category": "systems", "prompt": p})
        idx += 1
    for p in tool_schemas:
        prompts.append({"id": f"tool_{idx}", "category": "tool_use", "prompt": p})
        idx += 1
    for p in debugging_prompts:
        prompts.append({"id": f"dbg_{idx}", "category": "debugging", "prompt": p})
        idx += 1
    for p in math_reasoning_prompts:
        prompts.append({"id": f"math_{idx}", "category": "reasoning", "prompt": p})
        idx += 1

    # Add ~450 diverse, substantive instructions from local alpaca to upgrade with Qwen3.6-27B
    alpaca_ds = datasets.load_dataset(ALPACA_PATH, split="train")
    rng = random.Random(42)
    indices = list(range(len(alpaca_ds)))
    rng.shuffle(indices)

    alpaca_mix_rows = []
    added_teacher = 0
    for i in indices:
        row = alpaca_ds[i]
        inst = (row.get("instruction") or "").strip()
        inp = (row.get("input") or "").strip()
        out = (row.get("output") or "").strip()
        if len(inst) < 20 or len(out) < 40:
            continue
        user_msg = f"{inst}\n\nInput:\n{inp}" if inp else inst
        if added_teacher < 450 and any(
            kw in user_msg.lower()
            for kw in ("code", "python", "function", "explain", "compare", "algorithm", "sql", "write", "debug", "design", "calculate", "why", "how")
        ):
            prompts.append({"id": f"alp_distill_{i}", "category": "general_upgraded", "prompt": user_msg})
            added_teacher += 1
        elif len(alpaca_mix_rows) < 4000:
            alpaca_mix_rows.append(
                {
                    "id": f"alp_raw_{i}",
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_msg},
                        {"role": "assistant", "content": out},
                    ],
                }
            )
        if added_teacher >= 450 and len(alpaca_mix_rows) >= 4000:
            break

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with ALPACA_JSONL.open("w", encoding="utf-8") as f:
        for r in alpaca_mix_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Prepared {len(prompts)} teacher prompts and {len(alpaca_mix_rows)} general alpaca rows.")
    return prompts


def main() -> None:
    prompts = build_curated_prompts()
    seen: set[str] = set()
    if DISTILL_JSONL.exists():
        with DISTILL_JSONL.open("r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    seen.add(json.loads(line)["id"])
    pending = [p for p in prompts if p["id"] not in seen]
    print(f"Already completed: {len(seen)}, remaining: {len(pending)}")
    if not pending:
        return

    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(TEACHER_PATH, trust_remote_code=True)
    tok.padding_side = "left"
    if tok.pad_token_id is None:
        tok.pad_token_id = tok.eos_token_id

    model = AutoModelForCausalLM.from_pretrained(
        TEACHER_PATH,
        dtype=torch.bfloat16,
        low_cpu_mem_usage=True,
        device_map={"": "npu:0"},
        trust_remote_code=True,
    )
    model.eval()
    print(f"Teacher loaded in {time.time() - t0:.1f}s, HBM={torch_npu.npu.memory_allocated()/1e9:.2f}GB")

    batch_size = int(os.environ.get("TEACHER_BS", "8"))
    max_new_tokens = int(os.environ.get("TEACHER_MAX_TOK", "640"))

    with DISTILL_JSONL.open("a", encoding="utf-8") as f_out:
        for start in range(0, len(pending), batch_size):
            batch = pending[start : start + batch_size]
            texts = []
            for item in batch:
                msgs = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": item["prompt"]},
                ]
                try:
                    t = tok.apply_chat_template(
                        msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False
                    )
                except TypeError:
                    t = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
                texts.append(t)

            enc = tok(texts, return_tensors="pt", padding=True, truncation=True, max_length=1536).to("npu:0")
            in_len = enc["input_ids"].shape[1]
            t_b = time.time()
            with torch.no_grad():
                out = model.generate(
                    **enc,
                    max_new_tokens=max_new_tokens,
                    do_sample=True,
                    temperature=0.6,
                    top_p=0.9,
                    pad_token_id=tok.pad_token_id,
                )
            dt = time.time() - t_b
            gen_toks = 0
            for idx_b, item in enumerate(batch):
                ans_ids = out[idx_b][in_len:]
                gen_toks += int((ans_ids != tok.pad_token_id).sum())
                ans = tok.decode(ans_ids, skip_special_tokens=True).strip()
                if len(ans) < 16:
                    continue
                record = {
                    "id": item["id"],
                    "category": item["category"],
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": item["prompt"]},
                        {"role": "assistant", "content": ans},
                    ],
                }
                f_out.write(json.dumps(record, ensure_ascii=False) + "\n")
            f_out.flush()
            done_cnt = len(seen) + start + len(batch)
            print(
                f"[{done_cnt}/{len(prompts)}] batch={len(batch)} in {dt:.1f}s ({gen_toks/max(dt,0.1):.1f} tok/s)",
                flush=True,
            )


if __name__ == "__main__":
    main()
