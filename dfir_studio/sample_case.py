"""Synthetic Forensic Challenge Evidence Generator for immediate testing & benchmarking."""

from __future__ import annotations

import os
import sqlite3
import struct
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from dfir_studio.image_forensics import encode_png_rgba


DEFAULT_CASE_DIR = Path(__file__).resolve().parent.parent / "cases" / "demo_case"


def _build_suspect_photo(out_path: Path) -> bytes:
    """Create a 384x256 synthetic scene with natural camera noise, a smoothed spliced patch,
    an LSB-embedded covert message, tEXt metadata, and trailing bytes after IEND."""
    rng = np.random.default_rng(2026)
    h, w = 256, 384
    yy, xx = np.mgrid[0:h, 0:w]

    # Smooth sky-to-horizon gradient + building silhouettes + realistic camera sensor grain (sigma ~6.5)
    base = np.zeros((h, w, 4), dtype=np.float32)
    base[:, :, 0] = 35 + 110 * (yy / h) + 25 * np.sin(xx / 28.0)
    base[:, :, 1] = 55 + 90 * (xx / w) + 20 * np.cos(yy / 22.0)
    base[:, :, 2] = 95 + 100 * (1.0 - yy / h)
    base[:, :, 3] = 255.0

    noise = rng.normal(0.0, 6.5, size=(h, w, 3)).astype(np.float32)
    base[:, :, :3] += noise

    # Tampered spliced patch (64x64) with artificially clean/smooth noise floor (sigma ~0.4)
    # Adreno 710 3x3 Laplacian noise-residual shader immediately exposes this dark/cold anomaly!
    base[80:144, 200:264, 0] = 152.0 + rng.normal(0.0, 0.35, size=(64, 64))
    base[80:144, 200:264, 1] = 148.0 + rng.normal(0.0, 0.35, size=(64, 64))
    base[80:144, 200:264, 2] = 158.0 + rng.normal(0.0, 0.35, size=(64, 64))

    rgba = np.clip(base, 0, 255).astype(np.uint8)

    # Embed LSB steganography payload in top rows of RGB bitstream
    payload = b"STEGO:EXFIL_DROP=2026-12-11T21:15Z|TARGET=198.51.100.42|VAULT_OFFSET=0x700000\x00"
    bits = np.unpackbits(np.frombuffer(payload, dtype=np.uint8))
    flat_rgb = rgba[:, :, :3].reshape(-1)
    flat_rgb[: len(bits)] = (flat_rgb[: len(bits)] & 0xFE) | bits
    rgba[:, :, :3] = flat_rgb.reshape(h, w, 3)

    png_bytes = encode_png_rgba(
        rgba,
        text_chunks={
            "Software": "Edited-PhotoLab-v4.2 (Suspicious Re-save)",
            "CameraModel": "Motorola Edge 50 Fusion",
            "CreationTime": "2026-12-11T21:10:04Z",
        },
    )
    # Append hidden trailing data after IEND chunk
    full_bytes = png_bytes + b"HIDDEN_TRAILER_POST_IEND:case_ref=DFIR-2026-01"
    out_path.write_bytes(full_bytes)
    return full_bytes


def _build_sqlite_evidence(db_path: Path) -> bytes:
    """Create an Android-style SQLite messaging DB, delete incriminating rows (no VACUUM),
    and leave a live -wal residue so raw B-tree/freelist/WAL carving recovers deleted evidence."""
    for p in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
        if p.exists():
            p.unlink()

    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.execute("PRAGMA page_size = 4096")
    cur.execute("PRAGMA secure_delete = OFF")
    cur.execute(
        """
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY,
            timestamp TEXT,
            sender TEXT,
            recipient TEXT,
            body TEXT
        )
        """
    )

    live_rows = [
        ("2026-12-11T19:02:11Z", "+1-555-0101", "self", "Hey, are we still on for the architecture review at 8?"),
        ("2026-12-11T19:05:44Z", "self", "+1-555-0101", "Yes, bringing the benchmark slides on the test phone."),
        ("2026-12-11T19:45:00Z", "ops-alerts@corp.local", "self", "Routine backup completed cleanly on node-04."),
    ]
    deleted_rows = [
        ("2026-12-11T20:14:22Z", "ghost_actor@darkrelay.example", "self", "DELETED_SECRET: Upload encrypted container to 198.51.100.42:8443 before midnight."),
        ("2026-12-11T20:18:09Z", "self", "ghost_actor@darkrelay.example", "DELETED_REPLY: Staged 2MB AES vault at raw offset 0x700000 and hid coordinates in photo LSB."),
        ("2026-12-11T20:22:51Z", "+1-555-0199", "self", "DELETED_TOKEN: temp_staging_key=DFIR-DEMO-KEY-9941-XRAY (wipe this chat immediately)."),
        ("2026-12-11T20:30:15Z", "self", "+1-555-0199", "DELETED_CONFIRM: Deleted rows from messages.db, nobody can see them with SELECT now."),
    ]

    # Insert extra padding rows so some pages land on the SQLite freelist when deleted
    cur.executemany("INSERT INTO messages (timestamp, sender, recipient, body) VALUES (?, ?, ?, ?)", live_rows)
    cur.executemany("INSERT INTO messages (timestamp, sender, recipient, body) VALUES (?, ?, ?, ?)", deleted_rows)
    for i in range(40):
        cur.execute(
            "INSERT INTO messages (timestamp, sender, recipient, body) VALUES (?, ?, ?, ?)",
            (f"2026-12-11T20:40:{i:02d}Z", "ephemeral_bot", "self", f"DELETED_FREELIST_PAYLOAD_{i:02d}: staging_shard_{i:02d}_token_abc123xyz " + ("X" * 90)),
        )
    conn.commit()

    # Delete the sensitive rows WITHOUT VACUUM (classic anti-forensic mistake!)
    cur.execute("DELETE FROM messages WHERE id > 3")
    conn.commit()

    # Switch to WAL mode and create an uncheckpointed deleted WAL frame too
    cur.execute("PRAGMA journal_mode = WAL")
    cur.execute(
        "INSERT INTO messages (timestamp, sender, recipient, body) VALUES (?, ?, ?, ?)",
        ("2026-12-11T21:01:33Z", "wal_contact@exfil.example", "self", "WAL_RESIDUE_SECRET: Backup key stored in sample_app.apk native lib."),
    )
    conn.commit()
    cur.execute("DELETE FROM messages WHERE sender = 'wal_contact@exfil.example'")
    conn.commit()
    # Keep -wal file intact by reading raw bytes before closing or using WAL persistence
    wal_backup = Path(f"{db_path}-wal").read_bytes() if Path(f"{db_path}-wal").exists() else b""
    conn.close()
    if wal_backup and not Path(f"{db_path}-wal").exists():
        Path(f"{db_path}-wal").write_bytes(wal_backup)
    return db_path.read_bytes()


def _build_sample_apk(apk_path: Path) -> bytes:
    """Create a realistic APK-structured archive with permissions, DEX IOCs, and a packed high-entropy native .so."""
    rng = np.random.default_rng(710)
    manifest_mock = (
        b"\x03\x00\x08\x00"  # AXML magic
        + "com.example.stealthsync\nandroid.permission.INTERNET\nandroid.permission.READ_SMS\n"
          "android.permission.RECEIVE_BOOT_COMPLETED\nandroid.permission.ACCESS_FINE_LOCATION\n"
          "android.permission.CAMERA\n".encode("utf-16le")
    )

    dex_body = (
        b"Lcom/example/stealthsync/Uploader;\x00"
        b"https://c2-sync.darkrelay.example/api/v2/beacon\x00"
        b"http://198.51.100.42:8443/drop\x00"
        b"DexClassLoader\x00Runtime.getRuntime\x00Cipher.getInstance\x00"
    )
    dex_size = 112 + len(dex_body)
    dex_header = bytearray(112)
    dex_header[0:8] = b"dex\n035\x00"
    dex_header[32:36] = struct.pack("<I", dex_size)
    dex_bytes = bytes(dex_header) + dex_body

    # Simulated packed/encrypted ARM64 native library (.so): ELF header + 64 KB random/encrypted payload
    elf_hdr = bytearray(64)
    elf_hdr[0:4] = b"\x7fELF"
    elf_hdr[4] = 2  # 64-bit
    elf_hdr[5] = 1  # little-endian
    packed_so = bytes(elf_hdr) + rng.integers(0, 256, 65536, dtype=np.uint8).tobytes()

    with zipfile.ZipFile(apk_path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("AndroidManifest.xml", manifest_mock)
        zf.writestr("classes.dex", dex_bytes)
        zf.writestr("lib/arm64-v8a/libnative_guard.so", packed_so)
        zf.writestr("assets/config.json", b'{"endpoint":"https://c2-sync.darkrelay.example/cfg","interval_sec":45}')
        zf.writestr("META-INF/CERT.RSA", b"MOCK_DEBUG_SIGNER_CERT_SHA256")
    return apk_path.read_bytes()


def _build_mini_pdf() -> bytes:
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >> endobj\n"
        b"4 0 obj << /Length 68 >> stream\nBT /F1 12 Tf 72 720 Td (CONFIDENTIAL INCIDENT MEMO - CASE DFIR-2026-01) Tj ET\nendstream endobj\n"
        b"xref\n0 5\n0000000000 65535 f \ntrailer << /Size 5 /Root 1 0 R >>\nstartxref\n320\n%%EOF\n"
    )


def generate_demo_case(case_dir: str | Path = DEFAULT_CASE_DIR) -> dict[str, Any]:
    """Generate a complete synthetic mobile DFIR case with raw disk image, stego PNG, deleted SQLite DB, and APK."""
    cdir = Path(case_dir)
    cdir.mkdir(parents=True, exist_ok=True)

    photo_path = cdir / "suspect_photo.png"
    db_path = cdir / "messages.db"
    apk_path = cdir / "sample_app.apk"
    disk_path = cdir / "evidence_disk.raw"

    photo_bytes = _build_suspect_photo(photo_path)
    db_bytes = _build_sqlite_evidence(db_path)
    apk_bytes = _build_sample_apk(apk_path)
    pdf_bytes = _build_mini_pdf()

    # Build a 12 MB raw disk image containing structured logs, embedded files, and a hidden 2 MB encrypted container
    disk_size = 12 * 1024 * 1024
    disk = bytearray(disk_size)
    rng = np.random.default_rng(1337)

    # Region 1 (0x040000..0x180000): Android-style system & auth logs (low/medium entropy ~4.2)
    log_line = b"12-11 20:15:01.412  1043  1089 I ActivityManager: Start proc com.example.stealthsync for broadcast\n"
    log_blob = (log_line * (1024 * 1024 // len(log_line) + 1))[: 1024 * 1024]
    disk[0x040000 : 0x040000 + len(log_blob)] = log_blob

    # Region 2: Embedded carved artifacts at sector-aligned offsets
    disk[0x1A0000 : 0x1A0000 + len(pdf_bytes)] = pdf_bytes
    disk[0x200000 : 0x200000 + len(photo_bytes)] = photo_bytes
    disk[0x300000 : 0x300000 + len(db_bytes)] = db_bytes
    disk[0x480000 : 0x480000 + len(apk_bytes)] = apk_bytes

    # Region 3 (0x700000..0x900000): Hidden 2 MB headerless AES/random encrypted vault in slack/unallocated space!
    hidden_vault = rng.integers(0, 256, 2 * 1024 * 1024, dtype=np.uint8).tobytes()
    disk[0x700000 : 0x700000 + len(hidden_vault)] = hidden_vault

    disk_path.write_bytes(disk)

    return {
        "case_dir": str(cdir),
        "files": {
            "disk_image": str(disk_path),
            "suspect_photo": str(photo_path),
            "sqlite_db": str(db_path),
            "sample_apk": str(apk_path),
        },
        "disk_size_mb": round(disk_size / (1024 * 1024), 2),
    }
