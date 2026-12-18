#!/usr/bin/env python3
"""LoRA SFT on Ascend 910B3, merge weights, and export Q4_K_M GGUF."""

from __future__ import annotations

import json
import os
import random
import subprocess
import time
from pathlib import Path

import torch
import torch_npu  # noqa: F401
from datasets import Dataset
from peft import LoraConfig, get_peft_model
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    DataCollatorForSeq2Seq,
    Trainer,
    TrainingArguments,
)

INSTRUCT_PATH = Path("/workspace/models/Qwen2.5-7B-Instruct")
BASE_FALLBACK = Path("/workspace/shared_assets/models/Qwen/Qwen2.5-7B")
COOK_DIR = Path("/workspace/cook")
DISTILL_JSONL = COOK_DIR / "distill_train.jsonl"
ALPACA_JSONL = COOK_DIR / "alpaca_mix.jsonl"
CKPT_DIR = COOK_DIR / "checkpoints"
MERGED_DIR = COOK_DIR / "merged_model"
F16_GGUF = COOK_DIR / "ascend-qwen2.5-7b-f16.gguf"
Q4_GGUF = COOK_DIR / "ascend-qwen2.5-7b-Q4_K_M.gguf"

CHATML_TEMPLATE = (
    "{% for message in messages %}"
    "{{'<|im_start|>' + message['role'] + '\n' + message['content'] + '<|im_end|>' + '\n'}}"
    "{% endfor %}"
    "{% if add_generation_prompt %}{{'<|im_start|>assistant\n'}}{% endif %}"
)


def load_rows() -> list[dict]:
    rows: list[dict] = []
    if DISTILL_JSONL.exists():
        distill = [json.loads(l) for l in DISTILL_JSONL.open("r", encoding="utf-8") if l.strip()]
        # Oversample teacher-distilled coding/reasoning/tool-use 3x
        rows.extend(distill * 3)
        print(f"Loaded {len(distill)} teacher-distilled rows (x3 = {len(distill)*3})")
    if ALPACA_JSONL.exists():
        alp = [json.loads(l) for l in ALPACA_JSONL.open("r", encoding="utf-8") if l.strip()]
        rows.extend(alp)
        print(f"Loaded {len(alp)} general instruction rows")
    if not rows:
        raise RuntimeError("No training JSONL files found in /workspace/cook/")
    rng = random.Random(42)
    rng.shuffle(rows)
    return rows


def tokenize_with_assistant_mask(example: dict, tok: AutoTokenizer, max_len: int = 1536) -> dict:
    msgs = example["messages"]
    prompt_msgs = msgs[:-1]
    prompt_str = tok.apply_chat_template(prompt_msgs, tokenize=False, add_generation_prompt=True)
    full_str = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False)

    prompt_ids = tok(prompt_str, add_special_tokens=False)["input_ids"]
    full_ids = tok(full_str, add_special_tokens=False, truncation=True, max_length=max_len)["input_ids"]
    if len(full_ids) < max_len and full_ids[-1] != tok.eos_token_id:
        full_ids.append(tok.eos_token_id)

    mask_len = min(len(prompt_ids), len(full_ids))
    labels = [-100] * mask_len + full_ids[mask_len:]
    return {
        "input_ids": full_ids,
        "attention_mask": [1] * len(full_ids),
        "labels": labels,
    }


def main() -> None:
    model_path = str(INSTRUCT_PATH if (INSTRUCT_PATH / "config.json").exists() else BASE_FALLBACK)
    print(f"Using student foundation: {model_path}")

    tok = AutoTokenizer.from_pretrained(model_path)
    if not tok.chat_template:
        tok.chat_template = CHATML_TEMPLATE
    if tok.pad_token_id is None:
        tok.pad_token_id = tok.eos_token_id

    raw_rows = load_rows()
    ds = Dataset.from_list(raw_rows)
    max_len = int(os.environ.get("MAX_SEQ_LEN", "1536"))
    ds = ds.map(
        lambda ex: tokenize_with_assistant_mask(ex, tok, max_len=max_len),
        remove_columns=ds.column_names,
        num_proc=4,
    )
    ds = ds.filter(lambda ex: any(l != -100 for l in ex["labels"]))
    print(f"Tokenized dataset rows: {len(ds)}")

    t0 = time.time()
    model = AutoModelForCausalLM.from_pretrained(
        model_path,
        dtype=torch.bfloat16,
        low_cpu_mem_usage=True,
        device_map={"": "npu:0"},
    )
    model.config.use_cache = False
    model.enable_input_require_grads()
    model.gradient_checkpointing_enable()

    lora_cfg = LoraConfig(
        r=32,
        lora_alpha=64,
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()
    print(f"Model ready in {time.time() - t0:.1f}s, HBM={torch_npu.npu.memory_allocated()/1e9:.2f}GB")

    epochs = float(os.environ.get("EPOCHS", "2"))
    args = TrainingArguments(
        output_dir=str(CKPT_DIR),
        num_train_epochs=epochs,
        per_device_train_batch_size=2,
        gradient_accumulation_steps=8,
        learning_rate=1.5e-4,
        lr_scheduler_type="cosine",
        warmup_steps=30,
        weight_decay=0.01,
        bf16=True,
        logging_steps=5,
        save_strategy="steps",
        save_steps=100,
        save_total_limit=2,
        dataloader_num_workers=2,
        report_to="none",
        remove_unused_columns=False,
    )

    collator = DataCollatorForSeq2Seq(tok, pad_to_multiple_of=8, label_pad_token_id=-100)
    trainer = Trainer(
        model=model,
        args=args,
        train_dataset=ds,
        data_collator=collator,
    )

    resume_ckpt = None
    if CKPT_DIR.exists():
        ckpts = sorted(CKPT_DIR.glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[-1]))
        if ckpts:
            resume_ckpt = str(ckpts[-1])
            print(f"Resuming from {resume_ckpt}")

    trainer.train(resume_from_checkpoint=resume_ckpt)
    print("Training complete! Merging LoRA weights...")

    merged = model.merge_and_unload()
    MERGED_DIR.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(str(MERGED_DIR), safe_serialization=True)
    tok.save_pretrained(str(MERGED_DIR))
    print(f"Merged HF model saved to {MERGED_DIR}")

    del trainer, merged, model
    torch_npu.npu.empty_cache()

    print("Converting merged HF model to F16 GGUF...")
    subprocess.run(
        [
            "/workspace/venv/bin/python3",
            "/workspace/llama.cpp/convert_hf_to_gguf.py",
            str(MERGED_DIR),
            "--outfile",
            str(F16_GGUF),
            "--outtype",
            "f16",
        ],
        check=True,
    )

    print("Quantizing to Q4_K_M GGUF...")
    subprocess.run(
        [
            "/workspace/llama.cpp/build/bin/llama-quantize",
            str(F16_GGUF),
            str(Q4_GGUF),
            "Q4_K_M",
        ],
        check=True,
    )
    if Q4_GGUF.exists() and Q4_GGUF.stat().st_size > 1_000_000_000:
        F16_GGUF.unlink(missing_ok=True)
        print(f"SUCCESS: {Q4_GGUF} ({Q4_GGUF.stat().st_size / 1e9:.2f} GB)")


if __name__ == "__main__":
    main()
