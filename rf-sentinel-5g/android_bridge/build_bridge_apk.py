"""Build, Package, ZipAlign, v1/v2/v3 Sign & Verify RF Sentinel Bridge APK on Android ARM64."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent


def _find_toolchain() -> Path:
    candidates = [
        ROOT / ".android_toolchain",
        PROJECT_ROOT / ".android_toolchain",
        PROJECT_ROOT.parent / ".android_toolchain",
        Path("/data/user/0/com.vscodroid/files/projects/.android_toolchain"),
    ]
    for c in candidates:
        if (c / "android-35.jar").exists():
            return c
    raise FileNotFoundError("Could not locate .android_toolchain with android-35.jar")


APK_SIGN_VERIFY_JAVA = r"""import com.android.apksig.ApkSigner;
import com.android.apksig.ApkVerifier;
import java.io.File;
import java.io.FileInputStream;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.cert.Certificate;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

public class ApkSignAndVerify {
    public static void main(String[] args) throws Exception {
        File inApk = new File(args[0]);
        File outApk = new File(args[1]);
        File ksFile = new File(args[2]);
        char[] pass = args[3].toCharArray();
        String alias = args[4];

        KeyStore ks = KeyStore.getInstance("PKCS12");
        try (FileInputStream fis = new FileInputStream(ksFile)) {
            ks.load(fis, pass);
        }
        PrivateKey key = (PrivateKey) ks.getKey(alias, pass);
        Certificate[] chain = ks.getCertificateChain(alias);
        List<X509Certificate> certs = new ArrayList<>();
        for (Certificate c : chain) certs.add((X509Certificate) c);

        ApkSigner.SignerConfig sc = new ApkSigner.SignerConfig.Builder(alias, key, certs).build();
        ApkSigner signer = new ApkSigner.Builder(Collections.singletonList(sc))
                .setInputApk(inApk)
                .setOutputApk(outApk)
                .setMinSdkVersion(26)
                .setV1SigningEnabled(true)
                .setV2SigningEnabled(true)
                .setV3SigningEnabled(true)
                .build();
        signer.sign();

        ApkVerifier verifier = new ApkVerifier.Builder(outApk).setMinCheckedPlatformVersion(26).build();
        ApkVerifier.Result res = verifier.verify();
        System.out.println("VERIFIED=" + res.isVerified()
                + " V1=" + res.isVerifiedUsingV1Scheme()
                + " V2=" + res.isVerifiedUsingV2Scheme()
                + " V3=" + res.isVerifiedUsingV3Scheme()
                + " ERRORS=" + res.getErrors().size()
                + " WARNINGS=" + res.getWarnings().size());
        if (!res.isVerified() || !res.getErrors().isEmpty()) {
            for (ApkVerifier.IssueWithParams err : res.getErrors()) {
                System.err.println("VERIFY ERROR: " + err);
            }
            System.exit(2);
        }
    }
}
"""


def _png_chunk(ctype: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def generate_rf_icon_png(size: int = 192) -> bytes:
    """Render a crisp OLED-dark 5G RF Sentinel radar wave launcher icon."""
    rows = bytearray()
    cx = cy = (size - 1) / 2.0
    r_corner = size * 0.22
    inner_half = size / 2.0 - size * 0.05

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

            r, g, b, a = 10, 16, 28, 255
            if sd_box > -size * 0.025:
                r, g, b = 30, 58, 95

            dist = math.hypot(dx, dy)
            # Concentric RF wave arcs in upper sector
            ang = math.degrees(math.atan2(-dy, dx))
            if 30.0 <= ang <= 150.0:
                for ring_r in (size * 0.19, size * 0.29, size * 0.39):
                    if abs(dist - ring_r) <= size * 0.022:
                        r, g, b = 56, 189, 248  # Sky cyan RF wave

            # Tower mast triangle below center
            if dy >= -size * 0.02 and dy <= size * 0.30:
                half_w = (dy + size * 0.03) * 0.32
                if abs(dx) <= half_w and (abs(abs(dx) - half_w) <= size * 0.024 or abs(dy - size * 0.18) <= size * 0.015):
                    r, g, b = 52, 211, 153  # Emerald 5G mast

            # Transmitter beacon dot
            if math.hypot(dx, dy + size * 0.04) <= size * 0.055:
                r, g, b = 52, 211, 153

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

    header_size = 28
    strings_start = header_size + 4 * n
    chunk_size = strings_start + len(blob)
    hdr = struct.pack("<HHIIIIII", 0x0001, 28, chunk_size, n, 0, 0, strings_start, 0)
    off_bytes = b"".join(struct.pack("<I", o) for o in offsets)
    return hdr + off_bytes + bytes(blob)


def build_resources_arsc(app_name: str, icon_path: str, package_name: str) -> bytes:
    global_pool = build_string_pool_utf16([app_name, icon_path])
    type_pool = build_string_pool_utf16(["string", "mipmap"])
    key_pool = build_string_pool_utf16(["app_name", "ic_launcher"])

    def make_single_type(type_id: int, key_idx: int, global_str_idx: int) -> bytes:
        type_spec = struct.pack("<HHIBBHII", 0x0202, 16, 20, type_id, 0, 0, 1, 0)
        config = struct.pack("<I", 64) + b"\x00" * 60
        entries_start = 84 + 4
        entry_data = struct.pack("<HHIHBBI", 8, 0, key_idx, 8, 0, 0x03, global_str_idx)
        type_chunk_size = entries_start + len(entry_data)
        type_hdr = struct.pack("<HHIBBHII", 0x0201, 84, type_chunk_size, type_id, 0, 0, 1, entries_start) + config
        return type_spec + type_hdr + struct.pack("<I", 0) + entry_data

    t_string = make_single_type(1, 0, 0)
    t_mipmap = make_single_type(2, 1, 1)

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
    pkg_chunk = pkg_hdr + pkg_body
    total_size = 12 + len(global_pool) + len(pkg_chunk)
    return struct.pack("<HHII", 0x0002, 12, total_size, 1) + global_pool + pkg_chunk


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


def build_binary_manifest() -> bytes:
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

        def sort_key(a: tuple[str | None, str, str | None, int, int]) -> tuple[int, int]:
            if a[0] == ANDROID_NS and a[1] in ATTR_IDS:
                return (0, ATTR_IDS[a[1]])
            return (1, sidx(a[1]))

        sorted_attrs = sorted(attrs, key=sort_key)
        attr_blob = bytearray()
        for ns, aname, raw_s, vtype, vdata in sorted_attrs:
            raw_idx = sidx(raw_s) if raw_s is not None else 0xFFFFFFFF
            if vtype == 0x03:
                vdata = raw_idx
            attr_blob += struct.pack("<IIIHBBI", sidx(ns), sidx(aname), raw_idx, 8, 0, vtype, vdata & 0xFFFFFFFF)
        chunk_size = 36 + len(attr_blob)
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

    start_elem(
        "manifest",
        [
            (None, "package", "com.rfsentinel.bridge", T_STR, 0),
            (ANDROID_NS, "versionCode", None, T_INT, 1),
            (ANDROID_NS, "versionName", "1.0.0", T_STR, 0),
        ],
    )
    start_elem(
        "uses-sdk",
        [
            (ANDROID_NS, "minSdkVersion", None, T_INT, 26),
            (ANDROID_NS, "targetSdkVersion", None, T_INT, 35),
        ],
    )
    end_elem("uses-sdk")

    perms = (
        "android.permission.INTERNET",
        "android.permission.ACCESS_NETWORK_STATE",
        "android.permission.ACCESS_FINE_LOCATION",
        "android.permission.ACCESS_COARSE_LOCATION",
        "android.permission.READ_PHONE_STATE",
        "android.permission.FOREGROUND_SERVICE",
        "android.permission.FOREGROUND_SERVICE_LOCATION",
        "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
        "android.permission.POST_NOTIFICATIONS",
        "android.permission.WAKE_LOCK",
    )
    for perm in perms:
        start_elem("uses-permission", [(ANDROID_NS, "name", perm, T_STR, 0)])
        end_elem("uses-permission")

    start_elem(
        "application",
        [
            (ANDROID_NS, "label", None, T_REF, 0x7F010000),
            (ANDROID_NS, "icon", None, T_REF, 0x7F020000),
            (ANDROID_NS, "theme", None, T_REF, 0x0103022E),
            (ANDROID_NS, "allowBackup", None, T_BOOL, 0),
            (ANDROID_NS, "usesCleartextTraffic", None, T_BOOL, 0),
        ],
    )
    start_elem(
        "activity",
        [
            (ANDROID_NS, "name", "com.rfsentinel.bridge.MainActivity", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0xFFFFFFFF),
            (ANDROID_NS, "launchMode", None, T_INT, 1),
            (ANDROID_NS, "configChanges", None, T_HEX, 0x04A0),
            (ANDROID_NS, "windowSoftInputMode", None, T_HEX, 0x10),
        ],
    )
    start_elem("intent-filter", [])
    start_elem("action", [(ANDROID_NS, "name", "android.intent.action.MAIN", T_STR, 0)])
    end_elem("action")
    start_elem("category", [(ANDROID_NS, "name", "android.intent.category.LAUNCHER", T_STR, 0)])
    end_elem("category")
    end_elem("intent-filter")
    end_elem("activity")

    # ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION (8) | DATA_SYNC (1) = 9
    start_elem(
        "service",
        [
            (ANDROID_NS, "name", "com.rfsentinel.bridge.TelemetryService", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0),
            (ANDROID_NS, "foregroundServiceType", None, T_HEX, 0x09),
        ],
    )
    end_elem("service")

    end_elem("application")
    end_elem("manifest")

    line_no += 1
    xml_chunks.extend(struct.pack("<HHIIIII", 0x0101, 16, 24, line_no, 0xFFFFFFFF, ns_prefix, ns_uri))

    str_pool = build_string_pool_utf16(pool_list)
    res_map = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(res_map_ids)) + b"".join(struct.pack("<I", r) for r in res_map_ids)
    total = 8 + len(str_pool) + len(res_map) + len(xml_chunks)
    return struct.pack("<HHI", 0x0003, 8, total) + str_pool + res_map + bytes(xml_chunks)


def write_aligned_apk(out_path: Path, entries: list[tuple[str, bytes, bool]]) -> dict[str, int]:
    buf = bytearray()
    central = bytearray()
    offsets: dict[str, int] = {}

    for name, data, store in entries:
        name_b = name.encode("utf-8")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        if store:
            method = 0
            comp = data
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
    toolchain = _find_toolchain()
    android_jar = toolchain / "android-35.jar"
    r8_jar = toolchain / "r8.jar"
    apksig_jar = toolchain / "apksig.jar"
    for req in (android_jar, r8_jar, apksig_jar):
        if not req.exists():
            raise FileNotFoundError(f"Missing build jar: {req}")

    src_dir = ROOT / "app" / "src" / "main" / "java"
    build_dir = ROOT / ".apk_build"
    dist_dir = ROOT / "dist"
    if build_dir.exists():
        shutil.rmtree(build_dir)
    classes_dir = build_dir / "classes"
    dex_dir = build_dir / "dex"
    signer_dir = build_dir / "signer"
    classes_dir.mkdir(parents=True)
    dex_dir.mkdir(parents=True)
    signer_dir.mkdir(parents=True)

    java_files = sorted(str(p) for p in src_dir.rglob("*.java"))
    print(f"[1/6] Compiling {len(java_files)} Java sources against Android API 35...")
    subprocess.run(
        ["javac", "-source", "11", "-target", "11", "-Xlint:-options", "-cp", str(android_jar), "-d", str(classes_dir), *java_files],
        check=True,
    )

    class_files = sorted(str(p) for p in classes_dir.rglob("*.class"))
    print(f"[2/6] Running Google D8 on {len(class_files)} .class files...")
    subprocess.run(
        ["java", "-cp", str(r8_jar), "com.android.tools.r8.D8", "--release", "--min-api", "26", "--lib", str(android_jar), "--output", str(dex_dir), *class_files],
        check=True,
    )
    dex_bytes = (dex_dir / "classes.dex").read_bytes()

    print("[3/6] Compiling binary AndroidManifest.xml, resources.arsc & launcher icon...")
    icon_png = generate_rf_icon_png(192)
    res_arsc = build_resources_arsc("RF Sentinel Bridge", "res/mipmap-xxxhdpi/ic_launcher.png", "com.rfsentinel.bridge")
    manifest_axml = build_binary_manifest()

    unsigned_apk = build_dir / "RF-Sentinel-Bridge-unsigned.apk"
    print("[4/6] Packing 4-byte aligned unsigned APK...")
    offsets = write_aligned_apk(
        unsigned_apk,
        [
            ("resources.arsc", res_arsc, True),
            ("res/mipmap-xxxhdpi/ic_launcher.png", icon_png, True),
            ("AndroidManifest.xml", manifest_axml, False),
            ("classes.dex", dex_bytes, False),
        ],
    )
    print(f"      resources.arsc offset={offsets['resources.arsc']} (mod4={offsets['resources.arsc'] % 4})")

    ks_path = ROOT / "rf-sentinel-release.keystore"
    if not ks_path.exists():
        print("[5/6] Generating PKCS12 release keystore...")
        subprocess.run(
            [
                "keytool", "-genkeypair", "-v",
                "-keystore", str(ks_path),
                "-storetype", "PKCS12",
                "-storepass", "rfsentinel2026",
                "-alias", "rfsentinel",
                "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                "-dname", "CN=RF Sentinel 5G, OU=Radio Engineering, O=RF Sentinel, L=Local, ST=Android, C=US",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    signer_src = signer_dir / "ApkSignAndVerify.java"
    signer_src.write_text(APK_SIGN_VERIFY_JAVA, encoding="utf-8")
    subprocess.run(["javac", "-cp", str(apksig_jar), "-d", str(signer_dir), str(signer_src)], check=True)

    dist_dir.mkdir(parents=True, exist_ok=True)
    signed_apk = dist_dir / "RF-Sentinel-Bridge-v1.0.0.apk"
    print("[6/6] Signing with Google apksig (Scheme v1 + v2 + v3) & verifying...")
    res = subprocess.run(
        [
            "java", "-cp", f"{signer_dir}:{apksig_jar}",
            "ApkSignAndVerify",
            str(unsigned_apk), str(signed_apk), str(ks_path), "rfsentinel2026", "rfsentinel",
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
