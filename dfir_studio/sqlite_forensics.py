"""SQLite 3 B-Tree Page, Freelist & WAL Deleted-Record Forensic Carver.

Classic Android DFIR workflow (SMS/chat/call/browser databases): recovers rows deleted
via DELETE FROM without VACUUM by parsing raw SQLite B-tree leaf pages (0x0D),
freelist pages, intra-page unallocated cell slack space, and -wal write-ahead log frames.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import struct
import time
from pathlib import Path
from typing import Any


PRINTABLE_RUN_RE = re.compile(rb"[\x20-\x7e]{5,}")
TIMESTAMP_RE = re.compile(r"\b20\d{2}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z)?\b")
EMAIL_OR_PHONE_RE = re.compile(r"(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\+?\d[\d\s\-]{7,15}\d)")


def _read_varint(buf: bytes, offset: int) -> tuple[int, int]:
    """Decode SQLite big-endian Huffman varint -> (value, new_offset)."""
    val = 0
    for i in range(8):
        if offset >= len(buf):
            return val, offset
        b = buf[offset]
        offset += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            return val, offset
    if offset < len(buf):
        val = (val << 8) | buf[offset]
        offset += 1
    return val, offset


def _decode_serial_value(buf: bytes, offset: int, serial: int) -> tuple[Any, int]:
    if serial == 0:
        return None, offset
    if serial == 1:
        return struct.unpack(">b", buf[offset : offset + 1])[0], offset + 1
    if serial == 2:
        return struct.unpack(">h", buf[offset : offset + 2])[0], offset + 2
    if serial == 3:
        raw = buf[offset : offset + 3]
        v = int.from_bytes(raw, "big", signed=True)
        return v, offset + 3
    if serial == 4:
        return struct.unpack(">i", buf[offset : offset + 4])[0], offset + 4
    if serial == 5:
        v = int.from_bytes(buf[offset : offset + 6], "big", signed=True)
        return v, offset + 6
    if serial == 6:
        return struct.unpack(">q", buf[offset : offset + 8])[0], offset + 8
    if serial == 7:
        return struct.unpack(">d", buf[offset : offset + 8])[0], offset + 8
    if serial == 8:
        return 0, offset
    if serial == 9:
        return 1, offset
    if serial >= 12 and serial % 2 == 0:
        n = (serial - 12) // 2
        return buf[offset : offset + n].hex()[:64], offset + n
    if serial >= 13 and serial % 2 == 1:
        n = (serial - 13) // 2
        return buf[offset : offset + n].decode("utf-8", errors="replace"), offset + n
    return None, offset


def _carve_deleted_from_unallocated(blob: bytes, page_no: int, source_label: str, live_texts: set[str]) -> list[dict[str, Any]]:
    """Extract readable deleted strings & structured record fragments from unallocated page/WAL regions."""
    recovered: list[dict[str, Any]] = []
    seen_local: set[str] = set()

    for m in PRINTABLE_RUN_RE.finditer(blob):
        raw_str = m.group(0).decode("ascii", errors="ignore").strip()
        if len(raw_str) < 6:
            continue
        # Skip schema DDL fragments or values still present in live tables
        if raw_str.startswith(("CREATE TABLE", "CREATE INDEX", "sqlite_")):
            continue
        if raw_str in live_texts or raw_str in seen_local:
            continue
        # Avoid tiny noise runs unless they look meaningful (spaces, timestamps, emails, paths, tokens)
        if len(raw_str) < 10 and not any(ch in raw_str for ch in (" ", "@", "/", ":", "-", "_")):
            continue
        seen_local.add(raw_str)
        ts_hits = TIMESTAMP_RE.findall(raw_str)
        ioc_hits = EMAIL_OR_PHONE_RE.findall(raw_str)
        recovered.append(
            {
                "source": source_label,
                "page": page_no,
                "offset_in_region": m.start(),
                "text": raw_str[:300],
                "timestamps": ts_hits,
                "indicators": ioc_hits[:5],
            }
        )
    return recovered


def _parse_btree_leaf_unallocated(page: bytes, page_no: int, live_texts: set[str]) -> list[dict[str, Any]]:
    """Locate unallocated slack space and freeblocks inside a SQLite table leaf B-tree page (type 0x0D)."""
    hdr_off = 100 if page_no == 1 else 0
    if len(page) < hdr_off + 8 or page[hdr_off] != 0x0D:
        return []

    first_freeblock = struct.unpack(">H", page[hdr_off + 1 : hdr_off + 3])[0]
    cell_count = struct.unpack(">H", page[hdr_off + 3 : hdr_off + 5])[0]
    cell_content_start = struct.unpack(">H", page[hdr_off + 5 : hdr_off + 7])[0]
    if cell_content_start == 0:
        cell_content_start = len(page)

    results: list[dict[str, Any]] = []

    # 1. Intra-page unallocated gap between cell pointer array and cell content area
    ptr_array_end = hdr_off + 8 + (cell_count * 2)
    if ptr_array_end < cell_content_start <= len(page):
        gap = page[ptr_array_end:cell_content_start]
        if any(b != 0 for b in gap):
            results.extend(_carve_deleted_from_unallocated(gap, page_no, "btree_unallocated_gap", live_texts))

    # 2. Walk explicit SQLite freeblock linked list inside the page
    fb = first_freeblock
    visited: set[int] = set()
    while fb and fb + 4 <= len(page) and fb not in visited:
        visited.add(fb)
        next_fb, fb_size = struct.unpack(">HH", page[fb : fb + 4])
        if fb_size >= 4 and fb + fb_size <= len(page):
            fb_bytes = page[fb + 4 : fb + fb_size]
            results.extend(_carve_deleted_from_unallocated(fb_bytes, page_no, "btree_freeblock", live_texts))
        fb = next_fb

    # 3. Also scan dead cells sitting after cell_content_start that are NOT referenced by active cell pointers
    active_ptrs: set[int] = set()
    for i in range(cell_count):
        p_off = hdr_off + 8 + i * 2
        if p_off + 2 <= len(page):
            active_ptrs.add(struct.unpack(">H", page[p_off : p_off + 2])[0])

    # Mark active bytes roughly by parsing active leaf cells
    active_mask = bytearray(len(page))
    for ptr in active_ptrs:
        if ptr >= len(page):
            continue
        payload_len, cur = _read_varint(page, ptr)
        _, cur = _read_varint(page, cur)  # rowid
        end = min(len(page), cur + payload_len)
        active_mask[ptr:end] = b"\x01" * (end - ptr)

    # Extract contiguous inactive spans in cell content area
    span_start = None
    for idx in range(cell_content_start, len(page)):
        if active_mask[idx] == 0:
            if span_start is None:
                span_start = idx
        else:
            if span_start is not None and idx - span_start >= 8:
                results.extend(_carve_deleted_from_unallocated(page[span_start:idx], page_no, "btree_orphaned_cell", live_texts))
            span_start = None
    if span_start is not None and len(page) - span_start >= 8:
        results.extend(_carve_deleted_from_unallocated(page[span_start:], page_no, "btree_orphaned_cell", live_texts))

    return results


def _carve_wal(wal_path: Path, live_texts: set[str]) -> dict[str, Any]:
    """Parse SQLite -wal Write-Ahead Log header and scan frames for deleted/historical records."""
    if not wal_path.exists():
        return {"present": False, "frames": 0, "recovered": []}
    raw = wal_path.read_bytes()
    if len(raw) < 32:
        return {"present": True, "frames": 0, "recovered": []}
    magic, fmt_ver, page_size = struct.unpack(">III", raw[:12])
    if magic not in (0x377F0682, 0x377F0683) or page_size < 512:
        return {"present": True, "frames": 0, "recovered": [], "note": "Unrecognized WAL magic"}

    frame_stride = 24 + page_size
    n_frames = (len(raw) - 32) // frame_stride
    recovered: list[dict[str, Any]] = []
    for fi in range(n_frames):
        f_off = 32 + fi * frame_stride
        pgno = struct.unpack(">I", raw[f_off : f_off + 4])[0]
        frame_page = raw[f_off + 24 : f_off + 24 + page_size]
        recovered.extend(_carve_deleted_from_unallocated(frame_page, pgno, f"wal_frame_{fi}", live_texts))

    return {
        "present": True,
        "wal_file": str(wal_path),
        "wal_size_bytes": len(raw),
        "page_size": page_size,
        "frames": n_frames,
        "recovered": recovered,
    }


def analyze_sqlite_database(db_path: str | Path) -> dict[str, Any]:
    """Perform live inspection + raw binary deleted-record carving on a SQLite 3 database."""
    path = Path(db_path)
    t0 = time.perf_counter()
    raw = path.read_bytes()
    if not raw.startswith(b"SQLite format 3\x00") or len(raw) < 100:
        raise ValueError(f"{path.name} is not a valid SQLite 3 database.")

    page_size = struct.unpack(">H", raw[16:18])[0]
    if page_size == 1:
        page_size = 65536
    page_count = len(raw) // page_size
    first_freelist_trunk = struct.unpack(">I", raw[32:36])[0]
    freelist_pages_count = struct.unpack(">I", raw[36:40])[0]

    # 1. Read live tables safely in read-only URI mode
    live_tables: list[dict[str, Any]] = []
    live_texts: set[str] = set()
    try:
        conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
        for tbl in tables:
            cols = [c[1] for c in cur.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
            rows = cur.execute(f'SELECT * FROM "{tbl}" LIMIT 200').fetchall()
            row_count = cur.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
            serial_rows = []
            for r in rows:
                srow = {}
                for col, val in zip(cols, r):
                    sval = val.hex()[:64] if isinstance(val, (bytes, bytearray)) else val
                    srow[col] = sval
                    if isinstance(val, str) and len(val) >= 5:
                        live_texts.add(val.strip())
                        for tok in PRINTABLE_RUN_RE.findall(val.encode("utf-8", "ignore")):
                            live_texts.add(tok.decode("ascii", "ignore").strip())
                serial_rows.append(srow)
            live_tables.append({"table": tbl, "columns": cols, "row_count": row_count, "sample_rows": serial_rows[:25]})
        conn.close()
    except sqlite3.Error as exc:
        live_tables.append({"error": str(exc)})

    # 2. Walk freelist trunk & leaf pages
    freelist_page_nums: set[int] = set()
    trunk = first_freelist_trunk
    while 1 <= trunk <= page_count and trunk not in freelist_page_nums:
        freelist_page_nums.add(trunk)
        p_off = (trunk - 1) * page_size
        next_trunk, leaf_cnt = struct.unpack(">II", raw[p_off : p_off + 8])
        for i in range(min(leaf_cnt, (page_size - 8) // 4)):
            leaf_pg = struct.unpack(">I", raw[p_off + 8 + i * 4 : p_off + 12 + i * 4])[0]
            if 1 <= leaf_pg <= page_count:
                freelist_page_nums.add(leaf_pg)
        trunk = next_trunk

    recovered: list[dict[str, Any]] = []
    # Scan freelist pages completely
    for pg in sorted(freelist_page_nums):
        p_off = (pg - 1) * page_size
        page_bytes = raw[p_off : p_off + page_size]
        recovered.extend(_carve_deleted_from_unallocated(page_bytes, pg, "freelist_page", live_texts))

    # Scan every active B-tree table leaf page for unallocated gaps, freeblocks, and orphaned cells
    for pg in range(1, page_count + 1):
        if pg in freelist_page_nums:
            continue
        p_off = (pg - 1) * page_size
        page_bytes = raw[p_off : p_off + page_size]
        recovered.extend(_parse_btree_leaf_unallocated(page_bytes, pg, live_texts))

    # 3. Inspect sibling -wal file if present
    wal_info = _carve_wal(Path(f"{path}-wal"), live_texts)
    recovered.extend(wal_info.get("recovered", []))

    # Deduplicate recovered artifacts by normalized text
    deduped: list[dict[str, Any]] = []
    seen_txt: set[str] = set()
    for r in recovered:
        key = r["text"]
        if key not in seen_txt:
            seen_txt.add(key)
            deduped.append(r)

    return {
        "file": str(path),
        "filename": path.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
        "header": {
            "page_size": page_size,
            "page_count": page_count,
            "freelist_pages": freelist_pages_count,
            "first_freelist_trunk": first_freelist_trunk,
        },
        "live_tables": live_tables,
        "wal": {k: v for k, v in wal_info.items() if k != "recovered"},
        "recovered_deleted_count": len(deduped),
        "recovered_deleted": deduped[:150],
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
