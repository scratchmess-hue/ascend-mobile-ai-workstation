"""Build, DEX (Google D8), Package (AOSP AXML + ARSC), ZipAlign, v2/v3 Sign & Verify
Antigravity Workstation APK directly on Android ARM64.
"""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT.parent
TOOLCHAIN = WORKSPACE / ".android_toolchain"
TC_KOTLIN = TOOLCHAIN / "kotlin"
BUILD_DIR = ROOT / ".apk_build"
DIST_DIR = ROOT / "dist"
TOP_DIST = WORKSPACE / "dist"

ANDROID_NS = "http://schemas.android.com/apk/res/android"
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
    "foregroundServiceType": 0x01010599,
}


def _png_chunk(ctype: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def generate_icon_png(size: int = 192) -> bytes:
    rows = bytearray()
    cx = cy = (size - 1) / 2.0
    r_corner = size * 0.24
    pad = size * 0.04
    inner_half = size / 2.0 - pad
    for y in range(size):
        rows.append(0)
        dy = y - cy
        for x in range(size):
            dx = x - cx
            qx = abs(dx) - (inner_half - r_corner)
            qy = abs(dy) - (inner_half - r_corner)
            sd_box = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r_corner
            if sd_box > 1.0:
                rows.extend((0, 0, 0, 0))
                continue
            r, g, b, a = 9, 11, 16, 255
            if sd_box > -size * 0.026:
                r, g, b = 0, 229, 255
            # Terminal >_ chevron + cursor glow
            if -size * 0.22 <= dx <= -size * 0.02 and abs(abs(dy) - abs(dx + size * 0.02) * 0.9) < size * 0.045:
                r, g, b = 0, 230, 118
            if size * 0.03 <= dx <= size * 0.24 and size * 0.12 <= dy <= size * 0.19:
                r, g, b = 0, 229, 255
            if sd_box > 0.0:
                a = max(0, min(255, int(255 * (1.0 - sd_box))))
            rows.extend((r, g, b, a))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 9)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def build_string_pool_utf16(strings: list[str]) -> bytes:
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
    strings_start = 28 + 4 * n
    chunk_size = strings_start + len(blob)
    hdr = struct.pack("<HHIIIIII", 0x0001, 28, chunk_size, n, 0, 0, strings_start, 0)
    return hdr + b"".join(struct.pack("<I", o) for o in offsets) + bytes(blob)


def build_resources_arsc(app_name: str, icon_path: str, package_name: str) -> bytes:
    global_pool = build_string_pool_utf16([app_name, icon_path])
    type_pool = build_string_pool_utf16(["string", "mipmap"])
    key_pool = build_string_pool_utf16(["app_name", "ic_launcher"])

    def make_type(type_id: int, entries: list[tuple[int, int]]) -> bytes:
        n = len(entries)
        type_spec = struct.pack("<HHIBBHI", 0x0202, 16, 16 + 4 * n, type_id, 0, 0, n) + (b"\x00\x00\x00\x00" * n)
        config = struct.pack("<I", 64) + b"\x00" * 60
        entries_start = 84 + 4 * n
        offsets_blob = bytearray()
        data_blob = bytearray()
        for key_idx, global_str_idx in entries:
            offsets_blob += struct.pack("<I", len(data_blob))
            data_blob += struct.pack("<HHIHBBI", 8, 0, key_idx, 8, 0, 0x03, global_str_idx)
        type_hdr = struct.pack("<HHIBBHII", 0x0201, 84, entries_start + len(data_blob), type_id, 0, 0, n, entries_start) + config
        return type_spec + type_hdr + bytes(offsets_blob) + bytes(data_blob)

    t_string = make_type(1, [(0, 0)])
    t_mipmap = make_type(2, [(1, 1)])
    pkg_name_u16 = package_name.encode("utf-16le")
    pkg_name_padded = pkg_name_u16 + b"\x00" * (256 - len(pkg_name_u16))
    pkg_body = type_pool + key_pool + t_string + t_mipmap
    pkg_hdr = (
        struct.pack("<HHII", 0x0200, 288, 288 + len(pkg_body), 0x7F)
        + pkg_name_padded
        + struct.pack("<IIIII", 288, 2, 288 + len(type_pool), 2, 0)
    )
    pkg_chunk = pkg_hdr + pkg_body
    total_size = 12 + len(global_pool) + len(pkg_chunk)
    return struct.pack("<HHII", 0x0002, 12, total_size, 1) + global_pool + pkg_chunk


def build_manifest_axml() -> bytes:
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

    ns_prefix = sidx("android")
    ns_uri = sidx(ANDROID_NS)
    line_no = 1
    xml_chunks = bytearray(struct.pack("<HHIIIII", 0x0100, 16, 24, line_no, 0xFFFFFFFF, ns_prefix, ns_uri))

    def start_elem(tag: str, attrs: list[tuple[str | None, str, str | None, int, int]]) -> None:
        nonlocal line_no
        line_no += 1
        sorted_attrs = sorted(
            attrs,
            key=lambda a: (0, ATTR_IDS[a[1]]) if (a[0] == ANDROID_NS and a[1] in ATTR_IDS) else (1, sidx(a[1])),
        )
        attr_blob = bytearray()
        for ns, aname, raw_s, vtype, vdata in sorted_attrs:
            raw_idx = sidx(raw_s) if raw_s is not None else 0xFFFFFFFF
            if vtype == 0x03:
                vdata = raw_idx
            attr_blob += struct.pack("<IIIHBBI", sidx(ns), sidx(aname), raw_idx, 8, 0, vtype, vdata & 0xFFFFFFFF)
        chunk_size = 36 + len(attr_blob)
        xml_chunks.extend(
            struct.pack("<HHIIIIIHHHHHH", 0x0102, 16, chunk_size, line_no, 0xFFFFFFFF, 0xFFFFFFFF, sidx(tag), 20, 20, len(sorted_attrs), 0, 0, 0)
        )
        xml_chunks.extend(attr_blob)

    def end_elem(tag: str) -> None:
        nonlocal line_no
        line_no += 1
        xml_chunks.extend(struct.pack("<HHIIIII", 0x0103, 16, 24, line_no, 0xFFFFFFFF, 0xFFFFFFFF, sidx(tag)))

    T_REF, T_STR, T_INT, T_HEX, T_BOOL = 0x01, 0x03, 0x10, 0x11, 0x12

    start_elem("manifest", [
        (None, "package", "com.antigravity.workstation", T_STR, 0),
        (ANDROID_NS, "versionCode", None, T_INT, 4),
        (ANDROID_NS, "versionName", "1.2.0", T_STR, 0),
    ])
    start_elem("uses-sdk", [
        (ANDROID_NS, "minSdkVersion", None, T_INT, 28),
        (ANDROID_NS, "targetSdkVersion", None, T_INT, 35),
    ])
    end_elem("uses-sdk")

    for perm in (
        "android.permission.INTERNET",
        "android.permission.ACCESS_NETWORK_STATE",
        "android.permission.FOREGROUND_SERVICE",
        "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
        "android.permission.POST_NOTIFICATIONS",
        "android.permission.WAKE_LOCK",
        "android.permission.RECEIVE_BOOT_COMPLETED",
        "android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS",
    ):
        start_elem("uses-permission", [(ANDROID_NS, "name", perm, T_STR, 0)])
        end_elem("uses-permission")

    start_elem("application", [
        (ANDROID_NS, "label", None, T_REF, 0x7F010000),
        (ANDROID_NS, "icon", None, T_REF, 0x7F020000),
        (ANDROID_NS, "theme", None, T_REF, 0x0103022E),
        (ANDROID_NS, "allowBackup", None, T_BOOL, 0),
        (ANDROID_NS, "usesCleartextTraffic", None, T_BOOL, 0xFFFFFFFF),
    ])

    start_elem("activity", [
        (ANDROID_NS, "name", "com.antigravity.workstation.WorkstationActivity", T_STR, 0),
        (ANDROID_NS, "exported", None, T_BOOL, 0xFFFFFFFF),
        (ANDROID_NS, "launchMode", None, T_INT, 2),
        (ANDROID_NS, "configChanges", None, T_HEX, 0x04A0),
        (ANDROID_NS, "windowSoftInputMode", None, T_HEX, 0x10),
    ])
    start_elem("intent-filter", [])
    start_elem("action", [(ANDROID_NS, "name", "android.intent.action.MAIN", T_STR, 0)])
    end_elem("action")
    start_elem("category", [(ANDROID_NS, "name", "android.intent.category.LAUNCHER", T_STR, 0)])
    end_elem("category")
    end_elem("intent-filter")
    end_elem("activity")

    start_elem("service", [
        (ANDROID_NS, "name", "com.antigravity.workstation.WorkstationKeepaliveService", T_STR, 0),
        (ANDROID_NS, "exported", None, T_BOOL, 0),
        (ANDROID_NS, "foregroundServiceType", None, T_HEX, 0x00000001),
    ])
    end_elem("service")

    start_elem("receiver", [
        (ANDROID_NS, "name", "com.antigravity.workstation.WorkstationBootReceiver", T_STR, 0),
        (ANDROID_NS, "exported", None, T_BOOL, 0xFFFFFFFF),
    ])
    start_elem("intent-filter", [])
    start_elem("action", [(ANDROID_NS, "name", "android.intent.action.BOOT_COMPLETED", T_STR, 0)])
    end_elem("action")
    start_elem("action", [(ANDROID_NS, "name", "android.intent.action.MY_PACKAGE_REPLACED", T_STR, 0)])
    end_elem("action")
    end_elem("intent-filter")
    end_elem("receiver")

    end_elem("application")
    end_elem("manifest")

    line_no += 1
    xml_chunks.extend(struct.pack("<HHIIIII", 0x0101, 16, 24, line_no, 0xFFFFFFFF, ns_prefix, ns_uri))

    str_pool = build_string_pool_utf16(pool_list)
    res_map = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(res_map_ids)) + b"".join(struct.pack("<I", r) for r in res_map_ids)
    total = 8 + len(str_pool) + len(res_map) + len(xml_chunks)
    return struct.pack("<HHI", 0x0003, 8, total) + str_pool + res_map + bytes(xml_chunks)


def write_aligned_apk(out_path: Path, entries: list[tuple[str, bytes, bool]]) -> None:
    buf = bytearray()
    central = bytearray()
    for name, data, store in entries:
        name_b = name.encode("utf-8")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        if store:
            method, comp = 0, data
            pad_len = (-(len(buf) + 30 + len(name_b))) % 4
            extra = b"\x00" * pad_len
        else:
            method = 8
            co = zlib.compressobj(9, zlib.DEFLATED, -15)
            comp = co.compress(data) + co.flush()
            extra = b""
        local_off = len(buf)
        buf += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, method, 0, 0, crc, len(comp), len(data), len(name_b), len(extra))
        buf += name_b + extra + comp
        central += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, method, 0, 0, crc, len(comp), len(data), len(name_b), 0, 0, 0, 0, 0, local_off)
        central += name_b
    cd_off = len(buf)
    buf += central
    buf += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(central), cd_off, 0)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(buf))


def build_apk() -> Path:
    android_jar = TOOLCHAIN / "android-35.jar"
    r8_jar = TOOLCHAIN / "r8.jar"
    apksig_jar = TOOLCHAIN / "apksig.jar"

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    dex_dir = BUILD_DIR / "dex"
    signer_dir = BUILD_DIR / "signer"
    dex_dir.mkdir(parents=True)
    signer_dir.mkdir(parents=True)

    compiler_cp = ":".join(
        str(TC_KOTLIN / j)
        for j in ("kotlin-compiler-embeddable.jar", "kotlin-stdlib.jar", "kotlin-reflect.jar", "kotlinx-coroutines-core.jar", "annotations.jar")
    )
    app_jar = BUILD_DIR / "workstation.jar"
    kt_srcs = sorted(str(p) for p in (ROOT / "android-app/app/src/main/kotlin").rglob("*.kt"))
    print(f"[1/6] Compiling {len(kt_srcs)} Kotlin files with Kotlin 2.3.10 K2...", flush=True)
    subprocess.run(
        [
            "java", "-Xmx1024m", "-cp", compiler_cp,
            "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
            "-no-stdlib", "-no-reflect", "-jvm-target", "17",
            "-classpath", f"{android_jar}:{TC_KOTLIN / 'kotlin-stdlib.jar'}",
            "-d", str(app_jar),
            *kt_srcs,
        ],
        check=True,
    )

    print("[2/6] Running Google D8 on Kotlin + stdlib...", flush=True)
    subprocess.run(
        [
            "java", "-Xmx1024m", "-cp", str(r8_jar),
            "com.android.tools.r8.D8",
            "--release", "--min-api", "28",
            "--lib", str(android_jar),
            "--output", str(dex_dir),
            str(app_jar),
            str(TC_KOTLIN / "kotlin-stdlib.jar"),
        ],
        check=True,
    )

    print("[3/6] Compiling binary AndroidManifest.xml, resources.arsc, icon & assets...", flush=True)
    assets_dir = ROOT / "android-app/app/src/main/assets"
    apk_entries: list[tuple[str, bytes, bool]] = [
        ("resources.arsc", build_resources_arsc("Antigravity Workstation", "res/mipmap-xxxhdpi/ic_launcher.png", "com.antigravity.workstation"), True),
        ("res/mipmap-xxxhdpi/ic_launcher.png", generate_icon_png(192), True),
        ("AndroidManifest.xml", build_manifest_axml(), False),
        ("assets/terminal.html", (assets_dir / "terminal.html").read_bytes(), False),
        ("assets/xterm.js", (assets_dir / "xterm.js").read_bytes(), False),
        ("assets/xterm.css", (assets_dir / "xterm.css").read_bytes(), False),
    ]
    for df in sorted(dex_dir.glob("classes*.dex")):
        apk_entries.append((df.name, df.read_bytes(), False))

    unsigned_apk = BUILD_DIR / "Antigravity-Workstation-unsigned.apk"
    print("[4/6] Packing aligned unsigned APK...", flush=True)
    write_aligned_apk(unsigned_apk, apk_entries)

    ks_path = ROOT / "workstation-release.keystore"
    if not ks_path.exists():
        print("[5/6] Generating persistent PKCS12 release keystore...", flush=True)
        subprocess.run(
            [
                "keytool", "-genkeypair", "-v",
                "-keystore", str(ks_path),
                "-storetype", "PKCS12",
                "-storepass", "antigravityws2026",
                "-alias", "antigravity_ws",
                "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                "-dname", "CN=Antigravity Workstation, OU=Mobile Systems, O=Antigravity, L=Local, ST=Android, C=US",
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    subprocess.run(["javac", "-cp", str(apksig_jar), "-d", str(signer_dir), str(WORKSPACE / "tools/ApkSignAndVerify.java")], check=True)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    TOP_DIST.mkdir(parents=True, exist_ok=True)
    signed_apk = DIST_DIR / "Antigravity-Workstation-v1.0.0.apk"
    print("[6/6] Signing with Google apksig (v2 + v3) & verifying...", flush=True)
    res = subprocess.run(
        ["java", "-cp", f"{signer_dir}:{apksig_jar}", "ApkSignAndVerify", str(unsigned_apk), str(signed_apk), str(ks_path), "antigravityws2026", "antigravity_ws"],
        check=True, capture_output=True, text=True,
    )
    print("     ", res.stdout.strip(), flush=True)
    shutil.copy2(signed_apk, TOP_DIST / signed_apk.name)
    v11_apk = DIST_DIR / "Antigravity-Workstation-v1.2.0.apk"
    shutil.copy2(signed_apk, v11_apk)
    dl = Path("/sdcard/Download")
    if dl.is_dir():
        shutil.copy2(signed_apk, dl / signed_apk.name)
        shutil.copy2(signed_apk, dl / v11_apk.name)
    print(f"SUCCESS: {signed_apk} ({signed_apk.stat().st_size / 1024:.1f} KB)", flush=True)
    return signed_apk


if __name__ == "__main__":
    build_apk()
