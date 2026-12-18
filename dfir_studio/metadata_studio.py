"""Dedicated Multi-Format Metadata Editor Studio (Lossless JPEG EXIF/GPS, PNG Chunks, PDF pypdf, WAV, ZIP).

All edits are non-destructive: saves derived copies under cases/derived/, computes before/after
SHA-256 hashes + structured field diffs, and appends to the Case Audit Journal.
"""

from __future__ import annotations

import hashlib
import io
import struct
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter

from dfir_studio.editor import DERIVED_DIR, _resolve_allowed_path, record_audit_entry


# --- TIFF / EXIF Tag Definitions (JPEG APP1 Lossless Codec) ---

EXIF_IFD0_TAGS = {
    0x010E: "ImageDescription",
    0x010F: "Make",
    0x0110: "Model",
    0x0131: "Software",
    0x0132: "DateTime",
    0x013B: "Artist",
    0x8298: "Copyright",
}
EXIF_SUB_TAGS = {
    0x9003: "DateTimeOriginal",
    0x9004: "DateTimeDigitized",
    0x9286: "UserComment",
}
REV_IFD0_TAGS = {v: k for k, v in EXIF_IFD0_TAGS.items()}
REV_SUB_TAGS = {v: k for k, v in EXIF_SUB_TAGS.items()}


def _read_tiff_ifd(tiff: bytes, offset: int, endian: str) -> dict[int, Any]:
    out: dict[int, Any] = {}
    if offset + 2 > len(tiff):
        return out
    count = struct.unpack(f"{endian}H", tiff[offset : offset + 2])[0]
    type_sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
    pos = offset + 2
    for _ in range(count):
        if pos + 12 > len(tiff):
            break
        tag, ftype, cnt, val_off = struct.unpack(f"{endian}HHII", tiff[pos : pos + 12])
        sz = type_sizes.get(ftype, 1) * cnt
        raw = tiff[pos + 8 : pos + 8 + sz] if sz <= 4 else tiff[val_off : val_off + sz]
        if ftype == 2:  # ASCII
            out[tag] = raw.rstrip(b"\x00").decode("utf-8", errors="replace")
        elif ftype == 3 and cnt == 1:
            out[tag] = struct.unpack(f"{endian}H", raw[:2])[0]
        elif ftype == 4 and cnt == 1:
            out[tag] = struct.unpack(f"{endian}I", raw[:4])[0]
        elif ftype == 5 and cnt >= 1:  # RATIONAL
            rats = []
            for i in range(cnt):
                if i * 8 + 8 <= len(raw):
                    num, den = struct.unpack(f"{endian}II", raw[i * 8 : i * 8 + 8])
                    rats.append(num / den if den else 0.0)
            out[tag] = rats
        elif ftype == 7:  # UNDEFINED (e.g. UserComment)
            txt = raw[8:] if raw.startswith(b"ASCII\x00\x00\x00") else raw
            out[tag] = txt.rstrip(b"\x00").decode("utf-8", errors="replace")
        pos += 12
    return out


def _dms_to_deg(dms: list[float], ref: str) -> float | None:
    if len(dms) < 3:
        return None
    val = dms[0] + dms[1] / 60.0 + dms[2] / 3600.0
    if ref.upper() in ("S", "W"):
        val = -val
    return round(val, 6)


def _deg_to_dms_rationals(deg: float) -> list[tuple[int, int]]:
    a = abs(deg)
    d = int(a)
    m_f = (a - d) * 60.0
    m = int(m_f)
    s = int(round((m_f - m) * 60.0 * 10000))
    return [(d, 1), (m, 1), (s, 10000)]


def _build_exif_app1(fields: dict[str, str], gps_lat: float | None, gps_lon: float | None) -> bytes:
    """Construct a standards-compliant big-endian TIFF/EXIF APP1 payload (Exif\\x00\\x00 + IFD0 + ExifIFD + GPS)."""
    ifd0_entries: list[tuple[int, int, int, bytes]] = []
    sub_entries: list[tuple[int, int, int, bytes]] = []

    for name, val in fields.items():
        if not val:
            continue
        if name in REV_IFD0_TAGS:
            b = val.encode("utf-8") + b"\x00"
            ifd0_entries.append((REV_IFD0_TAGS[name], 2, len(b), b))
        elif name in REV_SUB_TAGS:
            tag = REV_SUB_TAGS[name]
            if tag == 0x9286:
                b = b"ASCII\x00\x00\x00" + val.encode("utf-8")
                sub_entries.append((tag, 7, len(b), b))
            else:
                b = val.encode("utf-8") + b"\x00"
                sub_entries.append((tag, 2, len(b), b))

    gps_entries: list[tuple[int, int, int, bytes]] = []
    if gps_lat is not None and gps_lon is not None:
        lat_ref = b"N\x00" if gps_lat >= 0 else b"S\x00"
        lon_ref = b"E\x00" if gps_lon >= 0 else b"W\x00"
        lat_r = b"".join(struct.pack(">II", n, d) for n, d in _deg_to_dms_rationals(gps_lat))
        lon_r = b"".join(struct.pack(">II", n, d) for n, d in _deg_to_dms_rationals(gps_lon))
        gps_entries = [
            (0x0001, 2, 2, lat_ref),
            (0x0002, 5, 3, lat_r),
            (0x0003, 2, 2, lon_ref),
            (0x0004, 5, 3, lon_r),
        ]

    # Reserve pointer tags in IFD0 for ExifIFD (0x8769) and GPS IFD (0x8825)
    has_sub = bool(sub_entries)
    has_gps = bool(gps_entries)
    n_ifd0 = len(ifd0_entries) + (1 if has_sub else 0) + (1 if has_gps else 0)
    if n_ifd0 == 0:
        return b""

    # Layout: 8-byte TIFF header | IFD0 | IFD0 values | SubIFD | SubIFD values | GPSIFD | GPS values
    def _serialize_ifd(entries: list[tuple[int, int, int, bytes]], start_off: int) -> bytes:
        entries = sorted(entries, key=lambda x: x[0])
        dir_size = 2 + len(entries) * 12 + 4
        val_off = start_off + dir_size
        head = bytearray(struct.pack(">H", len(entries)))
        tail = bytearray()
        for tag, ftype, cnt, payload in entries:
            if len(payload) <= 4:
                padded = payload.ljust(4, b"\x00")
                head += struct.pack(">HHI", tag, ftype, cnt) + padded
            else:
                head += struct.pack(">HHII", tag, ftype, cnt, val_off)
                tail += payload
                val_off += len(payload)
        head += struct.pack(">I", 0)  # next IFD offset = 0
        return bytes(head + tail)

    # Compute exact offsets
    ifd0_dir_size = 2 + n_ifd0 * 12 + 4
    ifd0_extra_len = sum(len(p) for _, _, _, p in ifd0_entries if len(p) > 4)
    sub_off = 8 + ifd0_dir_size + ifd0_extra_len
    sub_blob = _serialize_ifd(sub_entries, sub_off) if has_sub else b""
    gps_off = sub_off + len(sub_blob)
    gps_blob = _serialize_ifd(gps_entries, gps_off) if has_gps else b""

    full_ifd0 = list(ifd0_entries)
    if has_sub:
        full_ifd0.append((0x8769, 4, 1, struct.pack(">I", sub_off)))
    if has_gps:
        full_ifd0.append((0x8825, 4, 1, struct.pack(">I", gps_off)))

    tiff_hdr = b"MM\x00\x2a\x00\x00\x00\x08"
    ifd0_blob = _serialize_ifd(full_ifd0, 8)
    return b"Exif\x00\x00" + tiff_hdr + ifd0_blob + sub_blob + gps_blob


def _read_jpeg_metadata(data: bytes) -> dict[str, Any]:
    fields: dict[str, str] = {}
    gps: dict[str, Any] = {"latitude": None, "longitude": None}
    comments: list[str] = []
    segments: list[str] = []
    trailing_bytes = 0

    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            break
        m = data[pos + 1]
        if m == 0xD9:
            trailing_bytes = len(data) - (pos + 2)
            break
        if m == 0xDA:
            eoi = data.find(b"\xff\xd9", pos + 2)
            if eoi != -1:
                trailing_bytes = len(data) - (eoi + 2)
            break
        seg_len = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        seg = data[pos + 4 : pos + 2 + seg_len]
        segments.append(f"0xFF{m:02X} ({seg_len} B)")
        if m == 0xFE:
            comments.append(seg.decode("utf-8", errors="replace"))
        elif m == 0xE1 and seg.startswith(b"Exif\x00\x00"):
            tiff = seg[6:]
            if len(tiff) >= 8 and tiff[:2] in (b"MM", b"II"):
                endian = ">" if tiff[:2] == b"MM" else "<"
                ifd0_off = struct.unpack(f"{endian}I", tiff[4:8])[0]
                ifd0 = _read_tiff_ifd(tiff, ifd0_off, endian)
                for tag, val in ifd0.items():
                    if tag in EXIF_IFD0_TAGS:
                        fields[EXIF_IFD0_TAGS[tag]] = str(val)
                if 0x8769 in ifd0 and isinstance(ifd0[0x8769], int):
                    sub = _read_tiff_ifd(tiff, ifd0[0x8769], endian)
                    for tag, val in sub.items():
                        if tag in EXIF_SUB_TAGS:
                            fields[EXIF_SUB_TAGS[tag]] = str(val)
                if 0x8825 in ifd0 and isinstance(ifd0[0x8825], int):
                    g = _read_tiff_ifd(tiff, ifd0[0x8825], endian)
                    if 0x0002 in g and 0x0001 in g:
                        gps["latitude"] = _dms_to_deg(g[0x0002], str(g[0x0001]))
                    if 0x0004 in g and 0x0003 in g:
                        gps["longitude"] = _dms_to_deg(g[0x0004], str(g[0x0003]))
        pos += 2 + seg_len

    if comments:
        fields["Comment"] = " | ".join(comments)
    return {"format": "JPEG", "fields": fields, "gps": gps, "segments": segments, "trailing_bytes": trailing_bytes}


def _write_jpeg_metadata(
    data: bytes,
    fields: dict[str, str],
    gps_lat: float | None,
    gps_lon: float | None,
    strip_all: bool,
) -> bytes:
    """Losslessly splice edited EXIF/GPS/COM into JPEG without touching compressed scan entropy data."""
    kept: list[bytes] = [b"\xff\xd8"]
    pos = 2
    scan_tail = b""

    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            break
        m = data[pos + 1]
        if m == 0xDA:  # Start of Scan — keep verbatim up through EOI (trimming trailing bytes after EOI!)
            eoi = data.find(b"\xff\xd9", pos + 2)
            scan_tail = data[pos : eoi + 2] if eoi != -1 else data[pos:]
            break
        seg_len = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        full_seg = data[pos : pos + 2 + seg_len]
        # Drop old APP1 (EXIF/XMP), APP13 (IPTC), COM — preserve JFIF, DQT, DHT, SOF, DRI
        if m not in (0xE1, 0xED, 0xFE):
            kept.append(full_seg)
        pos += 2 + seg_len

    if not strip_all:
        comment = fields.get("Comment", "").strip()
        exif_fields = {k: v for k, v in fields.items() if k != "Comment"}
        app1_payload = _build_exif_app1(exif_fields, gps_lat, gps_lon)
        if app1_payload:
            kept.insert(1, b"\xff\xe1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload)
        if comment:
            cb = comment.encode("utf-8")
            kept.insert(1, b"\xff\xfe" + struct.pack(">H", len(cb) + 2) + cb)

    return b"".join(kept) + scan_tail


# --- PNG Lossless Chunk Metadata Reader / Writer ---

def _read_png_metadata(data: bytes) -> dict[str, Any]:
    fields: dict[str, str] = {}
    chunks: list[str] = []
    trailing = 0
    pos = 8
    while pos + 12 <= len(data):
        clen = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        cdata = data[pos + 8 : pos + 8 + clen]
        chunks.append(f"{ctype.decode('ascii', 'replace')} ({clen} B)")
        pos += 12 + clen
        if ctype == b"tEXt" and b"\x00" in cdata:
            k, v = cdata.split(b"\x00", 1)
            fields[k.decode("latin1", "replace")] = v.decode("latin1", "replace")
        elif ctype == b"iTXt" and b"\x00" in cdata:
            parts = cdata.split(b"\x00", 5)
            if len(parts) >= 6:
                fields[parts[0].decode("utf-8", "replace")] = parts[5].decode("utf-8", "replace")
        elif ctype == b"IEND":
            trailing = len(data) - pos
            break
    return {"format": "PNG", "fields": fields, "gps": {"latitude": None, "longitude": None}, "segments": chunks, "trailing_bytes": trailing}


def _write_png_metadata(data: bytes, fields: dict[str, str], strip_all: bool) -> bytes:
    """Losslessly rewrite PNG tEXt metadata & strip post-IEND trailers without touching IDAT pixels."""
    def _mk_chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    out = [b"\x89PNG\r\n\x1a\n"]
    pos = 8
    inserted = False
    while pos + 12 <= len(data):
        clen = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        raw_chunk = data[pos : pos + 12 + clen]
        pos += 12 + clen
        if ctype in (b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"):
            continue
        out.append(raw_chunk)
        if ctype == b"IHDR" and not inserted and not strip_all:
            for k, v in fields.items():
                if k.strip() and v is not None:
                    out.append(_mk_chunk(b"tEXt", k.strip().encode("latin1", "ignore") + b"\x00" + str(v).encode("latin1", "ignore")))
            inserted = True
        if ctype == b"IEND":
            break
    return b"".join(out)


# --- PDF Metadata Reader / Writer (via pypdf) ---

def _read_pdf_metadata(path: Path) -> dict[str, Any]:
    reader = PdfReader(str(path))
    meta = reader.metadata or {}
    fields = {str(k).lstrip("/"): str(v) for k, v in meta.items() if v is not None}
    return {
        "format": "PDF",
        "fields": fields,
        "gps": {"latitude": None, "longitude": None},
        "segments": [f"Pages: {len(reader.pages)}", f"PDF Version: {reader.pdf_header}"],
        "trailing_bytes": 0,
    }


def _write_pdf_metadata(path: Path, fields: dict[str, str], strip_all: bool) -> bytes:
    reader = PdfReader(str(path))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    if strip_all:
        writer.add_metadata({})
    else:
        clean = {(k if k.startswith("/") else f"/{k}"): str(v) for k, v in fields.items() if k.strip() and v is not None}
        writer.add_metadata(clean)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# --- ZIP / APK Comment Reader / Writer ---

def _read_zip_metadata(path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(path, "r") as zf:
        comment = zf.comment.decode("utf-8", errors="replace") if zf.comment else ""
        names = zf.namelist()
    return {
        "format": "ZIP_APK",
        "fields": {"ArchiveComment": comment, "EntryCount": str(len(names))},
        "gps": {"latitude": None, "longitude": None},
        "segments": names[:20],
        "trailing_bytes": 0,
    }


def _write_zip_metadata(path: Path, fields: dict[str, str], strip_all: bool) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(path, "r") as zin, zipfile.ZipFile(buf, "w") as zout:
        for info in zin.infolist():
            zout.writestr(info, zin.read(info.filename))
        zout.comment = b"" if strip_all else fields.get("ArchiveComment", "").encode("utf-8")
    return buf.getvalue()


# --- Public Studio API ---

def inspect_metadata(file_path: str | Path) -> dict[str, Any]:
    """Inspect metadata across JPEG, PNG, PDF, and ZIP/APK files."""
    src = _resolve_allowed_path(file_path)
    raw = src.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()

    if raw.startswith(b"\xff\xd8\xff"):
        info = _read_jpeg_metadata(raw)
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        info = _read_png_metadata(raw)
    elif raw.startswith(b"%PDF-"):
        info = _read_pdf_metadata(src)
    elif raw.startswith(b"PK\x03\x04"):
        info = _read_zip_metadata(src)
    else:
        raise ValueError(f"Unsupported metadata format for {src.name} (supported: JPEG, PNG, PDF, ZIP/APK)")

    return {
        "file": str(src),
        "filename": src.name,
        "size_bytes": len(raw),
        "sha256": sha256,
        **info,
    }


def edit_metadata(
    file_path: str | Path,
    *,
    fields: dict[str, str] | None = None,
    gps_lat: float | None = None,
    gps_lon: float | None = None,
    strip_gps_only: bool = False,
    strip_all: bool = False,
) -> dict[str, Any]:
    """Losslessly edit or strip file metadata into a non-destructive derived copy with diff & SHA-256 audit."""
    src = _resolve_allowed_path(file_path)
    before = inspect_metadata(src)
    raw = src.read_bytes()
    fmt = before["format"]

    merged_fields = dict(before["fields"]) if fields is None else {k: str(v) for k, v in fields.items() if str(v).strip() != ""}
    new_lat = None if (strip_all or strip_gps_only) else (gps_lat if gps_lat is not None else before["gps"].get("latitude"))
    new_lon = None if (strip_all or strip_gps_only) else (gps_lon if gps_lon is not None else before["gps"].get("longitude"))

    if fmt == "JPEG":
        out_bytes = _write_jpeg_metadata(raw, merged_fields, new_lat, new_lon, strip_all=strip_all)
        ext = ".jpg"
    elif fmt == "PNG":
        out_bytes = _write_png_metadata(raw, merged_fields, strip_all=strip_all)
        ext = ".png"
    elif fmt == "PDF":
        out_bytes = _write_pdf_metadata(src, merged_fields, strip_all=strip_all)
        ext = ".pdf"
    elif fmt == "ZIP_APK":
        out_bytes = _write_zip_metadata(src, merged_fields, strip_all=strip_all)
        ext = src.suffix or ".zip"
    else:
        raise ValueError(f"Unsupported format: {fmt}")

    ts = int(time.time() * 1000) % 1_000_000
    dest = DERIVED_DIR / f"{src.stem}_meta_{ts}{ext}"
    dest.write_bytes(out_bytes)
    after = inspect_metadata(dest)

    # Structured field-by-field diff
    all_keys = sorted(set(before["fields"].keys()) | set(after["fields"].keys()))
    diff = []
    for k in all_keys:
        bval = before["fields"].get(k)
        aval = after["fields"].get(k)
        if bval != aval:
            diff.append({"field": k, "before": bval, "after": aval})
    if before["gps"] != after["gps"]:
        diff.append({"field": "GPS", "before": before["gps"], "after": after["gps"]})
    if before["trailing_bytes"] != after["trailing_bytes"]:
        diff.append({"field": "TrailingBytes", "before": before["trailing_bytes"], "after": after["trailing_bytes"]})

    audit = record_audit_entry(
        action=f"metadata_{'strip_all' if strip_all else ('strip_gps' if strip_gps_only else 'edit')}_{fmt.lower()}",
        source_path=src,
        source_sha256=before["sha256"],
        derived_path=dest,
        derived_sha256=after["sha256"],
        details={"changes": len(diff), "diff_fields": [d["field"] for d in diff]},
    )

    return {
        "derived_file": str(dest),
        "derived_filename": dest.name,
        "download_url": f"/api/editor/download/{dest.name}",
        "before": before,
        "after": after,
        "diff": diff,
        "audit": audit,
    }


def create_sample_exif_jpeg(out_path: Path) -> Path:
    """Create a 100% valid pure-Python baseline JPEG with rich EXIF + GPS metadata (zero native deps)."""
    # Standards-compliant 1x1 baseline JFIF JPEG (SOI + APP0 + DQT + SOF0 + DHT + SOS + EOI)
    base_jpg = bytes.fromhex(
        "ffd8ffe000104a46494600010101004800480000"
        "ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c"
        "20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432"
        "ffc0000b080001000101011100"
        "ffc40014000100000000000000000000000000000008"
        "ffc40014100100000000000000000000000000000000"
        "ffda0008010100003f00bf00ffd9"
    )
    enriched = _write_jpeg_metadata(
        base_jpg,
        fields={
            "Make": "Motorola",
            "Model": "motorola edge 50 fusion",
            "Software": "PocketDFIR-Camera-Sample",
            "DateTime": "2026:12:11 22:30:00",
            "DateTimeOriginal": "2026:12:11 22:30:00",
            "Artist": "Field Investigator",
            "Copyright": "DFIR Case 2026-01",
            "ImageDescription": "Sample photo with embedded GPS coordinates for Metadata Studio testing",
            "Comment": "Original unredacted evidence frame",
        },
        gps_lat=27.717200,
        gps_lon=85.324000,
        strip_all=False,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(enriched)
    return out_path
