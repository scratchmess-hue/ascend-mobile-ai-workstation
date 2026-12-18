"""Multi-core ARMv8 file carver + Adreno 710 GPU entropy anomaly & hidden-container scanner."""

from __future__ import annotations

import hashlib
import os
import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from dfir_studio.gpu_engine import get_gpu_engine
from dfir_studio.telemetry import pin_cpu_cluster, snapshot_telemetry


SIGNATURES: list[dict[str, Any]] = [
    {"type": "PNG", "ext": "png", "magic": b"\x89PNG\r\n\x1a\n"},
    {"type": "JPEG", "ext": "jpg", "magic": b"\xff\xd8\xff"},
    {"type": "PDF", "ext": "pdf", "magic": b"%PDF-"},
    {"type": "SQLITE3", "ext": "db", "magic": b"SQLite format 3\x00"},
    {"type": "ZIP_APK", "ext": "zip", "magic": b"PK\x03\x04"},
    {"type": "ELF", "ext": "elf", "magic": b"\x7fELF"},
    {"type": "DEX", "ext": "dex", "magic": b"dex\n03"},
]


def _find_end_offset(data: bytes, sig_type: str, start: int, max_size: int = 8 * 1024 * 1024) -> int | None:
    """Determine realistic artifact end offset from format structure/trailers."""
    limit = min(len(data), start + max_size)
    if sig_type == "PNG":
        # Walk PNG chunks cleanly to IEND + 4-byte CRC
        pos = start + 8
        while pos + 12 <= limit:
            clen = struct.unpack(">I", data[pos : pos + 4])[0]
            ctype = data[pos + 4 : pos + 8]
            next_pos = pos + 12 + clen
            if next_pos > limit:
                return None
            if ctype == b"IEND":
                return next_pos
            pos = next_pos
        return None

    if sig_type == "JPEG":
        eoi = data.find(b"\xff\xd9", start + 3, limit)
        return (eoi + 2) if eoi != -1 else None

    if sig_type == "PDF":
        eof = data.find(b"%%EOF", start + 5, limit)
        if eof == -1:
            return None
        end = eof + 5
        while end < limit and data[end : end + 1] in (b"\r", b"\n"):
            end += 1
        return end

    if sig_type == "SQLITE3":
        if start + 100 > len(data):
            return None
        page_size = struct.unpack(">H", data[start + 16 : start + 18])[0]
        if page_size == 1:
            page_size = 65536
        if page_size < 512 or (page_size & (page_size - 1)) != 0:
            return None
        page_count = struct.unpack(">I", data[start + 28 : start + 32])[0]
        if page_count == 0 or page_count > 65536:
            return None
        total = page_size * page_count
        return min(len(data), start + total) if total <= max_size else None

    if sig_type == "ZIP_APK":
        eocd = data.find(b"PK\x05\x06", start + 30, limit)
        if eocd == -1 or eocd + 22 > len(data):
            return None
        comment_len = struct.unpack("<H", data[eocd + 20 : eocd + 22])[0]
        end = eocd + 22 + comment_len
        return end if end <= limit else None

    if sig_type == "DEX":
        if start + 36 > len(data):
            return None
        file_size = struct.unpack("<I", data[start + 32 : start + 36])[0]
        if 112 <= file_size <= max_size and start + file_size <= len(data):
            return start + file_size
        return None

    if sig_type == "ELF":
        # Conservative carve up to 256 KB or next zero-run boundary for demo/raw blobs
        if start + 64 > len(data):
            return None
        ei_class = data[start + 4]
        if ei_class not in (1, 2):
            return None
        end = min(len(data), start + 65536)
        zrun = data.find(b"\x00" * 512, start + 64, end)
        return zrun if zrun != -1 else min(len(data), start + 4096)

    return None


def _hash_bytes(blob: bytes) -> dict[str, str]:
    """Compute hardware-accelerated SHA-256 and CRC32 for chain of custody."""
    return {
        "sha256": hashlib.sha256(blob).hexdigest(),
        "crc32": f"{zlib.crc32(blob) & 0xFFFFFFFF:08x}",
    }


def _scan_signature(data: bytes, sig: dict[str, Any]) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    magic: bytes = sig["magic"]
    pos = 0
    while True:
        idx = data.find(magic, pos)
        if idx == -1:
            break
        end = _find_end_offset(data, sig["type"], idx)
        if end and end > idx + len(magic):
            hits.append(
                {
                    "type": sig["type"],
                    "ext": sig["ext"],
                    "offset": idx,
                    "end_offset": end,
                    "size_bytes": end - idx,
                }
            )
            pos = end
        else:
            pos = idx + len(magic)
    return hits


def detect_high_entropy_regions(
    metrics: np.ndarray,
    carved_ranges: list[tuple[int, int]],
    block_size: int = 4096,
    entropy_threshold: float = 7.75,
    min_blocks: int = 4,
) -> list[dict[str, Any]]:
    """Identify contiguous high-entropy regions (encrypted containers / packed blobs) outside known carved files."""
    if len(metrics) == 0:
        return []
    ent = metrics[:, 0]
    chi2 = metrics[:, 1]
    regions: list[dict[str, Any]] = []
    in_run = False
    run_start = 0

    def _is_covered(offset: int) -> bool:
        for s, e in carved_ranges:
            if s <= offset < e:
                return True
        return False

    for i in range(len(ent)):
        is_high = bool(ent[i] >= entropy_threshold and chi2[i] < 450.0)
        if is_high and not in_run:
            in_run = True
            run_start = i
        elif not is_high and in_run:
            in_run = False
            if i - run_start >= min_blocks:
                s_off = run_start * block_size
                e_off = i * block_size
                uncovered = not _is_covered(s_off)
                regions.append(
                    {
                        "offset": s_off,
                        "end_offset": e_off,
                        "size_bytes": e_off - s_off,
                        "blocks": i - run_start,
                        "avg_entropy": round(float(np.mean(ent[run_start:i])), 4),
                        "avg_chi2": round(float(np.mean(chi2[run_start:i])), 1),
                        "in_unallocated_space": uncovered,
                        "classification": (
                            "Suspected Encrypted Volume / Hidden Container (Slack/Unallocated)"
                            if uncovered
                            else "High-Entropy Compressed/Encrypted Embedded Artifact"
                        ),
                    }
                )
    if in_run and len(ent) - run_start >= min_blocks:
        s_off = run_start * block_size
        e_off = len(ent) * block_size
        uncovered = not _is_covered(s_off)
        regions.append(
            {
                "offset": s_off,
                "end_offset": e_off,
                "size_bytes": e_off - s_off,
                "blocks": len(ent) - run_start,
                "avg_entropy": round(float(np.mean(ent[run_start:])), 4),
                "avg_chi2": round(float(np.mean(chi2[run_start:])), 1),
                "in_unallocated_space": uncovered,
                "classification": (
                    "Suspected Encrypted Volume / Hidden Container (Slack/Unallocated)"
                    if uncovered
                    else "High-Entropy Compressed/Encrypted Embedded Artifact"
                ),
            }
        )
    return regions


def analyze_binary_image(
    file_path: str | Path,
    carve_out_dir: str | Path | None = None,
    run_cpu_compare: bool = False,
) -> dict[str, Any]:
    """Run full GPU entropy profiling + multi-core ARMv8 file carving + chain-of-custody hashing."""
    path = Path(file_path)
    data = path.read_bytes()
    t_total = time.perf_counter()

    # 1. Hardware-accelerated SHA-256 & CRC32 of whole evidence image
    t_hash = time.perf_counter()
    image_hashes = _hash_bytes(data)
    hash_ms = round((time.perf_counter() - t_hash) * 1000.0, 2)
    hash_mb_s = round((len(data) / (1024 * 1024)) / max((time.perf_counter() - t_hash), 1e-9), 1)

    # 2. Adreno 710 GPU 4 KB block entropy & chi-square scan
    eng = get_gpu_engine()
    gpu_res = eng.compute_block_entropy(data)
    metrics: np.ndarray = gpu_res["metrics"]

    # Optional big.LITTLE CPU benchmark comparison
    benchmark: dict[str, Any] = {
        "gpu_ms": gpu_res["elapsed_ms"],
        "gpu_mb_s": gpu_res["throughput_mb_s"],
        "gpu_backend": gpu_res["backend"],
    }
    if run_cpu_compare and len(data) > 0:
        padded_len = gpu_res["num_blocks"] * 4096
        arr = np.zeros(padded_len, dtype=np.uint8)
        arr[: len(data)] = np.frombuffer(data, dtype=np.uint8)
        with pin_cpu_cluster("big"):
            big_res = eng._compute_block_entropy_cpu(arr, len(data))
        with pin_cpu_cluster("little"):
            lit_res = eng._compute_block_entropy_cpu(arr, len(data))
        benchmark.update(
            {
                "cpu_big_ms": big_res["elapsed_ms"],
                "cpu_big_mb_s": big_res["throughput_mb_s"],
                "cpu_little_ms": lit_res["elapsed_ms"],
                "cpu_little_mb_s": lit_res["throughput_mb_s"],
                "speedup_vs_big": round(big_res["elapsed_ms"] / max(gpu_res["elapsed_ms"], 0.01), 2),
                "speedup_vs_little": round(lit_res["elapsed_ms"] / max(gpu_res["elapsed_ms"], 0.01), 2),
                "max_entropy_diff": float(np.max(np.abs(metrics[:, 0] - big_res["metrics"][:, 0]))),
            }
        )

    # 3. Parallel signature carving pinned to Cortex-A78 big cores
    t_carve = time.perf_counter()
    carved: list[dict[str, Any]] = []
    with pin_cpu_cluster("big"):
        with ThreadPoolExecutor(max_workers=4) as ex:
            for sig_hits in ex.map(lambda s: _scan_signature(data, s), SIGNATURES):
                carved.extend(sig_hits)
    carved.sort(key=lambda x: x["offset"])

    # Deduplicate nested hits cleanly (keep outer ZIP/APK over inner entries, keep distinct artifacts)
    filtered: list[dict[str, Any]] = []
    for item in carved:
        overlaps = any(
            prev["offset"] <= item["offset"] and item["end_offset"] <= prev["end_offset"]
            and prev["type"] == item["type"]
            for prev in filtered
        )
        if not overlaps:
            filtered.append(item)

    out_dir = Path(carve_out_dir) if carve_out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    for idx, item in enumerate(filtered, start=1):
        blob = data[item["offset"] : item["end_offset"]]
        h = _hash_bytes(blob)
        item["id"] = f"carved_{idx:03d}"
        item["filename"] = f"carved_{idx:03d}_{item['type'].lower()}_0x{item['offset']:x}.{item['ext']}"
        item["sha256"] = h["sha256"]
        item["crc32"] = h["crc32"]
        # Calculate artifact mean entropy from GPU metrics
        b0 = item["offset"] // 4096
        b1 = max(b0 + 1, (item["end_offset"] + 4095) // 4096)
        item["avg_entropy"] = round(float(np.mean(metrics[b0:b1, 0])), 3) if len(metrics) else 0.0
        if out_dir:
            dest = out_dir / item["filename"]
            dest.write_bytes(blob)
            item["saved_path"] = str(dest)

    carve_ms = round((time.perf_counter() - t_carve) * 1000.0, 2)

    # 4. Detect hidden high-entropy containers / encrypted blobs
    carved_ranges = [(c["offset"], c["end_offset"]) for c in filtered]
    anomalies = detect_high_entropy_regions(metrics, carved_ranges)

    # Downsample entropy profile to <= 256 points for crisp mobile UI sparkline chart
    n_b = len(metrics)
    step = max(1, n_b // 256)
    profile = []
    for i in range(0, n_b, step):
        sl = metrics[i : i + step]
        profile.append(
            {
                "offset": i * 4096,
                "entropy": round(float(np.max(sl[:, 0])), 3),
                "mean_entropy": round(float(np.mean(sl[:, 0])), 3),
                "chi2": round(float(np.min(sl[:, 1])), 1),
                "zero_ratio": round(float(np.mean(sl[:, 2])), 3),
                "printable_ratio": round(float(np.mean(sl[:, 3])), 3),
            }
        )

    return {
        "file": str(path),
        "filename": path.name,
        "size_bytes": len(data),
        "size_mb": round(len(data) / (1024 * 1024), 2),
        "chain_of_custody": {
            "sha256": image_hashes["sha256"],
            "crc32": image_hashes["crc32"],
            "hash_ms": hash_ms,
            "hash_mb_s": hash_mb_s,
        },
        "gpu_entropy": {
            "backend": gpu_res["backend"],
            "block_size": 4096,
            "num_blocks": n_b,
            "elapsed_ms": gpu_res["elapsed_ms"],
            "throughput_mb_s": gpu_res["throughput_mb_s"],
            "mean_entropy": round(float(np.mean(metrics[:, 0])), 3) if n_b else 0.0,
            "max_entropy": round(float(np.max(metrics[:, 0])), 3) if n_b else 0.0,
            "high_entropy_blocks": int(np.sum(metrics[:, 0] >= 7.75)) if n_b else 0,
            "zero_blocks": int(np.sum(metrics[:, 2] >= 0.99)) if n_b else 0,
            "profile": profile,
        },
        "carving": {
            "elapsed_ms": carve_ms,
            "total_carved": len(filtered),
            "artifacts": filtered,
        },
        "hidden_containers": anomalies,
        "benchmark": benchmark,
        "total_elapsed_ms": round((time.perf_counter() - t_total) * 1000.0, 2),
        "telemetry": snapshot_telemetry(),
    }
