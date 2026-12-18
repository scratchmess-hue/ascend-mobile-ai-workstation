#!/usr/bin/env python3
"""Rootless Android RF & 802.11 IE PCAP Dissector -> Kali tshark Analyzer.

Bridges built-in Wi-Fi (ScanResult + raw 802.11 Information Elements) and Cellular
(5G NR / 4G LTE / 3G WCDMA / 2G GSM) telemetry from Android Antigravity Omni (:8788/mcp)
into genuine DLT_IEEE802_11_RADIO (.pcap) captures dissected by Kali Linux tshark.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sqlite3
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECTS_DIR = Path(__file__).resolve().parent.parent
HOME_DIR = Path.home()
VSCODROID_DIR = HOME_DIR / ".vscodroid"
RF_CAPTURES_DIR = VSCODROID_DIR / "rf_captures"
RF_HISTORY_FILE = RF_CAPTURES_DIR / "history.jsonl"
IDA_WORKBENCH_DIR = PROJECTS_DIR / "tools" / "ida-workbench"

if str(IDA_WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(IDA_WORKBENCH_DIR))

DEFAULT_PHONE_MCP_URL = "http://127.0.0.1:8788/mcp"
MOBILE_HUB_DB = Path(os.environ.get("ANTIGRAVITY_HUB_DB") or (HOME_DIR / ".gemini" / "antigravity" / "mobile_hub.db"))

# 3GPP TS 36.101 common LTE E-UTRA downlink bands: (band, f_dl_low_mhz, n_offs_dl, n_max)
_LTE_BANDS: list[tuple[int, float, int, int]] = [
    (1, 2110.0, 0, 599),
    (2, 1930.0, 600, 1199),
    (3, 1805.0, 1200, 1949),
    (4, 2110.0, 1950, 2399),
    (5, 869.0, 2400, 2649),
    (7, 2620.0, 2750, 3449),
    (8, 925.0, 3450, 3799),
    (12, 729.0, 5010, 5179),
    (13, 746.0, 5180, 5279),
    (17, 734.0, 5730, 5849),
    (20, 791.0, 6150, 6449),
    (26, 859.0, 8690, 9039),
    (28, 758.0, 9210, 9659),
    (38, 2570.0, 37750, 38249),
    (40, 2300.0, 38650, 39649),
    (41, 2496.0, 39650, 41589),
    (42, 3400.0, 41590, 43589),
    (43, 3600.0, 43590, 45589),
    (66, 2110.0, 66436, 67335),
    (71, 617.0, 68586, 68935),
]


def load_phone_mcp_token() -> str:
    env_tok = (os.environ.get("ANTIGRAVITY_PHONE_MCP_TOKEN") or os.environ.get("PHONE_MCP_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    for candidate in (
        VSCODROID_DIR / "phone_mcp_token",
        HOME_DIR / ".antigravity" / "phone_mcp_token",
    ):
        if candidate.exists():
            tok = candidate.read_text(encoding="utf-8").strip()
            if tok:
                return tok
    if MOBILE_HUB_DB.exists():
        try:
            con = sqlite3.connect(str(MOBILE_HUB_DB))
            try:
                cur = con.execute(
                    "SELECT value FROM bridge_kv WHERE key = 'phone_mcp_token' "
                    "UNION SELECT value FROM memories WHERE key = 'phone_mcp_token' LIMIT 1"
                )
                row = cur.fetchone()
                if row and row[0]:
                    raw = str(row[0]).strip()
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, str) and parsed.strip():
                            return parsed.strip()
                    except Exception:
                        pass
                    return raw
            except sqlite3.Error:
                pass
            finally:
                con.close()
        except Exception:
            pass
    return ""


def fetch_omni_rf_snapshot(
    trigger_scan: bool = False,
    max_aps: int = 100,
    timeout_sec: float = 12.0,
) -> dict[str, Any]:
    token = load_phone_mcp_token()
    if not token:
        raise RuntimeError(
            "Phone-MCP token not found. Copy the Bearer token from Android Antigravity Omni "
            "and run `phone-ctl token set <TOKEN>` first."
        )
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "rf_signal_snapshot",
            "arguments": {
                "trigger_scan": "true" if trigger_scan else "false",
                "max_aps": str(max_aps),
            },
        },
    }
    req = urllib.request.Request(
        DEFAULT_PHONE_MCP_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            rpc = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Omni Phone-MCP HTTP {exc.code}: {body}") from exc
    except Exception as exc:
        raise RuntimeError(f"Failed to reach Omni Phone-MCP ({DEFAULT_PHONE_MCP_URL}): {exc}") from exc

    if rpc.get("error"):
        raise RuntimeError(f"Omni RPC error: {rpc['error']}")
    result = rpc.get("result") or {}
    if result.get("isError"):
        raise RuntimeError(f"rf_signal_snapshot failed: {result}")
    content = result.get("content") or []
    text = content[0].get("text", "{}") if content else "{}"
    return json.loads(text)


def decode_nrarfcn(n: int | None) -> dict[str, Any] | None:
    if n is None or n < 0 or n > 3279165:
        return None
    if n <= 599999:
        freq = 0.005 * n
    elif n <= 2016666:
        freq = 3000.0 + 0.015 * (n - 600000)
    else:
        freq = 24250.08 + 0.060 * (n - 2016667)

    band_hint = ""
    if 3300 <= freq <= 3800:
        band_hint = "n78"
    elif 3800 < freq <= 4200:
        band_hint = "n77"
    elif 2496 <= freq <= 2690:
        band_hint = "n41/n7"
    elif 2110 <= freq <= 2170:
        band_hint = "n1/n66"
    elif 1805 <= freq <= 1880:
        band_hint = "n3"
    elif 925 <= freq <= 960:
        band_hint = "n8"
    elif 869 <= freq <= 894:
        band_hint = "n5"
    elif 758 <= freq <= 803:
        band_hint = "n28"
    elif 617 <= freq <= 652:
        band_hint = "n71"
    elif 4400 <= freq <= 5000:
        band_hint = "n79"
    elif freq >= 24250:
        band_hint = "mmWave"
    return {"freqMhz": round(freq, 3), "bandHint": band_hint}


def decode_earfcn(n: int | None) -> dict[str, Any] | None:
    if n is None or n < 0:
        return None
    for band, f_low, n_off, n_max in _LTE_BANDS:
        if n_off <= n <= n_max:
            freq = f_low + 0.1 * (n - n_off)
            return {"band": f"B{band}", "freqMhz": round(freq, 2)}
    return None


def decode_uarfcn(n: int | None) -> dict[str, Any] | None:
    if n is None or n < 0:
        return None
    if 10562 <= n <= 10838:
        return {"band": "B1", "freqMhz": round(0.2 * n, 1)}
    if 9662 <= n <= 9938:
        return {"band": "B2", "freqMhz": round(0.2 * n, 1)}
    if 2937 <= n <= 3088:
        return {"band": "B8", "freqMhz": round(340.0 + 0.2 * n, 1)}
    if 4357 <= n <= 4458:
        return {"band": "B5", "freqMhz": round(0.2 * n, 1)}
    return None


def decode_gsm_arfcn(n: int | None) -> dict[str, Any] | None:
    if n is None or n < 0:
        return None
    if 1 <= n <= 124:
        return {"band": "P-GSM-900", "freqMhz": round(935.0 + 0.2 * n, 1)}
    if 975 <= n <= 1023:
        return {"band": "E-GSM-900", "freqMhz": round(935.0 + 0.2 * (n - 1024), 1)}
    if 512 <= n <= 885:
        return {"band": "DCS-1800", "freqMhz": round(1805.2 + 0.2 * (n - 512), 1)}
    return None


def _mac_to_bytes(mac: str) -> bytes:
    cleaned = mac.replace(":", "").replace("-", "").strip()
    if len(cleaned) != 12:
        return b"\x02\x00\x00\x00\x00\x01"
    try:
        return bytes.fromhex(cleaned)
    except ValueError:
        return b"\x02\x00\x00\x00\x00\x01"


def _build_radiotap_header(freq_mhz: int, rssi_dbm: int) -> bytes:
    freq = freq_mhz if 2400 <= freq_mhz <= 7200 else 2412
    rssi_clamped = max(-120, min(-1, int(rssi_dbm)))
    # Flags(bit 1), Channel(bit 3, 2B-aligned), dBm AntSignal(bit 5) -> 0x0000002a
    present = 0x0000002A
    ch_flags = 0x0140 if freq >= 5000 else 0x00A0
    body = struct.pack("<BBHHb", 0x00, 0x00, freq, ch_flags, rssi_clamped)
    it_len = 8 + len(body)
    return struct.pack("<BBHI", 0, 0, it_len, present) + body


def _synthesize_fallback_ies(ssid: str, channel: int) -> bytes:
    ssid_bytes = ssid.encode("utf-8", errors="replace")[:32]
    ch = max(1, min(233, int(channel or 1)))
    ie_ssid = bytes([0, len(ssid_bytes)]) + ssid_bytes
    ie_rates = bytes([1, 4, 0x82, 0x84, 0x8B, 0x96])
    ie_ds = bytes([3, 1, ch])
    return ie_ssid + ie_rates + ie_ds


def build_80211_radiotap_pcap(
    snapshot: dict[str, Any],
    output_path: Path | None = None,
) -> Path:
    """Build a valid DLT_IEEE802_11_RADIO (linktype 127) PCAP from Omni Wi-Fi ScanResults."""
    RF_CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    if output_path is None:
        stamp = int(snapshot.get("capturedAtSec") or time.time())
        output_path = RF_CAPTURES_DIR / f"wifi_rf_{stamp}.pcap"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)

    wifi = snapshot.get("wifi") or {}
    scans = list(wifi.get("scanResults") or [])
    base_sec = int(snapshot.get("capturedAtSec") or time.time())

    # Classic libpcap header: magic, 2.4, tz, sigfigs, snaplen=65535, network=127 (IEEE802_11_RADIO)
    chunks = [struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 127)]

    for idx, ap in enumerate(scans):
        bssid = _mac_to_bytes(str(ap.get("bssid") or "02:00:00:00:00:01"))
        freq = int(ap.get("frequencyMhz") or 2412)
        channel = int(ap.get("channel") or 1)
        rssi = int(ap.get("rssiDbm") if ap.get("rssiDbm") is not None else -70)
        caps_str = str(ap.get("capabilities") or "").upper()
        ssid = str(ap.get("ssid") or "")

        raw_ie_hex = str(ap.get("rawIeBytesHex") or "").strip()
        ie_bytes = b""
        if raw_ie_hex:
            try:
                ie_bytes = bytes.fromhex(raw_ie_hex)
            except ValueError:
                ie_bytes = b""
        if not ie_bytes:
            ie_bytes = _synthesize_fallback_ies(ssid, channel)

        radiotap = _build_radiotap_header(freq, rssi)

        # 802.11 Management Beacon header (24 bytes): FC=0x0080 LE, dur=0, DA=ff*6, SA=bssid, BSSID=bssid, seq
        seq_ctrl = (idx & 0x0FFF) << 4
        dot11_hdr = (
            struct.pack("<HH", 0x0080, 0x0000)
            + b"\xff\xff\xff\xff\xff\xff"
            + bssid
            + bssid
            + struct.pack("<H", seq_ctrl)
        )
        # Fixed Beacon Parameters (12 bytes): timestamp(8B), beacon_interval=100TU(2B), capability(2B)
        cap_bits = 0x0001  # ESS
        if any(k in caps_str for k in ("RSN", "WPA", "SAE", "PSK", "EAP", "WEP", "OWE")):
            cap_bits |= 0x0010  # Privacy bit
        ts_us = (base_sec * 1_000_000) + (idx * 102400)
        beacon_fixed = struct.pack("<QHH", ts_us, 100, cap_bits)

        frame = radiotap + dot11_hdr + beacon_fixed + ie_bytes
        if len(frame) > 65535:
            frame = frame[:65535]
        rec_hdr = struct.pack("<IIII", base_sec, (idx * 1000) % 1_000_000, len(frame), len(frame))
        chunks.append(rec_hdr + frame)

    output_path.write_bytes(b"".join(chunks))
    return output_path


def _to_kali_path(pcap_path: Path, proot_mod: Any) -> tuple[str, list[str]]:
    resolved = pcap_path.resolve()
    mappings = (
        (proot_mod.TMP_DIR.resolve(), "/tmp"),
        (proot_mod.HOME.resolve(), "/host-home"),
        (proot_mod.WORKSPACE.resolve(), "/workspace"),
    )
    for host_base, proot_base in mappings:
        try:
            rel = resolved.relative_to(host_base)
            return f"{proot_base}/{rel.as_posix()}", []
        except ValueError:
            continue
    return str(resolved), [f"{resolved.parent}:{resolved.parent}"]


def dissect_pcap_with_kali_tshark(pcap_path: Path, max_frames: int = 80) -> dict[str, Any]:
    """Run Kali Linux tshark over the synthesized DLT_IEEE802_11_RADIO PCAP."""
    if not pcap_path.exists():
        return {"ok": False, "error": f"PCAP missing: {pcap_path}", "frames": []}

    try:
        import proot_linux  # type: ignore
    except Exception as exc:
        return {"ok": False, "error": f"proot_linux unavailable: {exc}", "frames": []}

    fields = [
        "frame.number",
        "wlan.bssid",
        "wlan.ssid",
        "wlan_radio.frequency",
        "wlan_radio.channel",
        "wlan_radio.signal_dbm",
        "wlan.rsn.version",
        "wlan.rsn.akms.type",
        "wlan.rsn.pcs.type",
        "wlan.rsn.capabilities.mfpc",
        "wlan.rsn.capabilities.mfpr",
        "wlan.ht.capabilities",
        "wlan.vht.capabilities",
        "wps.wifi_protected_setup_state",
        "wlan.country_info.code",
    ]
    kali_pcap, extra_binds = _to_kali_path(pcap_path, proot_linux)
    cmd = [
        "tshark",
        "-r",
        kali_pcap,
        "-c",
        str(max_frames),
        "-T",
        "fields",
        "-E",
        "header=n",
        "-E",
        "separator=|",
        "-E",
        "occurrence=a",
    ]
    for f in fields:
        cmd.extend(["-e", f])

    full_cmd, env = proot_linux.build_distro_proot_command("kali", cmd, extra_binds=extra_binds)
    proc = subprocess.run(full_cmd, env=env, text=True, capture_output=True, timeout=45)
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": (proc.stderr or proc.stdout or f"tshark exit {proc.returncode}")[:400],
            "frames": [],
        }

    frames: list[dict[str, Any]] = []
    for line in (proc.stdout or "").splitlines():
        if not line.strip():
            continue
        cols = line.split("|")
        while len(cols) < len(fields):
            cols.append("")
        row = {fields[i]: cols[i] for i in range(len(fields))}
        raw_ssid = row.get("wlan.ssid", "")
        if raw_ssid and len(raw_ssid) % 2 == 0 and all(c in "0123456789abcdefABCDEF" for c in raw_ssid):
            try:
                row["wlan.ssid_hex"] = raw_ssid
                row["wlan.ssid"] = bytes.fromhex(raw_ssid).decode("utf-8", errors="replace")
            except ValueError:
                pass
        frames.append(row)

    return {
        "ok": True,
        "pcap": str(pcap_path),
        "dissectedFrames": len(frames),
        "frames": frames,
    }


def _load_previous_serving_cell() -> dict[str, Any] | None:
    if not RF_HISTORY_FILE.exists():
        return None
    try:
        lines = RF_HISTORY_FILE.read_text(encoding="utf-8").splitlines()
        for line in reversed(lines):
            if not line.strip():
                continue
            item = json.loads(line)
            if isinstance(item, dict) and item.get("servingCell"):
                return item["servingCell"]
    except Exception:
        return None
    return None


def _append_history(entry: dict[str, Any]) -> None:
    RF_CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if RF_HISTORY_FILE.exists():
        lines = RF_HISTORY_FILE.read_text(encoding="utf-8").splitlines()[-499:]
    lines.append(json.dumps(entry, separators=(",", ":")))
    RF_HISTORY_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def analyze_snapshot(
    snapshot: dict[str, Any],
    run_tshark: bool = True,
    pcap_path: Path | None = None,
    record_history: bool = True,
) -> dict[str, Any]:
    """Decode cellular ARFCNs, audit Wi-Fi/cellular security, build 802.11 PCAP & run Kali tshark."""
    wifi = snapshot.get("wifi") or {}
    scans = list(wifi.get("scanResults") or [])
    cellular = snapshot.get("cellular") or {}
    raw_cells = list(cellular.get("cells") or [])

    # 1. Enrich cellular records with ARFCN -> frequency & band
    enriched_cells: list[dict[str, Any]] = []
    serving_cell: dict[str, Any] | None = None
    for cell in raw_cells:
        c = dict(cell)
        rat = str(c.get("rat") or "")
        decoded = None
        if rat == "NR":
            decoded = decode_nrarfcn(c.get("nrarfcn"))
        elif rat == "LTE":
            decoded = decode_earfcn(c.get("earfcn"))
        elif rat == "WCDMA":
            decoded = decode_uarfcn(c.get("uarfcn"))
        elif rat == "GSM":
            decoded = decode_gsm_arfcn(c.get("arfcn"))
        if decoded:
            c["decodedRf"] = decoded
        enriched_cells.append(c)
        if c.get("isRegistered") and serving_cell is None:
            serving_cell = c
    if serving_cell is None and enriched_cells:
        serving_cell = enriched_cells[0]

    # 2. Cellular anomaly audit
    cellular_findings: list[dict[str, str]] = []
    data_name = str(cellular.get("dataNetworkTypeName") or "")
    if "2G" in data_name or (serving_cell and serving_cell.get("rat") == "GSM"):
        cellular_findings.append({
            "severity": "HIGH",
            "type": "CELLULAR_2G_DOWNGRADE",
            "detail": f"Device attached/observing 2G GSM ({data_name}); legacy A5/0..A5/3 ciphers lack mutual auth.",
        })
    if serving_cell:
        tac = serving_cell.get("tac") if serving_cell.get("tac") is not None else serving_cell.get("lac")
        if tac is None or tac == 0:
            cellular_findings.append({
                "severity": "MEDIUM",
                "type": "MISSING_TAC_LAC",
                "detail": "Serving cell lacks valid TAC/LAC identifier.",
            })
        sinr = serving_cell.get("ssSinr") if serving_cell.get("rat") == "NR" else serving_cell.get("rssnr")
        if isinstance(sinr, (int, float)) and sinr < 0:
            cellular_findings.append({
                "severity": "LOW",
                "type": "LOW_SINR",
                "detail": f"Serving cell SNR/SINR is negative ({sinr} dB), indicating heavy interference or edge coverage.",
            })
        prev = _load_previous_serving_cell()
        if prev and prev.get("rat") and serving_cell.get("rat"):
            prev_pci = prev.get("pci") or prev.get("psc")
            cur_pci = serving_cell.get("pci") or serving_cell.get("psc")
            if prev.get("rat") != serving_cell.get("rat") or prev_pci != cur_pci:
                cellular_findings.append({
                    "severity": "INFO",
                    "type": "SERVING_CELL_CHANGE",
                    "detail": (
                        f"Serving cell shifted from {prev.get('rat')} PCI={prev_pci} -> "
                        f"{serving_cell.get('rat')} PCI={cur_pci}."
                    ),
                })

    # 3. Synthesize genuine 802.11 Radiotap PCAP
    pcap_out = build_80211_radiotap_pcap(snapshot, output_path=pcap_path) if scans else None

    # 4. Run Kali Linux tshark over the PCAP
    tshark_res: dict[str, Any] = {"ok": False, "skipped": True, "frames": []}
    if pcap_out and run_tshark:
        tshark_res = dissect_pcap_with_kali_tshark(pcap_out)

    tshark_by_bssid: dict[str, dict[str, Any]] = {}
    for fr in tshark_res.get("frames") or []:
        bssid = str(fr.get("wlan.bssid") or "").lower()
        if bssid:
            tshark_by_bssid[bssid] = fr

    # 5. Wi-Fi security & spectrum audit (combining ScanResult + tshark RSN/HT/VHT/WPS fields)
    wifi_findings: list[dict[str, str]] = []
    ssid_bssids: dict[str, set[str]] = {}
    channel_counts: dict[int, int] = {}
    for ap in scans:
        ssid = str(ap.get("ssid") or "<hidden>")
        bssid = str(ap.get("bssid") or "").lower()
        caps = str(ap.get("capabilities") or "").upper()
        ch = int(ap.get("channel") or 0)
        if ch > 0:
            channel_counts[ch] = channel_counts.get(ch, 0) + 1
        if ssid != "<hidden>" and bssid:
            ssid_bssids.setdefault(ssid, set()).add(bssid)

        ts_row = tshark_by_bssid.get(bssid, {})
        wps_state = ts_row.get("wps.wifi_protected_setup_state", "")
        mfpc = ts_row.get("wlan.rsn.capabilities.mfpc", "")

        if "ESS" in caps and not any(k in caps for k in ("WPA", "RSN", "SAE", "WEP", "OWE", "EAP")):
            wifi_findings.append({
                "severity": "HIGH",
                "type": "OPEN_WIFI_AP",
                "detail": f"Open network SSID='{ssid}' ({bssid}) on ch {ch} ({ap.get('rssiDbm')} dBm) without encryption.",
            })
        elif "WEP" in caps:
            wifi_findings.append({
                "severity": "CRITICAL",
                "type": "WEP_DEPRECATED",
                "detail": f"Weak WEP AP SSID='{ssid}' ({bssid}).",
            })
        elif "WPA-" in caps and "WPA2" not in caps and "RSN" not in caps:
            wifi_findings.append({
                "severity": "HIGH",
                "type": "WPA1_TKIP_ONLY",
                "detail": f"Legacy WPA1/TKIP AP SSID='{ssid}' ({bssid}) without RSN/WPA2.",
            })
        if "[WPS]" in caps or wps_state:
            wifi_findings.append({
                "severity": "MEDIUM",
                "type": "WPS_ENABLED",
                "detail": f"WPS advertised on SSID='{ssid}' ({bssid}); check Pixie-Dust / PIN lockout policy.",
            })
        if mfpc in ("0", "False", "false"):
            wifi_findings.append({
                "severity": "LOW",
                "type": "PMF_NOT_ADVERTISED",
                "detail": f"802.11w PMF (MFPC=0) disabled on SSID='{ssid}' ({bssid}); management frames unprotected against spoofed deauth.",
            })

    for ssid, bssids in ssid_bssids.items():
        # Flag only suspicious large multi-BSSID fanout (>3) or OUI diversity hint in summary
        if len(bssids) > 1:
            ouis = {b[:8] for b in bssids}
            if len(ouis) > 1:
                wifi_findings.append({
                    "severity": "HIGH",
                    "type": "MIXED_OUI_SAME_SSID",
                    "detail": f"SSID '{ssid}' broadcast across {len(bssids)} BSSIDs from {len(ouis)} distinct vendor OUIs ({sorted(ouis)}): verify Evil-Twin vs multi-vendor mesh.",
                })

    if record_history:
        _append_history({
            "capturedAtSec": snapshot.get("capturedAtSec"),
            "capturedAtIso": snapshot.get("capturedAtIso"),
            "wifiScanCount": len(scans),
            "cellCount": len(enriched_cells),
            "pcap": str(pcap_out) if pcap_out else None,
            "servingCell": {
                "rat": serving_cell.get("rat"),
                "pci": serving_cell.get("pci") or serving_cell.get("psc"),
                "tac": serving_cell.get("tac") or serving_cell.get("lac"),
                "dbm": serving_cell.get("dbm"),
            } if serving_cell else None,
        })

    return {
        "ok": True,
        "capturedAtSec": snapshot.get("capturedAtSec"),
        "capturedAtIso": snapshot.get("capturedAtIso"),
        "permissions": snapshot.get("permissions"),
        "warnings": snapshot.get("warnings") or [],
        "wifi": {
            "enabled": wifi.get("enabled"),
            "connection": wifi.get("connection"),
            "scanCount": len(scans),
            "channelOccupancy": dict(sorted(channel_counts.items())),
            "findings": wifi_findings,
            "pcapPath": str(pcap_out) if pcap_out else None,
            "topAps": [
                {
                    "ssid": ap.get("ssid"),
                    "bssid": ap.get("bssid"),
                    "rssiDbm": ap.get("rssiDbm"),
                    "channel": ap.get("channel"),
                    "frequencyMhz": ap.get("frequencyMhz"),
                    "channelWidthMhz": ap.get("channelWidthMhz"),
                    "wifiStandard": ap.get("wifiStandard"),
                    "capabilities": ap.get("capabilities"),
                    "ieCount": ap.get("ieCount"),
                    "tsharkDissected": tshark_by_bssid.get(str(ap.get("bssid") or "").lower()),
                }
                for ap in scans[:25]
            ],
        },
        "cellular": {
            "operatorName": cellular.get("operatorName"),
            "operatorMccMnc": cellular.get("operatorMccMnc"),
            "dataNetworkTypeName": data_name,
            "cellCount": len(enriched_cells),
            "servingCell": serving_cell,
            "cells": enriched_cells,
            "findings": cellular_findings,
        },
        "tshark": {
            "ok": tshark_res.get("ok"),
            "dissectedFrames": tshark_res.get("dissectedFrames", 0),
            "error": tshark_res.get("error"),
        },
        "captureBoundaries": (
            "Rootless Android RF Bridge: dissects live WifiManager ScanResult + raw 802.11 Information Elements "
            "as DLT_IEEE802_11_RADIO PCAP via Kali tshark, plus TelephonyManager 5G/4G/3G/2G serving & neighbor RF telemetry. "
            "802.11 raw monitor frames and /dev/diag baseband RRC/NAS messages require root/external adapter."
        ),
    }


def _call_omni_tool(tool_name: str, arguments: dict[str, str], timeout_sec: float = 15.0) -> dict[str, Any]:
    token = load_phone_mcp_token()
    if not token:
        raise RuntimeError("Phone-MCP token not found; run `phone-ctl token set <TOKEN>` first.")
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    req = urllib.request.Request(
        DEFAULT_PHONE_MCP_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        rpc = json.loads(resp.read().decode("utf-8"))
    if rpc.get("error"):
        raise RuntimeError(f"Omni RPC error: {rpc['error']}")
    res = rpc.get("result") or {}
    content = res.get("content") or []
    txt = content[0].get("text", "{}") if content else "{}"
    if res.get("isError"):
        raise RuntimeError(txt)
    return json.loads(txt)


def pull_rawcap_pcap(output_path: Path | None = None) -> tuple[Path, dict[str, Any]]:
    RF_CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    out = output_path or (RF_CAPTURES_DIR / "rawcap_latest.pcap")
    offset = 0
    total = 0
    chunks: list[bytes] = []
    meta: dict[str, Any] = {}
    while True:
        chunk_res = _call_omni_tool(
            "raw_packet_capture",
            {"action": "read_pcap", "offset": str(offset), "max_bytes": "524288"},
        )
        meta = chunk_res
        b64 = str(chunk_res.get("dataBase64") or "")
        raw = base64.b64decode(b64) if b64 else b""
        chunks.append(raw)
        total = int(chunk_res.get("totalBytes") or 0)
        offset += len(raw)
        if not chunk_res.get("hasMore") or not raw:
            break
    out.write_bytes(b"".join(chunks))
    return out, {"sourcePcap": meta.get("pcapPath"), "totalBytes": total, "pulledBytes": out.stat().st_size}


def analyze_rawcap_pcap(pcap_path: Path, max_packets: int = 500) -> dict[str, Any]:
    """Dissect a DLT_RAW (.pcap) 5G/4G/Wi-Fi packet capture via Kali Linux tshark."""
    if not pcap_path.exists():
        return {"ok": False, "error": f"RawCap PCAP not found: {pcap_path}"}
    try:
        import proot_linux  # type: ignore
    except Exception as exc:
        return {"ok": False, "error": f"proot_linux unavailable: {exc}"}

    kali_pcap, extra_binds = _to_kali_path(pcap_path, proot_linux)
    fields = [
        "frame.number",
        "_ws.col.Protocol",
        "ip.src",
        "ipv6.src",
        "ip.dst",
        "ipv6.dst",
        "tcp.srcport",
        "udp.srcport",
        "tcp.dstport",
        "udp.dstport",
        "dns.qry.name",
        "http.request.method",
        "http.host",
        "http.request.uri",
        "tls.handshake.extensions_server_name",
        "frame.len",
    ]
    cmd = [
        "tshark",
        "-r",
        kali_pcap,
        "-c",
        str(max_packets),
        "-T",
        "fields",
        "-E",
        "header=n",
        "-E",
        "separator=|",
        "-E",
        "occurrence=f",
    ]
    for f in fields:
        cmd.extend(["-e", f])

    full_cmd, env = proot_linux.build_distro_proot_command("kali", cmd, extra_binds=extra_binds)
    proc = subprocess.run(full_cmd, env=env, text=True, capture_output=True, timeout=60)
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": (proc.stderr or proc.stdout or f"tshark exit {proc.returncode}")[:400],
        }

    protocols: dict[str, int] = {}
    endpoints: dict[str, int] = {}
    dns_queries: set[str] = set()
    tls_snis: set[str] = set()
    http_requests: list[dict[str, str]] = []
    packets: list[dict[str, Any]] = []

    for line in (proc.stdout or "").splitlines():
        if not line.strip():
            continue
        cols = line.split("|")
        while len(cols) < len(fields):
            cols.append("")
        row = {fields[i]: cols[i] for i in range(len(fields))}
        proto = row["_ws.col.Protocol"] or "UNKNOWN"
        src = row["ip.src"] or row["ipv6.src"]
        dst = row["ip.dst"] or row["ipv6.dst"]
        sport = row["tcp.srcport"] or row["udp.srcport"]
        dport = row["tcp.dstport"] or row["udp.dstport"]

        protocols[proto] = protocols.get(proto, 0) + 1
        if dst:
            endpoints[dst] = endpoints.get(dst, 0) + 1
        if row["dns.qry.name"]:
            dns_queries.add(row["dns.qry.name"])
        if row["tls.handshake.extensions_server_name"]:
            tls_snis.add(row["tls.handshake.extensions_server_name"])
        if row["http.request.method"]:
            http_requests.append({
                "method": row["http.request.method"],
                "host": row["http.host"],
                "uri": row["http.request.uri"],
                "dst": f"{dst}:{dport}",
            })
        if len(packets) < 50:
            packets.append({
                "no": row["frame.number"],
                "proto": proto,
                "src": f"{src}:{sport}" if sport else src,
                "dst": f"{dst}:{dport}" if dport else dst,
                "len": row["frame.len"],
                "dns": row["dns.qry.name"],
                "sni": row["tls.handshake.extensions_server_name"],
                "http": f"{row['http.request.method']} {row['http.host']}{row['http.request.uri']}".strip(),
            })

    findings: list[dict[str, str]] = []
    if http_requests:
        findings.append({
            "severity": "MEDIUM",
            "type": "CLEARTEXT_HTTP_TRAFFIC",
            "detail": f"Observed {len(http_requests)} unencrypted HTTP request(s) across captured cellular/Wi-Fi traffic.",
        })

    return {
        "ok": True,
        "pcapPath": str(pcap_path),
        "packetCount": sum(protocols.values()),
        "protocols": dict(sorted(protocols.items(), key=lambda kv: kv[1], reverse=True)),
        "topDestinations": dict(sorted(endpoints.items(), key=lambda kv: kv[1], reverse=True)[:20]),
        "dnsQueries": sorted(dns_queries),
        "tlsSniHosts": sorted(tls_snis),
        "httpRequests": http_requests[:30],
        "samplePackets": packets,
        "findings": findings,
        "captureBoundaries": (
            "Rootless VpnService RawCap Tunnel (DLT_RAW 101): captures live 5G/4G/Wi-Fi IPv4/IPv6 "
            "TCP/UDP/DNS/ICMP/TLS/HTTP packets passing through Android userspace networking. "
            "Baseband NAS/RRC signaling requires root + /dev/diag."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="rf-analyze",
        description="Analyze live Android Wi-Fi 802.11 IEs + 5G/LTE/WCDMA/GSM RF + RawCap L3-L7 PCAP via Kali tshark",
    )
    parser.add_argument("--scan", action="store_true", help="Trigger an active Wi-Fi scan before snapshot")
    parser.add_argument("--max-aps", type=int, default=100, help="Max Wi-Fi scan results to include")
    parser.add_argument("--no-tshark", action="store_true", help="Skip Kali tshark PCAP dissection")
    parser.add_argument("--json-file", type=Path, help="Analyze an offline rf_signal_snapshot JSON file instead of polling :8788")
    parser.add_argument("--pcap-out", type=Path, help="Explicit output path for synthesized DLT_IEEE802_11_RADIO .pcap")
    parser.add_argument(
        "--rawcap",
        choices=["status", "start", "stop", "analyze"],
        help="Control or dissect live rootless 5G/4G/Wi-Fi VpnService RawCap tunnel",
    )
    parser.add_argument("--rawcap-file", type=Path, help="Analyze an offline DLT_RAW .pcap file directly with Kali tshark")
    parser.add_argument("--exclude-vscodroid", action="store_true", help="Exclude VSCodroid package when starting RawCap tunnel")
    parser.add_argument("--sensors", action="store_true", help="Read live phone hardware sensors (IMU/Env/Battery/Thermal/GNSS) via Omni")
    args = parser.parse_args()

    if args.sensors:
        print(json.dumps(_call_omni_tool("sensor_snapshot", {"duration_ms": "250", "rate": "game"}), indent=2))
        return

    if args.rawcap_file:
        print(json.dumps(analyze_rawcap_pcap(args.rawcap_file), indent=2))
        return

    if args.rawcap:
        if args.rawcap == "status":
            res = _call_omni_tool("raw_packet_capture", {"action": "status"})
            print(json.dumps({"ok": True, "rawCap": res}, indent=2))
        elif args.rawcap == "start":
            res = _call_omni_tool(
                "raw_packet_capture",
                {"action": "start", "exclude_vscodroid": "true" if args.exclude_vscodroid else "false"},
            )
            print(json.dumps(res, indent=2))
        elif args.rawcap == "stop":
            res = _call_omni_tool("raw_packet_capture", {"action": "stop"})
            print(json.dumps(res, indent=2))
        elif args.rawcap == "analyze":
            pcap_file, pull_meta = pull_rawcap_pcap(output_path=args.pcap_out)
            rep = analyze_rawcap_pcap(pcap_file)
            rep["pull"] = pull_meta
            print(json.dumps(rep, indent=2))
        return

    if args.json_file:
        snapshot = json.loads(args.json_file.read_text(encoding="utf-8"))
    else:
        snapshot = fetch_omni_rf_snapshot(trigger_scan=args.scan, max_aps=args.max_aps)

    report = analyze_snapshot(
        snapshot,
        run_tshark=not args.no_tshark,
        pcap_path=args.pcap_out,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
