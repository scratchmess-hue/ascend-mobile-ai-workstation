"""Build, DEX (Google D8 9.6.1), Package (AOSP AXML + ARSC), ZipAlign, v1/v2/v3 Sign & Verify
Android Antigravity Omni APK directly on Android ARM64!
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
TC_DEPS = TOOLCHAIN / "omni_deps"
BUILD_DIR = ROOT / ".apk_build"
DIST_DIR = ROOT / "dist"
TOP_DIST = WORKSPACE / "dist"


def _png_chunk(ctype: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def generate_omni_icon_png(size: int = 192) -> bytes:
    """Render OLED Obsidian (#0B0D12) Weightless Tactile Antigravity Omni icon with Cyan/Violet glow."""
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

            r, g, b, a = 11, 13, 18, 255  # OLED Obsidian #0B0D12
            if sd_box > -size * 0.025:
                r, g, b = 0, 229, 255     # Ambient Cyan rim

            # Orbital ring (Violet glow)
            dist = math.hypot(dx, dy)
            if abs(dist - size * 0.34) < size * 0.024:
                r, g, b = 168, 85, 247

            # Central Gemini/Omni 4-point star (Cyan)
            star_r = size * 0.28
            if ((abs(dx) / star_r) ** 0.62 + (abs(dy) / star_r) ** 0.62) <= 1.0:
                r, g, b = 0, 229, 255

            # Center obsidian core
            if dist <= size * 0.06:
                r, g, b = 11, 13, 18

            # Emerald verified satellite node
            if math.hypot(dx - size * 0.24, dy + size * 0.24) <= size * 0.055:
                r, g, b = 0, 230, 118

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


def build_resources_arsc(package_name: str) -> bytes:
    strings_list = [
        "Antigravity Omni",
        "Antigravity Omni Control Engine",
        "Enables Antigravity Omni to inspect UI structure, execute authorized taps/gestures, and provide the hardware Volume-Down emergency kill-switch.",
        "Antigravity Omni Notification Bridge",
        "res/mipmap-xxxhdpi/ic_launcher.png",
        "res/xml/accessibility_service_config.xml",
        "res/xml/network_security_config.xml",
    ]
    global_pool = build_string_pool_utf16(strings_list)
    type_pool = build_string_pool_utf16(["string", "mipmap", "xml"])
    key_names = [
        "app_name",
        "accessibility_service_label",
        "accessibility_service_description",
        "notification_listener_label",
        "ic_launcher",
        "accessibility_service_config",
        "network_security_config",
    ]
    key_pool = build_string_pool_utf16(key_names)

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
        type_hdr = (
            struct.pack("<HHIBBHII", 0x0201, 84, entries_start + len(data_blob), type_id, 0, 0, n, entries_start)
            + config
        )
        return type_spec + type_hdr + bytes(offsets_blob) + bytes(data_blob)

    t_string = make_type(1, [(0, 0), (1, 1), (2, 2), (3, 3)])
    t_mipmap = make_type(2, [(4, 4)])
    t_xml = make_type(3, [(5, 5), (6, 6)])

    pkg_name_u16 = package_name.encode("utf-16le")
    pkg_name_padded = pkg_name_u16 + b"\x00" * (256 - len(pkg_name_u16))
    pkg_body = type_pool + key_pool + t_string + t_mipmap + t_xml
    pkg_hdr = (
        struct.pack("<HHII", 0x0200, 288, 288 + len(pkg_body), 0x7F)
        + pkg_name_padded
        + struct.pack("<IIIII", 288, 3, 288 + len(type_pool), len(key_names), 0)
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
    "permission": 0x01010006,
    "exported": 0x01010010,
    "launchMode": 0x0101001D,
    "configChanges": 0x0101001F,
    "description": 0x01010020,
    "resource": 0x01010025,
    "mimeType": 0x01010026,
    "scheme": 0x01010027,
    "host": 0x01010028,
    "minSdkVersion": 0x0101020C,
    "versionCode": 0x0101021B,
    "versionName": 0x0101021C,
    "windowSoftInputMode": 0x0101022B,
    "targetSdkVersion": 0x01010270,
    "allowBackup": 0x01010280,
    "accessibilityEventTypes": 0x01010380,
    "accessibilityFeedbackType": 0x01010382,
    "notificationTimeout": 0x01010383,
    "accessibilityFlags": 0x01010384,
    "canRetrieveWindowContent": 0x01010385,
    "canRequestFilterKeyEvents": 0x010103D9,
    "usesCleartextTraffic": 0x010104EC,
    "canPerformGestures": 0x0101050D,
    "networkSecurityConfig": 0x01010527,
    "foregroundServiceType": 0x01010599,
    "canTakeScreenshot": 0x0101060F,
}


def build_binary_xml(root_build_fn) -> bytes:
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
            return (0, ATTR_IDS[a[1]]) if (a[0] == ANDROID_NS and a[1] in ATTR_IDS) else (1, sidx(a[1]))

        sorted_attrs = sorted(attrs, key=sort_key)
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

    def text_elem(text: str) -> None:
        nonlocal line_no
        line_no += 1
        t_idx = sidx(text)
        xml_chunks.extend(struct.pack("<HHIIIIHBBI", 0x0104, 16, 28, line_no, 0xFFFFFFFF, t_idx, 8, 0, 0x03, t_idx))

    root_build_fn(start_elem, end_elem, text_elem)

    line_no += 1
    xml_chunks.extend(struct.pack("<HHIIIII", 0x0101, 16, 24, line_no, 0xFFFFFFFF, ns_prefix, ns_uri))

    str_pool = build_string_pool_utf16(pool_list)
    res_map = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(res_map_ids)) + b"".join(struct.pack("<I", r) for r in res_map_ids)
    total = 8 + len(str_pool) + len(res_map) + len(xml_chunks)
    return struct.pack("<HHI", 0x0003, 8, total) + str_pool + res_map + bytes(xml_chunks)


def build_accessibility_config_axml() -> bytes:
    T_REF, T_INT, T_HEX, T_BOOL = 0x01, 0x10, 0x11, 0x12

    def build(start_elem, end_elem, _text_elem):
        start_elem("accessibility-service", [
            (ANDROID_NS, "description", None, T_REF, 0x7F010002),
            (ANDROID_NS, "accessibilityEventTypes", None, T_HEX, 0x00000879),
            (ANDROID_NS, "accessibilityFeedbackType", None, T_HEX, 0x00000010),
            (ANDROID_NS, "notificationTimeout", None, T_INT, 50),
            (ANDROID_NS, "accessibilityFlags", None, T_HEX, 0x00000073),
            (ANDROID_NS, "canRetrieveWindowContent", None, T_BOOL, 0xFFFFFFFF),
            (ANDROID_NS, "canRequestFilterKeyEvents", None, T_BOOL, 0xFFFFFFFF),
            (ANDROID_NS, "canPerformGestures", None, T_BOOL, 0xFFFFFFFF),
            (ANDROID_NS, "canTakeScreenshot", None, T_BOOL, 0xFFFFFFFF),
        ])
        end_elem("accessibility-service")

    return build_binary_xml(build)


def build_network_security_config_axml() -> bytes:
    T_BOOL = 0x12

    def build(start_elem, end_elem, text_elem):
        start_elem("network-security-config", [])
        start_elem("base-config", [(None, "cleartextTrafficPermitted", None, T_BOOL, 0)])
        end_elem("base-config")
        start_elem("domain-config", [(None, "cleartextTrafficPermitted", None, T_BOOL, 0xFFFFFFFF)])
        start_elem("domain", [(None, "includeSubdomains", None, T_BOOL, 0)])
        text_elem("127.0.0.1")
        end_elem("domain")
        start_elem("domain", [(None, "includeSubdomains", None, T_BOOL, 0)])
        text_elem("localhost")
        end_elem("domain")
        end_elem("domain-config")
        end_elem("network-security-config")

    return build_binary_xml(build)


def build_omni_binary_manifest() -> bytes:
    T_REF, T_STR, T_INT, T_HEX, T_BOOL = 0x01, 0x03, 0x10, 0x11, 0x12

    def build(start_elem, end_elem, _text_elem):
        start_elem("manifest", [
            (None, "package", "com.antigravity.omni", T_STR, 0),
            (ANDROID_NS, "versionCode", None, T_INT, 8),
            (ANDROID_NS, "versionName", "1.6.0", T_STR, 0),
        ])
        start_elem("uses-sdk", [
            (ANDROID_NS, "minSdkVersion", None, T_INT, 28),
            (ANDROID_NS, "targetSdkVersion", None, T_INT, 35),
        ])
        end_elem("uses-sdk")

        for perm in (
            "android.permission.INTERNET",
            "android.permission.ACCESS_NETWORK_STATE",
            "android.permission.ACCESS_WIFI_STATE",
            "android.permission.CHANGE_WIFI_STATE",
            "android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION",
            "android.permission.READ_PHONE_STATE",
            "android.permission.NEARBY_WIFI_DEVICES",
            "android.permission.FOREGROUND_SERVICE",
            "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
            "android.permission.POST_NOTIFICATIONS",
            "android.permission.WAKE_LOCK",
            "android.permission.RECEIVE_BOOT_COMPLETED",
            "android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS",
            "android.permission.SYSTEM_ALERT_WINDOW",
            "android.permission.USE_BIOMETRIC",
            "android.permission.VIBRATE",
            "android.permission.QUERY_ALL_PACKAGES",
            "android.permission.REQUEST_INSTALL_PACKAGES",
            "moe.shizuku.manager.permission.API_V23",
        ):
            start_elem("uses-permission", [(ANDROID_NS, "name", perm, T_STR, 0)])
            end_elem("uses-permission")

        start_elem("queries", [])
        start_elem("package", [(ANDROID_NS, "name", "moe.shizuku.privileged.api", T_STR, 0)])
        end_elem("package")
        start_elem("intent", [])
        start_elem("action", [(ANDROID_NS, "name", "android.intent.action.MAIN", T_STR, 0)])
        end_elem("action")
        start_elem("category", [(ANDROID_NS, "name", "android.intent.category.LAUNCHER", T_STR, 0)])
        end_elem("category")
        end_elem("intent")
        end_elem("queries")

        start_elem("application", [
            (ANDROID_NS, "label", None, T_REF, 0x7F010000),
            (ANDROID_NS, "icon", None, T_REF, 0x7F020000),
            (ANDROID_NS, "theme", None, T_REF, 0x0103022E),
            (ANDROID_NS, "allowBackup", None, T_BOOL, 0),
            (ANDROID_NS, "usesCleartextTraffic", None, T_BOOL, 0),
            (ANDROID_NS, "networkSecurityConfig", None, T_REF, 0x7F030001),
        ])

        start_elem("activity", [
            (ANDROID_NS, "name", "com.antigravity.omni.OmniRuntimeActivity", T_STR, 0),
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
        start_elem("intent-filter", [])
        start_elem("action", [(ANDROID_NS, "name", "android.intent.action.ASSIST", T_STR, 0)])
        end_elem("action")
        start_elem("category", [(ANDROID_NS, "name", "android.intent.category.DEFAULT", T_STR, 0)])
        end_elem("category")
        end_elem("intent-filter")
        start_elem("intent-filter", [])
        start_elem("action", [(ANDROID_NS, "name", "android.intent.action.VIEW", T_STR, 0)])
        end_elem("action")
        start_elem("category", [(ANDROID_NS, "name", "android.intent.category.DEFAULT", T_STR, 0)])
        end_elem("category")
        start_elem("category", [(ANDROID_NS, "name", "android.intent.category.BROWSABLE", T_STR, 0)])
        end_elem("category")
        start_elem("data", [
            (ANDROID_NS, "scheme", "antigravity-omni", T_STR, 0),
            (ANDROID_NS, "host", "wake", T_STR, 0),
        ])
        end_elem("data")
        end_elem("intent-filter")
        end_elem("activity")

        # Boot & Update Auto-Start Receiver
        start_elem("receiver", [
            (ANDROID_NS, "name", "com.antigravity.omni.service.OmniBootReceiver", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0xFFFFFFFF),
        ])
        start_elem("intent-filter", [])
        start_elem("action", [(ANDROID_NS, "name", "android.intent.action.BOOT_COMPLETED", T_STR, 0)])
        end_elem("action")
        start_elem("action", [(ANDROID_NS, "name", "android.intent.action.MY_PACKAGE_REPLACED", T_STR, 0)])
        end_elem("action")
        end_elem("intent-filter")
        end_elem("receiver")

        # Phone-MCP Foreground Service (:8788)
        start_elem("service", [
            (ANDROID_NS, "name", "com.antigravity.omni.service.OmniPhoneMcpService", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0),
            (ANDROID_NS, "foregroundServiceType", None, T_HEX, 0x00000001),
        ])
        end_elem("service")

        # Accessibility Service (Stock OS Takeover + Volume-Down Kill-Switch + Screenshot)
        start_elem("service", [
            (ANDROID_NS, "label", None, T_REF, 0x7F010001),
            (ANDROID_NS, "name", "com.antigravity.omni.core.devicecontrol.accessibility.AntigravityAccessibilityService", T_STR, 0),
            (ANDROID_NS, "permission", "android.permission.BIND_ACCESSIBILITY_SERVICE", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0xFFFFFFFF),
        ])
        start_elem("intent-filter", [])
        start_elem("action", [(ANDROID_NS, "name", "android.accessibilityservice.AccessibilityService", T_STR, 0)])
        end_elem("action")
        end_elem("intent-filter")
        start_elem("meta-data", [
            (ANDROID_NS, "name", "android.accessibilityservice", T_STR, 0),
            (ANDROID_NS, "resource", None, T_REF, 0x7F030000),
        ])
        end_elem("meta-data")
        end_elem("service")

        # Notification Listener Service
        start_elem("service", [
            (ANDROID_NS, "label", None, T_REF, 0x7F010003),
            (ANDROID_NS, "name", "com.antigravity.omni.core.devicecontrol.notification.AntigravityNotificationListener", T_STR, 0),
            (ANDROID_NS, "permission", "android.permission.BIND_NOTIFICATION_LISTENER_SERVICE", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0xFFFFFFFF),
        ])
        start_elem("intent-filter", [])
        start_elem("action", [(ANDROID_NS, "name", "android.service.notification.NotificationListenerService", T_STR, 0)])
        end_elem("action")
        end_elem("intent-filter")
        end_elem("service")

        # Floating HUD Overlay Service
        start_elem("service", [
            (ANDROID_NS, "name", "com.antigravity.omni.core.designsystem.hud.FloatingHudOverlayService", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0),
        ])
        end_elem("service")

        # Separate Rootless RawCap VpnService Packet Capture Tunnel
        start_elem("service", [
            (ANDROID_NS, "name", "com.antigravity.omni.service.OmniRawCapVpnService", T_STR, 0),
            (ANDROID_NS, "permission", "android.permission.BIND_VPN_SERVICE", T_STR, 0),
            (ANDROID_NS, "exported", None, T_BOOL, 0),
            (ANDROID_NS, "foregroundServiceType", None, T_HEX, 0x00000001),
        ])
        start_elem("intent-filter", [])
        start_elem("action", [(ANDROID_NS, "name", "android.net.VpnService", T_STR, 0)])
        end_elem("action")
        end_elem("intent-filter")
        end_elem("service")

        end_elem("application")
        end_elem("manifest")

    return build_binary_xml(build)


def write_aligned_apk(out_path: Path, entries: list[tuple[str, bytes, bool]]) -> dict[str, int]:
    buf = bytearray()
    central = bytearray()
    offsets: dict[str, int] = {}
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
        data_start = local_off + 30 + len(name_b) + len(extra)
        if store:
            assert data_start % 4 == 0
        offsets[name] = data_start
        buf += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, method, 0, 0, crc, len(comp), len(data), len(name_b), len(extra))
        buf += name_b + extra + comp
        central += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, method, 0, 0, crc, len(comp), len(data), len(name_b), 0, 0, 0, 0, 0, local_off)
        central += name_b
    cd_off = len(buf)
    buf += central
    buf += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(central), cd_off, 0)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(buf))
    return offsets


def build_omni_apk() -> Path:
    android_jar = TOOLCHAIN / "android-35.jar"
    r8_jar = TOOLCHAIN / "r8.jar"
    apksig_jar = TOOLCHAIN / "apksig.jar"

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    dex_dir = BUILD_DIR / "dex"
    signer_dir = BUILD_DIR / "signer"
    dex_dir.mkdir(parents=True)
    signer_dir.mkdir(parents=True)

    # 1. Compile OmniRuntimeActivity.kt against our real compiled Kotlin core jars (JVM 11 bytecode for Android D8)
    verify_jars = ROOT / ".verify_build"
    compiler_cp = ":".join(
        str(TC_KOTLIN / j)
        for j in ("kotlin-compiler-embeddable.jar", "kotlin-stdlib.jar", "kotlin-reflect.jar", "kotlinx-coroutines-core.jar", "annotations.jar")
    )
    runtime_cp = [
        str(android_jar),
        str(TC_KOTLIN / "kotlin-stdlib.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-core.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-json.jar"),
        str(TC_KOTLIN / "kotlinx-coroutines-core.jar"),
        str(verify_jars / "core-model.jar"),
        str(verify_jars / "core-security.jar"),
        str(verify_jars / "core-devicecontrol.jar"),
    ]
    launcher_jar = BUILD_DIR / "omni-launcher.jar"
    print("[1/6] Compiling OmniRuntimeActivity + OmniPhoneMcpService + OmniBootReceiver with Kotlin 2.3.10 K2...", flush=True)
    subprocess.run(
        [
            "java", "-Xmx1024m", "-cp", compiler_cp,
            "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
            "-no-stdlib", "-no-reflect", "-jvm-target", "17",
            "-classpath", ":".join(runtime_cp),
            "-d", str(launcher_jar),
            str(ROOT / "android-app/app/src/main/kotlin/com/antigravity/omni/OmniRuntimeActivity.kt"),
            str(ROOT / "android-app/app/src/main/kotlin/com/antigravity/omni/service/OmniPhoneMcpService.kt"),
            str(ROOT / "android-app/app/src/main/kotlin/com/antigravity/omni/service/OmniRawCapVpnService.kt"),
            str(ROOT / "android-app/app/src/main/kotlin/com/antigravity/omni/service/OmniBootReceiver.kt"),
        ],
        check=True,
    )

    # 2. DEX real compiled Kotlin core engines + OmniRuntimeActivity + OmniPhoneMcpService + Shizuku + stdlib/serialization/coroutines with Google D8 9.6.1
    dex_inputs = [
        str(launcher_jar),
        str(verify_jars / "core-model.jar"),
        str(verify_jars / "core-security.jar"),
        str(verify_jars / "core-devicecontrol.jar"),
        str(TC_KOTLIN / "kotlin-stdlib.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-core.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-json.jar"),
        str(TC_KOTLIN / "kotlinx-coroutines-core.jar"),
        str(TC_DEPS / "shizuku-api.jar"),
        str(TC_DEPS / "shizuku-aidl.jar"),
        str(TC_DEPS / "shizuku-shared.jar"),
    ]
    print(f"[2/6] Running Google D8 9.6.1 on {len(dex_inputs)} Kotlin/Core JARs (min-api 28)...", flush=True)
    d8_cmd = [
        "java", "-Xmx1024m", "-cp", str(r8_jar),
        "com.android.tools.r8.D8",
        "--release", "--min-api", "28",
        "--lib", str(android_jar),
    ]
    for dep_jar in sorted(TC_DEPS.glob("*.jar")):
        d8_cmd.extend(["--classpath", str(dep_jar)])
    d8_cmd.extend(["--output", str(dex_dir), *dex_inputs])
    subprocess.run(d8_cmd, check=True)
    dex_files = sorted(dex_dir.glob("classes*.dex"))
    assert dex_files, "D8 produced no classes.dex!"
    print(f"      Generated {len(dex_files)} DEX file(s): {[f.name for f in dex_files]}", flush=True)

    # 3. Compile binary AndroidManifest.xml, accessibility XML, resources.arsc & Weightless Tactile launcher icon
    print("[3/6] Compiling AOSP binary AndroidManifest.xml, accessibility XML, resources.arsc & OLED icon...", flush=True)
    icon_png = generate_omni_icon_png(192)
    res_arsc = build_resources_arsc("com.antigravity.omni")
    manifest_axml = build_omni_binary_manifest()
    a11y_axml = build_accessibility_config_axml()
    netsec_axml = build_network_security_config_axml()
    ui_html = (ROOT / "android-app/app/src/main/assets/omni_ui.html").read_bytes()

    # 4. Pack 4-byte zip-aligned unsigned APK
    unsigned_apk = BUILD_DIR / "Android-Antigravity-Omni-unsigned.apk"
    print("[4/6] Packing 4-byte aligned unsigned APK...", flush=True)
    apk_entries: list[tuple[str, bytes, bool]] = [
        ("resources.arsc", res_arsc, True),
        ("res/mipmap-xxxhdpi/ic_launcher.png", icon_png, True),
        ("res/xml/accessibility_service_config.xml", a11y_axml, False),
        ("res/xml/network_security_config.xml", netsec_axml, False),
        ("AndroidManifest.xml", manifest_axml, False),
        ("assets/omni_ui.html", ui_html, False),
    ]
    for df in dex_files:
        apk_entries.append((df.name, df.read_bytes(), False))
    offsets = write_aligned_apk(unsigned_apk, apk_entries)
    print(f"      resources.arsc offset={offsets['resources.arsc']} (mod4={offsets['resources.arsc'] % 4})", flush=True)

    # 5. Reuse persistent PKCS12 signing keystore (so updates install in-place cleanly) & compile ApkSignAndVerify
    ks_path = ROOT / "omni-release.keystore"
    if not ks_path.exists():
        print("[5/6] Generating persistent 2048-bit RSA PKCS12 release keystore...", flush=True)
        subprocess.run(
            [
                "keytool", "-genkeypair", "-v",
                "-keystore", str(ks_path),
                "-storetype", "PKCS12",
                "-storepass", "antigravityomni2026",
                "-alias", "antigravity_omni",
                "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                "-dname", "CN=Android Antigravity Omni, OU=Autonomous Systems, O=Antigravity, L=Local, ST=Android, C=US",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        print(f"[5/6] Reusing persistent release keystore ({ks_path.name}) & compiling apksig verifier...", flush=True)
    subprocess.run(
        ["javac", "-cp", str(apksig_jar), "-d", str(signer_dir), str(WORKSPACE / "tools/ApkSignAndVerify.java")],
        check=True,
    )

    # 6. Sign with Google official apksig (Scheme v1 + v2 + v3) & verify!
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    TOP_DIST.mkdir(parents=True, exist_ok=True)
    signed_apk = DIST_DIR / "Android-Antigravity-Omni-v1.0.0.apk"
    print("[6/6] Signing with Google apksig (Scheme v1 + v2 + v3) & verifying...", flush=True)
    res = subprocess.run(
        [
            "java", "-cp", f"{signer_dir}:{apksig_jar}",
            "ApkSignAndVerify",
            str(unsigned_apk), str(signed_apk), str(ks_path), "antigravityomni2026", "antigravity_omni",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    print("     ", res.stdout.strip(), flush=True)
    shutil.copy2(signed_apk, TOP_DIST / signed_apk.name)
    v16_apk = DIST_DIR / "Android-Antigravity-Omni-v1.6.0.apk"
    shutil.copy2(signed_apk, v16_apk)
    dl = Path("/sdcard/Download")
    if dl.is_dir():
        shutil.copy2(signed_apk, dl / signed_apk.name)
        shutil.copy2(signed_apk, dl / v16_apk.name)
    print(f"SUCCESS: Built & verified {signed_apk} ({signed_apk.stat().st_size / 1024:.1f} KB)", flush=True)
    return signed_apk


if __name__ == "__main__":
    build_omni_apk()
