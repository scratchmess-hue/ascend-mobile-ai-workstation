"""Forensically-Safe Non-Destructive Editor & Chain-of-Custody Audit Engine.

All editing operations NEVER mutate original evidence files. Every transformation writes
a new derived working copy under cases/derived/, computes before/after SHA-256 hashes,
and appends an entry to the persistent chain-of-custody edit audit log.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from dfir_studio.gpu_engine import get_gpu_engine
from dfir_studio.image_forensics import (
    _decode_via_java_imageio,
    analyze_image,
    decode_png_rgba,
    encode_png_rgba,
)
from dfir_studio.sqlite_forensics import analyze_sqlite_database


CASES_ROOT = Path(__file__).resolve().parent.parent / "cases"
DERIVED_DIR = CASES_ROOT / "derived"
JOURNAL_PATH = CASES_ROOT / "case_journal.json"
DERIVED_DIR.mkdir(parents=True, exist_ok=True)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_allowed_path(file_path: str | Path) -> Path:
    """Restrict file operations safely to the workspace's cases/ directory."""
    p = Path(file_path).resolve()
    root = CASES_ROOT.resolve()
    if root not in p.parents and p != root:
        raise ValueError(f"Path must live inside {root}")
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"File not found: {p.name}")
    return p


# --- Persistent Case Notes, Tags, Manual Timeline & Edit Audit Journal ---

def load_journal() -> dict[str, Any]:
    if JOURNAL_PATH.exists():
        try:
            return json.loads(JOURNAL_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "case_id": "DFIR-2026-01",
        "title": "Mobile Incident Triage — Motorola Edge 50 Fusion",
        "investigator": "Pocket DFIR Operator",
        "notes": "## Investigator Notes\n- Verify high-entropy region at 0x700000.\n- Cross-check recovered SQLite messages with LSB stego payload.",
        "tags": {},
        "manual_events": [],
        "audit_log": [],
    }


def save_journal(journal: dict[str, Any]) -> dict[str, Any]:
    JOURNAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    JOURNAL_PATH.write_text(json.dumps(journal, indent=2), encoding="utf-8")
    return journal


def record_audit_entry(
    action: str,
    source_path: Path,
    source_sha256: str,
    derived_path: Path,
    derived_sha256: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    journal = load_journal()
    entry = {
        "timestamp": _now_iso(),
        "action": action,
        "source_file": str(source_path),
        "source_sha256": source_sha256,
        "derived_file": str(derived_path),
        "derived_filename": derived_path.name,
        "derived_sha256": derived_sha256,
        "details": details,
    }
    journal.setdefault("audit_log", []).insert(0, entry)
    journal["audit_log"] = journal["audit_log"][:100]
    save_journal(journal)
    return entry


# --- 1. Adreno 710 GPU Forensic Image Editor & Sanitizer ---

def edit_image_forensic(
    source_path: str | Path,
    *,
    brightness: float = 0.0,
    contrast: float = 1.0,
    gamma: float = 1.0,
    sharpen: float = 0.0,
    redact_mode: str = "none",  # none | blackout | pixelate
    redact_box: tuple[int, int, int, int] = (0, 0, 0, 0),
    strip_metadata: bool = True,
    lsb_action: str = "keep",   # keep | scrub | embed
    lsb_payload: str = "",
) -> dict[str, Any]:
    """Apply GPU enhancement, redaction, metadata stripping, and LSB scrub/embed to a derived PNG copy."""
    src = _resolve_allowed_path(source_path)
    raw = src.read_bytes()
    src_sha = hashlib.sha256(raw).hexdigest()

    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        rgba, orig_chunks = decode_png_rgba(raw)
    else:
        rgba = _decode_via_java_imageio(src)
        orig_chunks = []

    mode_int = {"none": 0, "blackout": 1, "pixelate": 2}.get(redact_mode, 0)
    eng = get_gpu_engine()
    gpu_res = eng.run_image_edit_kernel(
        rgba,
        brightness=brightness,
        contrast=contrast,
        gamma=gamma,
        sharpen=sharpen,
        redact_mode=mode_int,
        redact_box=redact_box,
    )
    edited: np.ndarray = gpu_res["edited_rgba"]

    # LSB scrub or custom watermark/stego embed (for DFIR lab validation & sanitization)
    if lsb_action == "scrub":
        edited[:, :, :3] = edited[:, :, :3] & 0xFE
    elif lsb_action == "embed" and lsb_payload:
        msg = lsb_payload.encode("utf-8")
        if not msg.startswith(b"STEGO:"):
            msg = b"STEGO:" + msg
        msg += b"\x00"
        bits = np.unpackbits(np.frombuffer(msg, dtype=np.uint8))
        flat = edited[:, :, :3].reshape(-1)
        if len(bits) > len(flat):
            raise ValueError("LSB payload too large for image dimensions")
        flat[: len(bits)] = (flat[: len(bits)] & 0xFE) | bits
        edited[:, :, :3] = flat.reshape(edited.shape[0], edited.shape[1], 3)

    text_chunks = None
    if not strip_metadata:
        text_chunks = {"DFIR_DerivedFrom": src.name, "DFIR_OriginalSHA256": src_sha[:16]}
        for ch in orig_chunks:
            if ch.get("chunk") == "tEXt" and "\x00" in ch.get("preview", ""):
                k, v = ch["preview"].split("\x00", 1)
                text_chunks[k] = v

    out_png = encode_png_rgba(edited, text_chunks=text_chunks)
    ts = int(time.time() * 1000) % 1_000_000
    dest = DERIVED_DIR / f"{src.stem}_edited_{ts}.png"
    dest.write_bytes(out_png)
    dest_sha = hashlib.sha256(out_png).hexdigest()

    audit = record_audit_entry(
        action="image_edit_gpu",
        source_path=src,
        source_sha256=src_sha,
        derived_path=dest,
        derived_sha256=dest_sha,
        details={
            "gpu_backend": gpu_res["backend"],
            "gpu_ms": gpu_res["elapsed_ms"],
            "brightness": brightness,
            "contrast": contrast,
            "gamma": gamma,
            "sharpen": sharpen,
            "redact_mode": redact_mode,
            "redact_box": list(redact_box),
            "strip_metadata": strip_metadata,
            "lsb_action": lsb_action,
        },
    )

    # Re-analyze derived image immediately so user sees updated LSB/splice/metadata status
    recheck = analyze_image(dest, include_preview_uris=False)
    return {
        "derived_file": str(dest),
        "derived_filename": dest.name,
        "download_url": f"/api/editor/download/{dest.name}",
        "source_sha256": src_sha,
        "derived_sha256": dest_sha,
        "gpu_edit": {"backend": gpu_res["backend"], "elapsed_ms": gpu_res["elapsed_ms"]},
        "edited_uri": f"data:image/png;base64,{base64.b64encode(out_png).decode('ascii')}",
        "recheck": {
            "steganography": recheck["steganography"],
            "metadata_chunks": recheck["metadata_chunks"],
            "splice_anomalous_tiles": recheck["splice_analysis"].get("anomalous_tile_count", 0),
        },
        "audit": audit,
    }


# --- 2. Interactive Binary Hex Viewer & Non-Destructive Byte Patcher ---

def read_hex_slice(file_path: str | Path, offset: int = 0, length: int = 256) -> dict[str, Any]:
    """Read a clean 16-byte/row Hex + ASCII window from any evidence or derived binary file."""
    src = _resolve_allowed_path(file_path)
    size = src.stat().st_size
    offset = max(0, min(offset, max(0, size - 1))) if size > 0 else 0
    length = max(16, min(length, 4096))

    with src.open("rb") as f:
        f.seek(offset)
        chunk = f.read(length)

    rows = []
    for i in range(0, len(chunk), 16):
        sl = chunk[i : i + 16]
        rows.append(
            {
                "offset": offset + i,
                "offset_hex": f"0x{offset + i:08x}",
                "hex": " ".join(f"{b:02x}" for b in sl),
                "ascii": "".join(chr(b) if 32 <= b <= 126 else "." for b in sl),
            }
        )
    return {
        "file": str(src),
        "filename": src.name,
        "size_bytes": size,
        "offset": offset,
        "length": len(chunk),
        "raw_hex": chunk.hex(),
        "rows": rows,
    }


def patch_binary_file(
    source_path: str | Path,
    *,
    offset: int,
    hex_bytes: str | None = None,
    ascii_text: str | None = None,
    zero_length: int = 0,
) -> dict[str, Any]:
    """Non-destructively patch bytes (hex, ASCII, or zero-wipe) into a new derived copy."""
    src = _resolve_allowed_path(source_path)
    data = bytearray(src.read_bytes())
    src_sha = hashlib.sha256(data).hexdigest()

    if offset < 0 or offset >= len(data):
        raise ValueError(f"Offset 0x{offset:x} out of range (file size {len(data)} bytes)")

    if zero_length > 0:
        patch = bytes(min(zero_length, len(data) - offset))
        patch_kind = f"zero_wipe({len(patch)} B)"
    elif hex_bytes is not None and hex_bytes.strip():
        cleaned = "".join(hex_bytes.split())
        patch = bytes.fromhex(cleaned)
        patch_kind = f"hex_patch({len(patch)} B)"
    elif ascii_text is not None and len(ascii_text) > 0:
        patch = ascii_text.encode("utf-8")
        patch_kind = f"ascii_patch({len(patch)} B)"
    else:
        raise ValueError("Provide hex_bytes, ascii_text, or zero_length > 0")

    end = offset + len(patch)
    if end > len(data):
        raise ValueError(f"Patch ({len(patch)} bytes) exceeds file size at offset 0x{offset:x}")

    before_slice = bytes(data[offset:end])
    data[offset:end] = patch
    ts = int(time.time() * 1000) % 1_000_000
    dest = DERIVED_DIR / f"{src.stem}_patched_{ts}{src.suffix or '.bin'}"
    dest.write_bytes(data)
    dest_sha = hashlib.sha256(data).hexdigest()

    audit = record_audit_entry(
        action="binary_hex_patch",
        source_path=src,
        source_sha256=src_sha,
        derived_path=dest,
        derived_sha256=dest_sha,
        details={
            "offset": f"0x{offset:x}",
            "patch_kind": patch_kind,
            "before_hex_preview": before_slice[:32].hex(),
            "after_hex_preview": patch[:32].hex(),
        },
    )

    return {
        "derived_file": str(dest),
        "derived_filename": dest.name,
        "download_url": f"/api/editor/download/{dest.name}",
        "source_sha256": src_sha,
        "derived_sha256": dest_sha,
        "bytes_modified": len(patch),
        "hex_view": read_hex_slice(dest, max(0, (offset // 16) * 16), 256),
        "audit": audit,
    }


# --- 3. SQLite Non-Destructive Working-Copy Editor & DELETE vs VACUUM Lab ---

def edit_sqlite_working_copy(
    source_path: str | Path,
    *,
    operation: str,  # sql | redact_text | vacuum | delete_where
    sql_statement: str = "",
    redact_find: str = "",
    redact_replace: str = "[REDACTED]",
    table_name: str = "messages",
    where_clause: str = "",
) -> dict[str, Any]:
    """Clone SQLite DB to a working copy, apply requested edit, and immediately run forensic recovery."""
    src = _resolve_allowed_path(source_path)
    src_sha = _sha256_file(src)

    # Always operate on a fresh working copy so original evidence is untouched
    ts = int(time.time() * 1000) % 1_000_000
    dest = DERIVED_DIR / f"{src.stem}_working_{ts}.db"
    shutil.copy2(src, dest)
    # Also copy -wal/-shm if present before opening so state is faithful
    for suf in ("-wal", "-shm"):
        sib = Path(f"{src}{suf}")
        if sib.exists():
            shutil.copy2(sib, Path(f"{dest}{suf}"))

    conn = sqlite3.connect(str(dest))
    cur = conn.cursor()
    cur.execute("PRAGMA secure_delete = OFF")
    rows_affected = 0
    op_summary = operation

    try:
        if operation == "vacuum":
            cur.execute("VACUUM")
            conn.commit()
            op_summary = "VACUUM (rebuilds B-tree & purges freelist/deleted slack)"
        elif operation == "delete_where":
            if not table_name.isidentifier():
                raise ValueError("Invalid table name")
            if not where_clause.strip():
                raise ValueError("where_clause is required for delete_where")
            cur.execute(f'DELETE FROM "{table_name}" WHERE {where_clause}')
            rows_affected = cur.rowcount
            conn.commit()
            op_summary = f"DELETE FROM {table_name} WHERE {where_clause} ({rows_affected} rows)"
        elif operation == "redact_text":
            if not redact_find:
                raise ValueError("redact_find string is required")
            tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
            for tbl in tables:
                cols = cur.execute(f'PRAGMA table_info("{tbl}")').fetchall()
                for col in cols:
                    cname, ctype = col[1], (col[2] or "").upper()
                    if "CHAR" in ctype or "TEXT" in ctype or ctype == "":
                        cur.execute(
                            f'UPDATE "{tbl}" SET "{cname}" = REPLACE("{cname}", ?, ?) WHERE "{cname}" LIKE ?',
                            (redact_find, redact_replace, f"%{redact_find}%"),
                        )
                        rows_affected += max(cur.rowcount, 0)
            conn.commit()
            op_summary = f"Redacted '{redact_find}' -> '{redact_replace}' ({rows_affected} field updates)"
        elif operation == "sql":
            if not sql_statement.strip():
                raise ValueError("sql_statement is required")
            # Block ATTACH DATABASE so queries stay strictly confined to the working copy
            if "ATTACH" in sql_statement.upper():
                raise ValueError("ATTACH DATABASE is disallowed in sandboxed working-copy editor")
            cur.executescript(sql_statement)
            conn.commit()
            op_summary = f"Executed SQL script ({len(sql_statement)} chars)"
        else:
            raise ValueError(f"Unsupported operation: {operation}")
    finally:
        conn.close()

    dest_sha = _sha256_file(dest)
    audit = record_audit_entry(
        action=f"sqlite_{operation}",
        source_path=src,
        source_sha256=src_sha,
        derived_path=dest,
        derived_sha256=dest_sha,
        details={"summary": op_summary, "rows_affected": rows_affected},
    )
    forensic_report = analyze_sqlite_database(dest)
    return {
        "derived_file": str(dest),
        "derived_filename": dest.name,
        "download_url": f"/api/editor/download/{dest.name}",
        "source_sha256": src_sha,
        "derived_sha256": dest_sha,
        "summary": op_summary,
        "audit": audit,
        "forensic_report": forensic_report,
    }


# --- 4. Markdown / HTML / JSON Full-Case Report Exporters ---

def export_case_markdown(state: dict[str, Any], correlation: dict[str, Any] | None = None) -> str:
    journal = load_journal()
    lines = [
        f"# DFIR Case Report — {journal.get('case_id', 'CASE')}",
        f"**Title:** {journal.get('title', '')}  ",
        f"**Investigator:** {journal.get('investigator', '')}  ",
        f"**Generated (UTC):** {_now_iso()}  ",
        "",
        "---",
        "",
        journal.get("notes", ""),
        "",
        "## Evidence Summary & Chain of Custody",
    ]

    if state.get("carve"):
        c = state["carve"]
        lines.append(f"- **Disk Image:** `{c['filename']}` ({c['size_mb']} MB) — SHA-256: `{c['chain_of_custody']['sha256']}`")
        lines.append(f"  - Adreno 710 GPU Entropy: `{c['gpu_entropy']['throughput_mb_s']} MB/s` ({c['gpu_entropy']['elapsed_ms']} ms)")
        lines.append(f"  - Carved Artifacts: `{c['carving']['total_carved']}` | Hidden High-Entropy Containers: `{len(c['hidden_containers'])}`")
    if state.get("image"):
        im = state["image"]
        lines.append(f"- **Image Evidence:** `{im['filename']}` — SHA-256: `{im['sha256']}`")
        lines.append(f"  - LSB Stego Detected: `{im['steganography']['stego_detected']}` | Payload: `{im['steganography'].get('extracted_lsb_payload')}`")
    if state.get("sqlite"):
        sq = state["sqlite"]
        lines.append(f"- **SQLite Evidence:** `{sq['filename']}` — SHA-256: `{sq['sha256']}`")
        lines.append(f"  - Deleted/Freelist/WAL Records Recovered: `{sq['recovered_deleted_count']}`")
    if state.get("apk"):
        ap = state["apk"]
        lines.append(f"- **Android APK:** `{ap['filename']}` — SHA-256: `{ap['sha256']}` (Risk `{ap['risk_score']}/100`)")
    if state.get("binary_report"):
        bn = state["binary_report"]
        lines.append(f"- **Static Binary ({bn['format']}):** `{bn['filename']}` ({bn.get('arch')}) — SHA-256: `{bn['sha256']}` (Risk `{bn['risk_score']}/100`)")
        if bn.get("imphash"):
            lines.append(f"  - Imphash: `{bn['imphash']}` | Sections: `{len(bn.get('sections', []))}` | Warnings: `{len(bn.get('warnings', []))}`")
    if state.get("pcap"):
        pc = state["pcap"]
        lines.append(f"- **PCAP Capture:** `{pc['filename']}` ({pc['total_packets']} packets, {len(pc.get('flow_summary', []))} flows)")
        lines.append(f"  - Beacons: `{len(pc.get('beacon_alerts', []))}` | DNS Tunnels: `{len(pc.get('dns_tunnel_alerts', []))}` | TLS SNI/JA3: `{len(pc.get('tls_sessions', []))}`")
    if state.get("metadata_report"):
        md = state["metadata_report"]
        lines.append(f"- **Metadata Artifact:** `{md['filename']}` ({md['format']}) — SHA-256: `{md['sha256']}` | GPS: `{md.get('gps')}`")

    if correlation and correlation.get("correlated_links"):
        lines.extend(["", f"## Cross-Artifact IOC Correlations (Case Risk: {correlation['case_risk_score']}/100)"])
        for lk in correlation["correlated_links"]:
            lines.append(f"- `{lk['indicator']}` ({lk['kind']}) — linked across: {', '.join(lk['sources'])}")

    if journal.get("manual_events"):
        lines.extend(["", "## Investigator Timeline Annotations"])
        for ev in journal["manual_events"]:
            lines.append(f"- `{ev['timestamp']}` **[{ev.get('severity','info').upper()}]** {ev['summary']}")

    if journal.get("audit_log"):
        lines.extend(["", "## Non-Destructive Edit & Redaction Audit Trail"])
        for a in journal["audit_log"]:
            lines.append(
                f"- `{a['timestamp']}` **{a['action']}** → `{a['derived_filename']}` "
                f"(src `{a['source_sha256'][:12]}...` → new `{a['derived_sha256'][:12]}...`)"
            )

    return "\n".join(lines) + "\n"


def export_case_html(state: dict[str, Any], correlation: dict[str, Any] | None = None) -> str:
    """Export a standalone, offline-ready, print-friendly HTML forensic case report."""
    import html as _html

    journal = load_journal()
    md_text = export_case_markdown(state, correlation=correlation)
    esc = _html.escape
    risk = correlation["case_risk_score"] if correlation else 0
    links = (correlation or {}).get("correlated_links", [])
    findings = (correlation or {}).get("findings", [])

    link_rows = "".join(
        f"<tr><td><code>{esc(lk['indicator'])}</code></td><td>{esc(lk['kind'])}</td><td>{esc(', '.join(lk['sources']))}</td></tr>"
        for lk in links
    ) or "<tr><td colspan='3'>No multi-module IOC overlaps recorded yet.</td></tr>"
    finding_rows = "".join(
        f"<tr><td><b>{esc(f['severity'].upper())}</b></td><td>{esc(f['module'])}</td><td>{esc(f['detail'])}</td></tr>"
        for f in findings
    ) or "<tr><td colspan='3'>No active alerts recorded yet.</td></tr>"

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><title>DFIR Case Report — {esc(journal.get('case_id','CASE'))}</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#0f172a;background:#f8fafc;line-height:1.5}}
h1,h2{{color:#0f172a}} .box{{background:#fff;border:1px solid #cbd5e1;border-radius:10px;padding:16px;margin-bottom:16px}}
table{{width:100%;border-collapse:collapse;font-size:0.9rem}} th,td{{border-bottom:1px solid #e2e8f0;padding:8px;text-align:left}}
th{{background:#f1f5f9}} code,pre{{font-family:ui-monospace,Menlo,monospace;background:#f1f5f9;padding:2px 5px;border-radius:4px}}
pre{{padding:12px;overflow-x:auto;white-space:pre-wrap}}
</style></head><body>
<div class="box"><h1>Pocket DFIR Studio — Case Report ({esc(journal.get('case_id','CASE'))})</h1>
<p><b>Title:</b> {esc(journal.get('title',''))}<br/><b>Investigator:</b> {esc(journal.get('investigator',''))}<br/>
<b>Generated (UTC):</b> {_now_iso()} | <b>Correlated Case Risk:</b> {risk}/100</p></div>
<div class="box"><h2>Cross-Artifact IOC Correlations</h2><table><tr><th>Indicator</th><th>Type</th><th>Linked Evidence Modules</th></tr>{link_rows}</table></div>
<div class="box"><h2>Key Forensic Findings</h2><table><tr><th>Severity</th><th>Module</th><th>Detail</th></tr>{finding_rows}</table></div>
<div class="box"><h2>Full Markdown Evidence &amp; Chain-of-Custody Log</h2><pre>{esc(md_text)}</pre></div>
</body></html>"""
