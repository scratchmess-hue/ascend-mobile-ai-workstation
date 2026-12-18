"""Offline Local AI Helper Manager — Java 25 ARMv8 NEON GGUF Server + Model Hub + DFIR Context Injector."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "models"
JAVA_DIR = Path(__file__).resolve().parent / "java"
MODELS_DIR.mkdir(parents=True, exist_ok=True)


MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "smollm2-135m-q8",
        "name": "SmolLM2-135M-Instruct (Q8_0)",
        "filename": "SmolLM2-135M-Instruct-Q8_0.gguf",
        "size_mb": 145,
        "arch": "llama",
        "description": "Ultra-fast ~145 MB offline assistant (great for quick mobile chats & summaries).",
        "url": "https://huggingface.co/bartowski/SmolLM2-135M-Instruct-GGUF/resolve/main/SmolLM2-135M-Instruct-Q8_0.gguf",
    },
    {
        "id": "smollm2-360m-q8",
        "name": "SmolLM2-360M-Instruct (Q8_0)",
        "filename": "SmolLM2-360M-Instruct-Q8_0.gguf",
        "size_mb": 386,
        "arch": "llama",
        "description": "Balanced ~386 MB offline instruct model with stronger reasoning.",
        "url": "https://huggingface.co/bartowski/SmolLM2-360M-Instruct-GGUF/resolve/main/SmolLM2-360M-Instruct-Q8_0.gguf",
    },
    {
        "id": "qwen2.5-0.5b-q8",
        "name": "Qwen2.5-0.5B-Instruct (Q8_0)",
        "filename": "qwen2.5-0.5b-instruct-q8_0.gguf",
        "size_mb": 531,
        "arch": "qwen2",
        "description": "Strong ~531 MB technical/coding/DFIR Q&A model (Qwen2.5 architecture).",
        "url": "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q8_0.gguf",
    },
    {
        "id": "llama-3.2-1b-q4",
        "name": "Llama-3.2-1B-Instruct (Q4_0)",
        "filename": "Llama-3.2-1B-Instruct-Q4_0.gguf",
        "size_mb": 770,
        "arch": "llama",
        "description": "Rich 1B parameter mobile LLM quantized to Q4_0 (~770 MB).",
        "url": "https://huggingface.co/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/main/Llama-3.2-1B-Instruct-Q4_0.gguf",
    },
]


def _ensure_java_compiled() -> None:
    cls = JAVA_DIR / "LocalGgufEngine.class"
    src = JAVA_DIR / "LocalGgufEngine.java"
    if not cls.exists() or src.stat().st_mtime > cls.stat().st_mtime:
        subprocess.run(
            ["javac", "--add-modules", "jdk.incubator.vector", "-d", str(JAVA_DIR), str(src)],
            check=True,
            timeout=30,
        )


def list_local_models() -> list[dict[str, Any]]:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for p in sorted(MODELS_DIR.glob("*.gguf")):
        items.append(
            {
                "filename": p.name,
                "path": str(p),
                "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
                "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
            }
        )
    return items


def build_studio_context(state: dict[str, Any], radio_state: dict[str, Any] | None = None) -> str:
    """Summarize live DFIR, Metadata, PCAP, and 5G/Radio findings into a concise offline AI prompt prefix."""
    parts = ["Current Pocket DFIR Studio Context (Snapdragon 7s Gen 2 / Android 16):"]
    if state.get("carve"):
        c = state["carve"]
        parts.append(
            f"- Disk Image {c['filename']} ({c['size_mb']} MB): {c['carving']['total_carved']} carved files, "
            f"{len(c['hidden_containers'])} high-entropy hidden regions, GPU entropy {c['gpu_entropy']['throughput_mb_s']} MB/s."
        )
    if state.get("image"):
        im = state["image"]
        parts.append(
            f"- Image {im['filename']}: LSB stego={im['steganography']['stego_detected']}, "
            f"payload={im['steganography'].get('extracted_lsb_payload')}, splice_tiles={im['splice_analysis'].get('anomalous_tile_count', 0)}."
        )
    if state.get("sqlite"):
        sq = state["sqlite"]
        parts.append(f"- SQLite {sq['filename']}: {sq['recovered_deleted_count']} deleted/freelist/WAL records recovered.")
    if state.get("apk"):
        ap = state["apk"]
        parts.append(f"- APK {ap['filename']}: risk={ap['risk_score']}/100, perms={len(ap['permissions'])}, urls={ap['iocs']['urls'][:3]}.")
    if state.get("pcap"):
        pc = state["pcap"]
        parts.append(f"- PCAP {pc['filename']}: {pc['total_packets']} pkts, beacons={len(pc['beacon_alerts'])}, dns_tunnels={len(pc['dns_tunnel_alerts'])}, tls_sni={len(pc.get('tls_sessions', []))}.")
    if state.get("binary_report"):
        bn = state["binary_report"]
        parts.append(
            f"- Binary {bn['filename']} ({bn['format']} {bn.get('arch', '')}): "
            f"risk={bn.get('risk_score', 0)}/100, sections={len(bn.get('sections', []))}, "
            f"imports={len(bn.get('imports', []))}, warnings={len(bn.get('warnings', []))}."
        )
    if state.get("metadata_report"):
        md = state["metadata_report"]
        gps = md.get("gps", {})
        parts.append(f"- Metadata {md['filename']} ({md['format']}): fields={len(md.get('fields', {}))}, gps=({gps.get('latitude')},{gps.get('longitude')}).")
    if radio_state:
        s0 = radio_state.get("slots", [{}])[0]
        parts.append(
            f"- Live Radio: operator={s0.get('operator')}, RAT={s0.get('rat')} ({s0.get('generation')}), "
            f"baseband={radio_state.get('baseband')}, eSIM_slot={radio_state.get('esim_slot_id')}."
        )
    return "\n".join(parts)


class OfflineAiManager:
    """Manages a single persistent Java 25 NEON GGUF engine process + background Hugging Face downloads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self.loaded_model: str | None = None
        self.model_meta: dict[str, Any] = {}
        self.download_state: dict[str, Any] = {"active": False}

    def status(self) -> dict[str, Any]:
        alive = self._proc is not None and self._proc.poll() is None
        if not alive:
            self.loaded_model = None
        return {
            "engine": "Java 25 ARMv8 NEON SIMD (jdk.incubator.vector) GGUF Engine",
            "loaded": alive,
            "loaded_model": self.loaded_model,
            "model_meta": self.model_meta if alive else {},
            "local_models": list_local_models(),
            "catalog": MODEL_CATALOG,
            "download": self.download_state,
        }

    def unload(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    if self._proc.poll() is None and self._proc.stdin:
                        self._proc.stdin.write('{"cmd":"quit"}\n')
                        self._proc.stdin.flush()
                        self._proc.wait(timeout=3)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None
            self.loaded_model = None
            self.model_meta = {}

    def load_model(self, filename: str) -> dict[str, Any]:
        safe = Path(filename).name
        target = (MODELS_DIR / safe).resolve()
        if MODELS_DIR.resolve() not in target.parents or not target.exists():
            raise FileNotFoundError(f"Model not found in models/: {safe}")

        _ensure_java_compiled()
        self.unload()

        with self._lock:
            cmd = [
                "java",
                "--add-modules",
                "jdk.incubator.vector",
                "-Xmx1536m",
                "-cp",
                str(JAVA_DIR),
                "LocalGgufEngine",
                str(target),
                "--serve",
            ]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            ready_line = proc.stdout.readline().strip()
            if not ready_line:
                err = (proc.stderr.read() if proc.stderr else "")[:600]
                proc.kill()
                raise RuntimeError(f"GGUF engine failed to load {safe}: {err}")
            meta = json.loads(ready_line)
            if meta.get("status") != "ready":
                proc.kill()
                raise RuntimeError(f"Unexpected GGUF init response: {meta}")
            self._proc = proc
            self.loaded_model = safe
            self.model_meta = meta
            return {"loaded": True, "model": safe, "meta": meta}

    def chat(
        self,
        prompt: str,
        *,
        system: str = "You are a concise offline mobile DFIR, metadata, and 5G assistant.",
        max_tokens: int = 128,
        temperature: float = 0.5,
    ) -> dict[str, Any]:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                raise RuntimeError("No local GGUF model loaded. Load a model from models/ first.")
            assert self._proc.stdin is not None and self._proc.stdout is not None
            req = json.dumps(
                {
                    "prompt": prompt,
                    "system": system,
                    "max_tokens": max(8, min(int(max_tokens), 512)),
                    "temperature": float(temperature),
                },
                ensure_ascii=True,
                separators=(",", ":"),
            )
            self._proc.stdin.write(req + "\n")
            self._proc.stdin.flush()
            resp_line = self._proc.stdout.readline().strip()
            if not resp_line:
                err = (self._proc.stderr.read() if self._proc.stderr else "")[:500]
                raise RuntimeError(f"GGUF inference process exited unexpectedly: {err}")
            data = json.loads(resp_line)
            data["model"] = self.loaded_model
            return data

    def start_download(self, model_id: str) -> dict[str, Any]:
        entry = next((m for m in MODEL_CATALOG if m["id"] == model_id), None)
        if not entry:
            raise ValueError(f"Unknown catalog model_id: {model_id}")
        if self.download_state.get("active"):
            return self.download_state

        dest = MODELS_DIR / entry["filename"]
        if dest.exists() and dest.stat().st_size > 1_000_000:
            self.download_state = {"active": False, "status": "done", "filename": entry["filename"], "percent": 100.0}
            return self.download_state

        self.download_state = {
            "active": True,
            "status": "downloading",
            "model_id": model_id,
            "filename": entry["filename"],
            "downloaded_mb": 0.0,
            "total_mb": float(entry["size_mb"]),
            "percent": 0.0,
            "error": None,
        }

        def _worker() -> None:
            tmp = dest.with_suffix(".gguf.part")
            try:
                with httpx.stream("GET", entry["url"], follow_redirects=True, timeout=60.0) as r:
                    r.raise_for_status()
                    total = int(r.headers.get("content-length") or 0)
                    if total > 0:
                        self.download_state["total_mb"] = round(total / (1024 * 1024), 1)
                    written = 0
                    with tmp.open("wb") as f:
                        for chunk in r.iter_bytes(chunk_size=262144):
                            f.write(chunk)
                            written += len(chunk)
                            mb = written / (1024 * 1024)
                            self.download_state["downloaded_mb"] = round(mb, 1)
                            if total > 0:
                                self.download_state["percent"] = round((written / total) * 100.0, 1)
                tmp.replace(dest)
                self.download_state.update({"active": False, "status": "done", "percent": 100.0})
            except Exception as exc:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
                self.download_state.update({"active": False, "status": "error", "error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()
        return self.download_state


# --- Tiny Valid Q8_0 GGUF Generator (Offline Zero-Download Engine Verification) ---

def _pack_gguf_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def _quantize_q8_0(arr: np.ndarray) -> bytes:
    flat = np.ascontiguousarray(arr, dtype=np.float32).reshape(-1, 32)
    out = bytearray()
    for blk in flat:
        amax = float(np.max(np.abs(blk)))
        scale = amax / 127.0 if amax > 0 else 1.0
        q = np.clip(np.round(blk / scale), -127, 127).astype(np.int8)
        out += np.float16(scale).tobytes() + q.tobytes()
    return bytes(out)


def create_tiny_selftest_gguf(out_path: Path | None = None) -> Path:
    """Create a 100% valid tiny 1-layer Llama Q8_0 GGUF (~40 KB) to verify Java 25 NEON inference offline."""
    dest = out_path or (MODELS_DIR / "tiny_selftest_q8_0.gguf")
    dim, hidden, n_heads, n_kv, vocab = 32, 64, 4, 2, 64
    rng = np.random.default_rng(7)

    tokens = ["<|endoftext|>", "<|im_start|>", "<|im_end|>", " ", "hello", "dfir", "5g", "ok", "local", "ai", "adreno", "neon"]
    while len(tokens) < vocab:
        tokens.append(f"t{len(tokens)}")

    kvs: list[bytes] = []
    def add_str(k: str, v: str) -> None:
        kvs.append(_pack_gguf_str(k) + struct.pack("<I", 8) + _pack_gguf_str(v))
    def add_u32(k: str, v: int) -> None:
        kvs.append(_pack_gguf_str(k) + struct.pack("<II", 4, v))
    def add_f32(k: str, v: float) -> None:
        kvs.append(_pack_gguf_str(k) + struct.pack("<If", 6, v))
    def add_str_arr(k: str, arr: list[str]) -> None:
        kvs.append(_pack_gguf_str(k) + struct.pack("<IIQ", 9, 8, len(arr)) + b"".join(_pack_gguf_str(x) for x in arr))

    add_str("general.architecture", "llama")
    add_u32("llama.block_count", 1)
    add_u32("llama.embedding_length", dim)
    add_u32("llama.feed_forward_length", hidden)
    add_u32("llama.attention.head_count", n_heads)
    add_u32("llama.attention.head_count_kv", n_kv)
    add_u32("llama.context_length", 128)
    add_f32("llama.attention.layer_norm_rms_epsilon", 1e-5)
    add_f32("llama.rope.freq_base", 10000.0)
    add_str("tokenizer.ggml.model", "llama")
    add_u32("tokenizer.ggml.bos_token_id", 1)
    add_u32("tokenizer.ggml.eos_token_id", 0)
    add_str_arr("tokenizer.ggml.tokens", tokens)

    kv_dim = (dim // n_heads) * n_kv
    tensor_specs = [
        ("token_embd.weight", (dim, vocab), 8, _quantize_q8_0(rng.normal(0, 0.1, (vocab, dim)))),
        ("output_norm.weight", (dim,), 0, np.ones(dim, dtype=np.float32).tobytes()),
        ("blk.0.attn_norm.weight", (dim,), 0, np.ones(dim, dtype=np.float32).tobytes()),
        ("blk.0.attn_q.weight", (dim, dim), 8, _quantize_q8_0(rng.normal(0, 0.08, (dim, dim)))),
        ("blk.0.attn_k.weight", (dim, kv_dim), 8, _quantize_q8_0(rng.normal(0, 0.08, (kv_dim, dim)))),
        ("blk.0.attn_v.weight", (dim, kv_dim), 8, _quantize_q8_0(rng.normal(0, 0.08, (kv_dim, dim)))),
        ("blk.0.attn_output.weight", (dim, dim), 8, _quantize_q8_0(rng.normal(0, 0.08, (dim, dim)))),
        ("blk.0.ffn_norm.weight", (dim,), 0, np.ones(dim, dtype=np.float32).tobytes()),
        ("blk.0.ffn_gate.weight", (dim, hidden), 8, _quantize_q8_0(rng.normal(0, 0.08, (hidden, dim)))),
        ("blk.0.ffn_up.weight", (dim, hidden), 8, _quantize_q8_0(rng.normal(0, 0.08, (hidden, dim)))),
        ("blk.0.ffn_down.weight", (hidden, dim), 8, _quantize_q8_0(rng.normal(0, 0.08, (dim, hidden)))),
    ]

    t_headers = bytearray()
    t_data = bytearray()
    for name, dims, gtype, blob in tensor_specs:
        # Pad each tensor offset to 32-byte alignment
        pad = (-len(t_data)) % 32
        t_data += b"\x00" * pad
        off = len(t_data)
        t_data += blob
        t_headers += _pack_gguf_str(name) + struct.pack("<I", len(dims))
        for d in dims:
            t_headers += struct.pack("<Q", d)
        t_headers += struct.pack("<IQ", gtype, off)

    header = bytearray(struct.pack("<IIQQ", 0x46554747, 3, len(tensor_specs), len(kvs)))
    for kv in kvs:
        header += kv
    header += t_headers
    pad_hdr = (-len(header)) % 32
    header += b"\x00" * pad_hdr

    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(bytes(header) + bytes(t_data))
    return dest


_AI_MGR: OfflineAiManager | None = None


def get_ai_manager() -> OfflineAiManager:
    global _AI_MGR
    if _AI_MGR is None:
        _AI_MGR = OfflineAiManager()
    return _AI_MGR
