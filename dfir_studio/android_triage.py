"""Android APK / ZIP Artifact Static Triage (Adreno 710 GPU Entropy + IOC/Permission Scanner) & Super-Timeline."""

from __future__ import annotations

import hashlib
import re
import time
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from dfir_studio.gpu_engine import get_gpu_engine


URL_RE = re.compile(rb"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{6,160}")
IP_RE = re.compile(rb"\b(?:\d{1,3}\.){3}\d{1,3}\b")
PERM_RE = re.compile(rb"android\.permission\.[A-Z0-9_]{3,50}")
SUSPICIOUS_API_RE = re.compile(
    rb"(?:DexClassLoader|Runtime\.getRuntime|su\x00|/system/bin/su|AccessibilityService|READ_SMS|RECEIVE_BOOT_COMPLETED|DevicePolicyManager|Cipher\.getInstance)"
)


def _extract_utf16_and_ascii(blob: bytes) -> bytes:
    """Android binary XML (AXML) stores strings in UTF-16LE or UTF-8; fold UTF-16LE ASCII runs for regex matching."""
    utf16_ascii = re.findall(rb"(?:[\x20-\x7e]\x00){4,}", blob)
    folded = b"\n".join(m[::2] for m in utf16_ascii)
    return blob + b"\n" + folded


def analyze_apk_archive(file_path: str | Path) -> dict[str, Any]:
    """Inspect a user-supplied APK/ZIP archive: permissions, IOCs, native libs, and Adreno GPU entropy."""
    path = Path(file_path)
    t0 = time.perf_counter()
    raw_file = path.read_bytes()
    file_sha256 = hashlib.sha256(raw_file).hexdigest()

    eng = get_gpu_engine()
    entries: list[dict[str, Any]] = []
    permissions: set[str] = set()
    urls: set[str] = set()
    ips: set[str] = set()
    suspicious_hits: set[str] = set()
    certificates: list[str] = []
    native_libs: list[dict[str, Any]] = []
    dex_files: list[dict[str, Any]] = []

    with zipfile.ZipFile(path, "r") as zf:
        infos = zf.infolist()
        for zi in infos:
            name = zi.filename
            data = zf.read(name) if zi.file_size <= 24 * 1024 * 1024 else b""
            ent_val = 0.0
            max_blk_ent = 0.0
            if len(data) >= 4096:
                gres = eng.compute_block_entropy(data)
                if len(gres["metrics"]):
                    ent_val = round(float(np.mean(gres["metrics"][:, 0])), 3)
                    max_blk_ent = round(float(np.max(gres["metrics"][:, 0])), 3)
            elif len(data) > 0:
                hist = np.bincount(np.frombuffer(data, dtype=np.uint8), minlength=256).astype(np.float64)
                nz = hist[hist > 0] / len(data)
                ent_val = round(float(-np.sum(nz * np.log2(nz))), 3)
                max_blk_ent = ent_val

            entry_rec = {
                "name": name,
                "size_bytes": zi.file_size,
                "compressed_bytes": zi.compress_size,
                "timestamp": f"{zi.date_time[0]:04d}-{zi.date_time[1]:02d}-{zi.date_time[2]:02d}T{zi.date_time[3]:02d}:{zi.date_time[4]:02d}:{zi.date_time[5]:02d}",
                "avg_entropy": ent_val,
                "max_block_entropy": max_blk_ent,
                "packed_suspect": bool(max_blk_ent >= 7.75 and (name.endswith((".so", ".dex", ".bin")) or "assets/" in name)),
                "sha256": hashlib.sha256(data).hexdigest()[:16] if data else "",
            }
            entries.append(entry_rec)

            if name.startswith("META-INF/") and name.upper().endswith((".RSA", ".DSA", ".EC", ".SF")):
                certificates.append(name)
            if name.endswith(".so"):
                native_libs.append(entry_rec)
            if name.endswith(".dex"):
                dex_files.append(entry_rec)

            if data and (name in ("AndroidManifest.xml",) or name.endswith((".dex", ".xml", ".json", ".txt", ".so", ".properties"))):
                searchable = _extract_utf16_and_ascii(data) if name.endswith(".xml") else data
                for p in PERM_RE.findall(searchable):
                    permissions.add(p.decode("ascii", "ignore"))
                for u in URL_RE.findall(searchable):
                    urls.add(u.decode("ascii", "ignore"))
                for ip in IP_RE.findall(searchable):
                    ip_s = ip.decode("ascii", "ignore")
                    if not ip_s.startswith(("0.", "127.")):
                        ips.add(ip_s)
                for s in SUSPICIOUS_API_RE.findall(searchable):
                    suspicious_hits.add(s.decode("ascii", "ignore").strip("\x00"))

    entries.sort(key=lambda e: e["max_block_entropy"], reverse=True)
    risk_score = min(
        100,
        len([e for e in entries if e["packed_suspect"]]) * 25
        + len(suspicious_hits) * 10
        + len([p for p in permissions if any(k in p for k in ("SMS", "CONTACTS", "RECORD_AUDIO", "CAMERA", "LOCATION", "SYSTEM_ALERT", "BOOT"))]) * 8,
    )

    return {
        "file": str(path),
        "filename": path.name,
        "sha256": file_sha256,
        "size_bytes": len(raw_file),
        "total_entries": len(entries),
        "dex_files": dex_files,
        "native_libs": native_libs,
        "certificates": certificates,
        "permissions": sorted(permissions),
        "iocs": {
            "urls": sorted(urls)[:50],
            "ips": sorted(ips)[:50],
            "suspicious_apis": sorted(suspicious_hits),
        },
        "risk_score": risk_score,
        "entries_by_entropy": entries[:40],
        "gpu_backend": eng.info.get("renderer", "CPU"),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def build_super_timeline(
    carve_report: dict[str, Any] | None = None,
    sqlite_report: dict[str, Any] | None = None,
    image_report: dict[str, Any] | None = None,
    apk_report: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Merge forensic events from SQLite live+deleted rows, APK entries, carved blobs, and images into a chronological timeline."""
    events: list[dict[str, Any]] = []

    if sqlite_report:
        for tbl in sqlite_report.get("live_tables", []):
            for row in tbl.get("sample_rows", []):
                ts = next((str(v) for k, v in row.items() if "time" in k.lower() or "date" in k.lower()), "")
                if ts:
                    events.append(
                        {
                            "timestamp": ts,
                            "source": f"SQLite Live ({tbl['table']})",
                            "severity": "info",
                            "summary": " | ".join(f"{k}={v}" for k, v in list(row.items())[:4]),
                        }
                    )
        for rec in sqlite_report.get("recovered_deleted", []):
            ts = rec["timestamps"][0] if rec.get("timestamps") else "UNDATED (Deleted)"
            events.append(
                {
                    "timestamp": ts,
                    "source": f"SQLite RECOVERED ({rec['source']} p.{rec['page']})",
                    "severity": "critical",
                    "summary": rec["text"][:160],
                }
            )

    if apk_report:
        for ent in apk_report.get("entries_by_entropy", [])[:15]:
            events.append(
                {
                    "timestamp": ent["timestamp"],
                    "source": f"APK Entry ({apk_report['filename']})",
                    "severity": "warning" if ent["packed_suspect"] else "info",
                    "summary": f"{ent['name']} ({ent['size_bytes']} B, max H={ent['max_block_entropy']})",
                }
            )

    if image_report and image_report.get("steganography", {}).get("stego_detected"):
        events.append(
            {
                "timestamp": "ARTIFACT_FINDING",
                "source": f"GPU Image Forensics ({image_report['filename']})",
                "severity": "critical",
                "summary": f"LSB Stego detected! Payload: {image_report['steganography'].get('extracted_lsb_payload')}",
            }
        )

    if carve_report:
        for hc in carve_report.get("hidden_containers", []):
            events.append(
                {
                    "timestamp": "ARTIFACT_FINDING",
                    "source": f"Adreno GPU Entropy ({carve_report['filename']})",
                    "severity": "critical" if hc["in_unallocated_space"] else "warning",
                    "summary": f"{hc['classification']} @ 0x{hc['offset']:x} ({hc['size_bytes']//1024} KB, H={hc['avg_entropy']})",
                }
            )

    events.sort(key=lambda e: (e["timestamp"].startswith(("ARTIFACT", "UNDATED")), e["timestamp"]))
    return events
