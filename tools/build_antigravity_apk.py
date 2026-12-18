"""Build, Package, ZipAlign, v1/v2/v3 Sign & Verify Antigravity Mobile IDE APK on Android ARM64."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
TOOLCHAIN = ROOT / ".android_toolchain"
IDE_DIR = ROOT / "android_ide"
SRC_DIR = IDE_DIR / "app" / "src" / "main" / "java"
ASSETS_DIR = IDE_DIR / "app" / "src" / "main" / "assets"
BUILD_DIR = IDE_DIR / "build"
DIST_DIR = ROOT / "dist"


# --- 1. Minimalist Flat Techie Antigravity / ALT Gemini Icon (192x192 RGBA PNG) ---

def _png_chunk(ctype: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def generate_minimal_icon_png(size: int = 192) -> bytes:
    """Render a crisp, flat dark-slate geometric Antigravity / ALT Gemini icon."""
    rows = bytearray()
    cx = cy = (size - 1) / 2.0
    r_corner = size * 0.22
    pad = size * 0.05
    inner_half = size / 2.0 - pad

    for y in range(size):
        rows.append(0)  # PNG filter None
        dy = y - cy
        for x in range(size):
            dx = x - cx
            # Signed distance to rounded square
            qx = abs(dx) - (inner_half - r_corner)
            qy = abs(dy) - (inner_half - r_corner)
            sd_box = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r_corner
            if sd_box > 1.0:
                rows.extend((0, 0, 0, 0))
                continue

            # Base flat dark slate (#111822) with crisp subtle border (#2b3c52)
            r, g, b, a = 17, 24, 34, 255
            if sd_box > -size * 0.028:
                r, g, b = 43, 60, 82

            # 4-point Gemini/Antigravity astroid prism (|dx/R|^0.62 + |dy/R|^0.62 <= 1)
            star_r = size * 0.34
            nx = abs(dx) / star_r
            ny = abs(dy) / star_r
            if (nx ** 0.62 + ny ** 0.62) <= 1.0:
                r, g, b = 88, 180, 232  # Calm flat cyan (#58b4e8)

            # Deep obsidian center dot
            if math.hypot(dx, dy) <= size * 0.072:
                r, g, b = 11, 16, 23

            # Soft mint accent node in top-right (#42c98d)
            if math.hypot(dx - size * 0.255, dy + size * 0.245) <= size * 0.058:
                r, g, b = 66, 201, 141

            # Soft outer edge anti-alias
            if sd_box > 0.0:
                a = max(0, min(255, int(255 * (1.0 - sd_box))))
            rows.extend((r, g, b, a))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 9)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


# --- 2. AOSP Spec-Compliant UTF-16 ResStringPool Builder ---

def build_string_pool_utf16(strings: list[str]) -> bytes:
    """Build an AOSP ResStringPool_header chunk (type=0x0001) using UTF-16LE (universally compatible)."""
    n = len(strings)
    offsets: list[int] = []
    blob = bytearray()
    for s in strings:
        offsets.append(len(blob))
        u16 = s.encode("utf-16le")
        char_len = len(u16) // 2
        if char_len > 0x7FFF:
            blob += struct.pack("<HH", 0x8000 | (char_len >> 16), char_len & 0xFFFF)
        else:
            blob += struct.pack("<H", char_len)
        blob += u16 + b"\x00\x00"
    while len(blob) % 4 != 0:
        blob.append(0)

    header_size = 28
    strings_start = header_size + 4 * n
    chunk_size = strings_start + len(blob)
    hdr = struct.pack(
        "<HHIIIIIII",
        0x0001,         # RES_STRING_POOL_TYPE
        header_size,
        chunk_size,
        n,              # stringCount
        0,              # styleCount
        0,              # flags (UTF-16)
        strings_start,
        0,              # stylesStart
        0,
    )[:28]
    # Note: ResStringPool_header has exactly 7 uint32 fields after type(u16)+hdrSize(u16) = 4 + 24 = 28 bytes!
    hdr = struct.pack("<HHIIIIII", 0x0001, 28, chunk_size, n, 0, 0, strings_start, 0)
    off_bytes = b"".join(struct.pack("<I", o) for o in offsets)
    return hdr + off_bytes + bytes(blob)


# --- 3. AOSP Spec-Compliant resources.arsc Builder ---

def build_resources_arsc(app_name: str, icon_path: str, package_name: str) -> bytes:
    """Build a valid AOSP RES_TABLE_TYPE (0x0002) resources.arsc with:
      - 0x7f010000 = @string/app_name
      - 0x7f020000 = @mipmap/ic_launcher
    """
    global_pool = build_string_pool_utf16([app_name, icon_path])
    type_pool = build_string_pool_utf16(["string", "mipmap"])
    key_pool = build_string_pool_utf16(["app_name", "ic_launcher"])

    def make_single_string_type(type_id: int, key_idx: int, global_str_idx: int) -> bytes:
        # ResTable_typeSpec (0x0202): headerSize=16, size=20 (1 entry flag uint32)
        type_spec = struct.pack("<HHIBBHII", 0x0202, 16, 20, type_id, 0, 0, 1, 0)

        # ResTable_type (0x0201): headerSize = 20 + 64 (ResTable_config) = 84 bytes
        # ResTable_config: 64 bytes with size=64 at offset 0 (all other fields 0 = default config)
        config = struct.pack("<I", 64) + b"\x00" * 60
        entries_start = 84 + 4  # 84 hdr + 1 uint32 entry offset
        # Entry 0: ResTable_entry (size=8, flags=0, key=key_idx) + Res_value (size=8, res0=0, dataType=0x03, data=global_str_idx)
        entry_data = struct.pack("<HHIIHBB I".replace(" ", ""), 8, 0, key_idx, 0, 8, 0, 0x03, global_str_idx)
        # Wait: ResTable_entry is 8 bytes: uint16 size, uint16 flags, uint32 key.index!
        entry_data = struct.pack("<HHIHBBI", 8, 0, key_idx, 8, 0, 0x03, global_str_idx)
        assert len(entry_data) == 16
        type_chunk_size = entries_start + len(entry_data)
        type_hdr = struct.pack("<HHIBBHII", 0x0201, 84, type_chunk_size, type_id, 0, 0, 1, entries_start) + config
        assert len(type_hdr) == 84
        return type_spec + type_hdr + struct.pack("<I", 0) + entry_data

    t_string = make_single_string_type(type_id=1, key_idx=0, global_str_idx=0)
    t_mipmap = make_single_string_type(type_id=2, key_idx=1, global_str_idx=1)

    # ResTable_package (0x0200): headerSize = 288 bytes
    pkg_name_u16 = package_name.encode("utf-16le")
    pkg_name_padded = pkg_name_u16 + b"\x00" * (256 - len(pkg_name_u16))
    type_strings_off = 288
    key_strings_off = 288 + len(type_pool)
    pkg_body = type_pool + key_pool + t_string + t_mipmap
    pkg_size = 288 + len(pkg_body)
    pkg_hdr = (
        struct.pack("<HHII", 0x0200, 288, pkg_size, 0x7F)
        + pkg_name_padded
        + struct.pack("<IIIII", type_strings_off, 2, key_strings_off, 2, 0)
    )
    assert len(pkg_hdr) == 288
    pkg_chunk = pkg_hdr + pkg_body

    total_size = 12 + len(global_pool) + len(pkg_chunk)
    table_hdr = struct.pack("<HHII", 0x0002, 12, total_size, 1)
    return table_hdr + global_pool + pkg_chunk


# --- 4. AOSP Spec-Compliant Binary AndroidManifest.xml (AXML) Builder ---

ANDROID_NS = "http://schemas.android.com/apk/res/android"

# Exact verified Android 35 android.R.attr IDs from android-35.jar
ATTR_IDS: dict[str, int] = {
    "theme": 0x01010000,
    "label": 0x01010001,
    "icon": 0x01010002,
    "name": 0x01010003,
    "exported": 0x01010010,
    "launchMode": 0x0101001D,
    "configChanges": 0x0101001F,
    "minSdkVersion": 0x0101020C,
    "versionCode": 0x0101021B,
    "versionName": 0x0101021C,
    "windowSoftInputMode": 0x0101022B,
    "targetSdkVersion": 0x01010270,
    "allowBackup": 0x01010280,
    "usesCleartextTraffic": 0x010104EC,
}


def build_binary_manifest() -> bytes:
    """Compile Play-Store-ready AndroidManifest.xml (minSdk 26, targetSdk 35, exported=true, usesCleartextTraffic=false)."""
    # String indices 0..len(ATTR_IDS)-1 MUST correspond 1-to-1 with RES_XML_RESOURCE_MAP_TYPE
    attr_names_ordered = list(ATTR_IDS.keys())
    res_map_ids = [ATTR_IDS[k] for k in attr_names_ordered]

    pool_list: list[str] = list(attr_names_ordered)
    pool_idx: dict[str, int] = {s: i for i, s in enumerate(pool_list)}

    def sidx(s: str | None) -> int:
        if s is None:
            return 0xFFFFFFFF
        if s not in pool_idx:
            pool_idx[s] = len(pool_list)
            pool_list.append(s)
        return pool_idx[s]

    # Pre-register namespace & tag strings
    ns_prefix = sidx("android")
    ns_uri = sidx(ANDROID_NS)

    # Element builder helper: attr tuple = (ns_str_or_None, attr_name, raw_str_or_None, val_type, val_data)
    xml_chunks = bytearray()
    line_no = 1

    # START_NAMESPACE (0x0100)
    xml_chunks += struct.pack("<HHIIIIII", 0x0100, 16, 24, line_no, 0xFFFFFFFF, ns_prefix, ns_uri, 0)[:24]
    xml_chunks = bytearray(struct.pack("<HHIIIII", 0x0100, 16, 24, line_no, 0xFFFFFFFF, ns_prefix, ns_uri))

    def start_elem(tag: str, attrs: list[tuple[str | None, str, str | None, int, int]]) -> None:
        nonlocal line_no
        line_no += 1
        # AOSP requires attributes with resource IDs sorted ascending, non-resource attrs after
        def sort_key(a: tuple[str | None, str, str | None, int, int]) -> tuple[int, int]:
            if a[0] == ANDROID_NS and a[1] in ATTR_IDS:
                return (0, ATTR_IDS[a[1]])
            return (1, sidx(a[1]))

        sorted_attrs = sorted(attrs, key=sort_key)
        attr_blob = bytearray()
        for ns, aname, raw_s, vtype, vdata in sorted_attrs:
            raw_idx = sidx(raw_s) if raw_s is not None else 0xFFFFFFFF
            if vtype == 0x03:  # TYPE_STRING: data IS the string pool index
                vdata = raw_idx
            attr_blob += struct.pack(
                "<IIIHBBI",
                sidx(ns),
                sidx(aname),
                raw_idx,
                8,          # Res_value.size
                0,          # res0
                vtype,
                vdata & 0xFFFFFFFF,
            )
        chunk_size = 36 + len(attr_blob)
        xml_chunks.extend(
            struct.pack(
                "<HHIIIIIIHHHHHH",
                0x0102,         # RES_XML_START_ELEMENT_TYPE
                16,             # headerSize
                chunk_size,
                line_no,
                0xFFFFFFFF,     # comment
                0xFFFFFFFF,     # element ns
                sidx(tag),
                20,             # attributeStart
                20,             # attributeSize
                len(sorted_attrs),
                0,              # idIndex
                0,              # classIndex
                0,              # styleIndex
                0,
            )[:36]
        )
        # Exact ResXMLTree_attrExt (20 bytes): ns(4), name(4), attrStart(2), attrSize(2), attrCount(2), idIdx(2), classIdx(2), styleIdx(2)
        # Re-pack cleanly: 16-byte node header + 20-byte attrExt = 36 bytes!
        del xml_chunks[-36:]
        xml_chunks.extend(
            struct.pack(
                "<HHIIIIIHHHHHH",
                0x0102, 16, chunk_size, line_no, 0xFFFFFFFF,
                0xFFFFFFFF, sidx(tag), 20, 20, len(sorted_attrs), 0, 0, 0,
            )
        )
        xml_chunks.extend(attr_blob)

    def end_elem(tag: str) -> None:
        nonlocal line_no
        line_no += 1
        xml_chunks.extend(struct.pack("<HHIIIII", 0x0103, 16, 24, line_no, 0xFFFFFFFF, 0xFFFFFFFF, sidx(tag)))

    T_REF, T_STR, T_INT, T_HEX, T_BOOL = 0x01, 0x03, 0x10, 0x11, 0x12

    # <manifest package="com.antigravity.ide" android:versionCode="1" android:versionName="1.0.0">
    start_elem(
        "manifest",
        [
            (None, "package", "com.antigravity.ide", T_STR, 0),
            (ANDROID_NS, "versionCode", None, T_INT, 1),
            (ANDROID_NS, "versionName", "1.0.0", T_STR, 0),
        ],
    )

    # <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="35" />
    start_elem(
        "uses-sdk",
        [
            (ANDROID_NS, "minSdkVersion", None, T_INT, 26),
            (ANDROID_NS, "targetSdkVersion", None, T_INT, 35),
        ],
    )
    end_elem("uses-sdk")

    # Play-Store-safe minimal permissions ONLY
    for perm in ("android.permission.INTERNET", "android.permission.ACCESS_NETWORK_STATE"):
        start_elem("uses-permission", [(ANDROID_NS, "name", perm, T_STR, 0)])
        end_elem("uses-permission")

    # <application android:label="@string/app_name" android:icon="@mipmap/ic_launcher" ...>
    start_elem(
        "application",
        [
            (ANDROID_NS, "label", None, T_REF, 0x7F010000),
            (ANDROID_NS, "icon", None, T_REF, 0x7F020000),
            (ANDROID_NS, "theme", None, T_REF, 0x0103022E),         # Theme.Material.NoActionBar
            (ANDROID_NS, "allowBackup", None, T_BOOL, 0),
            (ANDROID_NS, "usesCleartextTraffic", None, T_BOOL, 0),
        ],
    )

    # <activity android:name="com.antigravity.ide.MainActivity" android:exported="true" ...>
    start_elem(
        "activity",
        [
            (ANDROID_NS, "name", "com.antigravity.ide.MainActivity", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0xFFFFFFFF),
            (ANDROID_NS, "launchMode", None, T_INT, 1),             # singleTop
            (ANDROID_NS, "configChanges", None, T_HEX, 0x04A0),     # orientation|screenSize|keyboardHidden
            (ANDROID_NS, "windowSoftInputMode", None, T_HEX, 0x10), # adjustResize
        ],
    )

    start_elem("intent-filter", [])
    start_elem("action", [(ANDROID_NS, "name", "android.intent.action.MAIN", T_STR, 0)])
    end_elem("action")
    start_elem("category", [(ANDROID_NS, "name", "android.intent.category.LAUNCHER", T_STR, 0)])
    end_elem("category")
    end_elem("intent-filter")

    end_elem("activity")
    end_elem("application")
    end_elem("manifest")

    # END_NAMESPACE (0x0101)
    line_no += 1
    xml_chunks.extend(struct.pack("<HHIIIII", 0x0101, 16, 24, line_no, 0xFFFFFFFF, ns_prefix, ns_uri))

    str_pool = build_string_pool_utf16(pool_list)
    res_map = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(res_map_ids)) + b"".join(struct.pack("<I", r) for r in res_map_ids)

    total = 8 + len(str_pool) + len(res_map) + len(xml_chunks)
    return struct.pack("<HHI", 0x0003, 8, total) + str_pool + res_map + bytes(xml_chunks)


# --- 5. Strict 4-Byte Zip-Aligned APK Writer ---

def write_aligned_apk(out_path: Path, entries: list[tuple[str, bytes, bool]]) -> dict[str, int]:
    """Write a ZIP archive where uncompressed (store=True) entries are guaranteed 4-byte aligned."""
    buf = bytearray()
    central = bytearray()
    offsets: dict[str, int] = {}

    for name, data, store in entries:
        name_b = name.encode("utf-8")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        if store:
            method = 0
            comp = data
            # Compute exact padding so local_offset + 30 + len(name) + len(extra) is divisible by 4
            data_pos = len(buf) + 30 + len(name_b)
            pad_len = (-data_pos) % 4
            extra = b"\x00" * pad_len
        else:
            method = 8
            co = zlib.compressobj(9, zlib.DEFLATED, -15)
            comp = co.compress(data) + co.flush()
            extra = b""

        local_off = len(buf)
        data_start = local_off + 30 + len(name_b) + len(extra)
        if store:
            assert data_start % 4 == 0, f"{name} not 4-byte aligned!"
        offsets[name] = data_start

        buf += struct.pack(
            "<IHHHHHIIIHH",
            0x04034B50, 20, 0, method, 0, 0, crc, len(comp), len(data), len(name_b), len(extra),
        )
        buf += name_b + extra + comp

        central += struct.pack(
            "<IHHHHHHIIIHHHHHII",
            0x02014B50, 20, 20, 0, method, 0, 0, crc, len(comp), len(data),
            len(name_b), 0, 0, 0, 0, 0, local_off,
        )
        central += name_b

    cd_off = len(buf)
    buf += central
    buf += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(central), cd_off, 0)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(buf))
    return offsets


def build_apk() -> Path:
    android_jar = TOOLCHAIN / "android-35.jar"
    r8_jar = TOOLCHAIN / "r8.jar"
    apksig_jar = TOOLCHAIN / "apksig.jar"
    for req in (android_jar, r8_jar, apksig_jar):
        if not req.exists():
            raise FileNotFoundError(f"Missing Android build jar: {req}")

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    classes_dir = BUILD_DIR / "classes"
    dex_dir = BUILD_DIR / "dex"
    signer_dir = BUILD_DIR / "signer"
    classes_dir.mkdir(parents=True)
    dex_dir.mkdir(parents=True)
    signer_dir.mkdir(parents=True)

    # 1. Compile Android IDE Java sources against official Android 35 SDK
    java_files = sorted(str(p) for p in SRC_DIR.rglob("*.java"))
    print(f"[1/6] Compiling {len(java_files)} Java sources against Android API 35...")
    subprocess.run(
        ["javac", "-source", "11", "-target", "11", "-Xlint:-options", "-cp", str(android_jar), "-d", str(classes_dir), *java_files],
        check=True,
    )

    # 2. DEX with Google's official D8 (r8.jar)
    class_files = sorted(str(p) for p in classes_dir.rglob("*.class"))
    print(f"[2/6] Running Google D8 on {len(class_files)} .class files (min-api 26)...")
    subprocess.run(
        ["java", "-cp", str(r8_jar), "com.android.tools.r8.D8", "--release", "--min-api", "26", "--lib", str(android_jar), "--output", str(dex_dir), *class_files],
        check=True,
    )
    dex_bytes = (dex_dir / "classes.dex").read_bytes()

    # 3. Generate minimalist flat icon, resources.arsc & binary AndroidManifest.xml
    print("[3/6] Compiling binary AndroidManifest.xml, resources.arsc & minimalist launcher icon...")
    icon_png = generate_minimal_icon_png(192)
    res_arsc = build_resources_arsc("Antigravity IDE", "res/mipmap-xxxhdpi/ic_launcher.png", "com.antigravity.ide")
    manifest_axml = build_binary_manifest()
    ide_html = (ASSETS_DIR / "ide.html").read_bytes()

    # 4. Pack 4-byte zip-aligned unsigned APK (resources.arsc & icon STORED uncompressed!)
    unsigned_apk = BUILD_DIR / "Antigravity-IDE-unsigned.apk"
    print("[4/6] Packing 4-byte aligned unsigned APK...")
    offsets = write_aligned_apk(
        unsigned_apk,
        [
            ("resources.arsc", res_arsc, True),
            ("res/mipmap-xxxhdpi/ic_launcher.png", icon_png, True),
            ("AndroidManifest.xml", manifest_axml, False),
            ("classes.dex", dex_bytes, False),
            ("assets/ide.html", ide_html, False),
        ],
    )
    print(f"      resources.arsc offset={offsets['resources.arsc']} (mod4={offsets['resources.arsc'] % 4})")

    # 5. Generate PKCS12 release keystore if needed & compile ApkSignAndVerify helper
    ks_path = IDE_DIR / "antigravity-release.keystore"
    if not ks_path.exists():
        print("[5/6] Generating 2048-bit RSA release keystore...")
        subprocess.run(
            [
                "keytool", "-genkeypair", "-v",
                "-keystore", str(ks_path),
                "-storetype", "PKCS12",
                "-storepass", "antigravity2026",
                "-alias", "antigravity",
                "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                "-dname", "CN=Antigravity IDE, OU=Mobile Engineering, O=ALT Gemini, L=Local, ST=Android, C=US",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    subprocess.run(
        ["javac", "-cp", str(apksig_jar), "-d", str(signer_dir), str(ROOT / "tools" / "ApkSignAndVerify.java")],
        check=True,
    )

    # 6. Sign with Google official apksig (v1 + v2 + v3) and verify!
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    signed_apk = DIST_DIR / "Antigravity-IDE-v1.0.0.apk"
    print("[6/6] Signing with Google apksig (Scheme v1 + v2 + v3) & verifying...")
    res = subprocess.run(
        [
            "java", "-cp", f"{signer_dir}:{apksig_jar}",
            "ApkSignAndVerify",
            str(unsigned_apk), str(signed_apk), str(ks_path), "antigravity2026", "antigravity",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    print("     ", res.stdout.strip())
    print(f"SUCCESS: Built & verified {signed_apk} ({signed_apk.stat().st_size / 1024:.1f} KB)")
    return signed_apk


if __name__ == "__main__":
    build_apk()
