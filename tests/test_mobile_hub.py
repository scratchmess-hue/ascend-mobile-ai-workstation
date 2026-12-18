"""Verification for the Antigravity mobile MCP hub, Gemini bridge and portable patch."""

from __future__ import annotations

import json
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
MCP = WORKSPACE / "tools" / "antigravity-mcp" / "server.mjs"
BRIDGE = WORKSPACE / "tools" / "gemini-bridge" / "bridge_server.mjs"
PATCH = WORKSPACE / "dist" / "antigravity-vscodroid-patch-v3.0.0.tar.gz"


def _rpc(db: Path, *msgs: dict) -> list[dict]:
    env = dict(os.environ, ANTIGRAVITY_HUB_DB=str(db))
    out = subprocess.run(
        ["node", str(MCP)],
        input="\n".join(json.dumps(m) for m in msgs) + "\n",
        capture_output=True, text=True, env=env, timeout=30, check=True,
    ).stdout
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def test_mcp_tools_and_memory_roundtrip() -> None:
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "hub.db"
        res = _rpc(
            db,
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_save", "arguments": {"key": "k", "value": "v", "tags": ["t"]}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "memory_search", "arguments": {"tag": "t"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "gemini_bridge_send", "arguments": {"content": "hello phone"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
        )
        by_id = {r["id"]: r for r in res}
        names = {t["name"] for t in by_id[2]["result"]["tools"]}
        assert {"workstation_status", "background_job_start", "memory_save", "gemini_bridge_inbox", "gemini_bridge_send", "phone_mcp_call", "phone_sensors"} <= names
        found = json.loads(by_id[4]["result"]["content"][0]["text"])
        assert found and found[0]["key"] == "k"
        assert by_id[5]["result"]["isError"] is False
        assert by_id[6]["result"]["isError"] is True


def test_background_job_exit_code_and_log_format() -> None:
    server_src = MCP.read_text(encoding="utf-8")
    assert "PIPESTATUS[0]" in server_src
    assert "[STARTED ${new Date().toISOString()}]" in server_src
    assert "[STARTED $(${new Date().toISOString()})]" not in server_src


def test_bridge_http_flow_and_mcp_auth() -> None:
    script = r"""
import { createBridgeServer } from process.argv[1];
""".replace("from process.argv[1]", f"from '{BRIDGE}'")
    script += r"""
import os from 'node:os'; import path from 'node:path'; import fs from 'node:fs';
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'br-'));
const b = createBridgeServer({ dbPath: path.join(dir, 'b.db'), host: '127.0.0.1', port: 0 });
const addr = await b.listen();
const base = `http://127.0.0.1:${addr.port}`;
const j = async (u, o) => (await fetch(base + u, o));
let r = await j('/api/health'); if (!(await r.json()).status) throw new Error('health');
r = await j('/api/inbound', { method: 'POST', body: JSON.stringify({ content: 'hi' }) });
if (r.status !== 201) throw new Error('inbound ' + r.status);
r = await j('/api/outbound', { method: 'POST', body: JSON.stringify({ content: 'yo' }) });
if (r.status !== 201) throw new Error('outbound');
r = await j('/share?text=shared', { redirect: 'manual' }); if (r.status !== 302) throw new Error('share');
r = await j('/api/messages'); const m = await r.json(); if (m.messages.length !== 3) throw new Error('count ' + m.messages.length);
r = await j('/mcp', { method: 'POST', body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }) });
if (r.status !== 401) throw new Error('mcp must require bearer');
r = await j('/mcp', { method: 'POST', headers: { Authorization: 'Bearer ' + b.apiToken }, body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }) });
if ((await r.json()).result.tools.length < 2) throw new Error('mcp tools');
r = await j('/api/inbound', { method: 'POST', body: JSON.stringify({ content: '' }) }); if (r.status !== 400) throw new Error('empty');
await b.closeAll(); fs.rmSync(dir, { recursive: true, force: true });
console.log('BRIDGE_OK');
"""
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, dir=str(WORKSPACE / "tools")) as tf:
        tf.write(script)
        path = tf.name
    try:
        res = subprocess.run(["node", path], capture_output=True, text=True, timeout=40)
        assert "BRIDGE_OK" in res.stdout, res.stdout + res.stderr
    finally:
        Path(path).unlink(missing_ok=True)


def test_patch_bundle_is_credential_free() -> None:
    assert PATCH.exists(), "run tools/build_vscodroid_patch.py"
    with tarfile.open(PATCH) as tf:
        names = tf.getnames()
        assert any(n.endswith("install.py") for n in names)
        assert any(n.endswith(".vsix") for n in names)
        for n in names:
            low = n.lower()
            assert not any(x in low for x in (".env", ".keystore", ".jks", ".db", "credential", "token")), n
        for m in tf.getmembers():
            if m.isfile() and not m.name.endswith(".vsix"):
                body = tf.extractfile(m).read().decode("utf-8", "ignore")
                assert "AIza" not in body and "PRIVATE KEY" not in body, m.name


def test_rf_analyzer_pcap_and_kali_tshark(tmp_path: Path) -> None:
    import json
    import sys

    sys.path.insert(0, str(WORKSPACE / "tools"))
    import rf_analyzer  # type: ignore

    assert rf_analyzer.decode_nrarfcn(636666)["bandHint"] == "n78"
    assert rf_analyzer.decode_earfcn(1850)["band"] == "B3"
    assert rf_analyzer.decode_uarfcn(10700)["band"] == "B1"
    assert rf_analyzer.decode_gsm_arfcn(50)["band"] == "P-GSM-900"

    # Build a synthetic ScanResult containing SSID IE + RSN IE (WPA2-PSK, AES, MFPC=1) + GSM/NR cells
    rsn_ie = bytes.fromhex("30140100000fac040100000fac040100000fac028c00")
    ssid_ie = bytes([0, len("LabTestWiFi")]) + b"LabTestWiFi"
    ds_ie = bytes([3, 1, 6])
    raw_hex = (ssid_ie + ds_ie + rsn_ie).hex()

    sample_snapshot = {
        "capturedAtSec": 1797250000,
        "capturedAtIso": "2026-12-14T15:00:00Z",
        "permissions": {"fineLocation": True, "readPhoneState": True, "nearbyWifiDevices": True, "locationEnabled": True},
        "wifi": {
            "enabled": True,
            "connection": {"ssid": "LabTestWiFi", "bssid": "aa:bb:cc:11:22:33", "rssiDbm": -48, "frequencyMhz": 2437, "channel": 6},
            "scanResults": [
                {
                    "ssid": "LabTestWiFi",
                    "bssid": "aa:bb:cc:11:22:33",
                    "rssiDbm": -48,
                    "frequencyMhz": 2437,
                    "channel": 6,
                    "channelWidthMhz": 20,
                    "wifiStandard": "802.11ax",
                    "capabilities": "[WPA2-PSK-CCMP][RSN-PSK-CCMP][ESS][MFPC]",
                    "ieCount": 3,
                    "rawIeBytesHex": raw_hex,
                },
                {
                    "ssid": "FreeRogueOpen",
                    "bssid": "de:ad:be:ef:00:01",
                    "rssiDbm": -62,
                    "frequencyMhz": 5180,
                    "channel": 36,
                    "channelWidthMhz": 80,
                    "wifiStandard": "802.11ac",
                    "capabilities": "[ESS]",
                    "ieCount": 0,
                    "rawIeBytesHex": "",
                },
            ],
        },
        "cellular": {
            "operatorName": "TestNet",
            "operatorMccMnc": "42901",
            "dataNetworkTypeName": "NR_5G",
            "cellCount": 2,
            "cells": [
                {"rat": "NR", "isRegistered": True, "pci": 211, "tac": 4001, "nrarfcn": 636666, "dbm": -82, "ssRsrp": -82, "ssSinr": 18},
                {"rat": "GSM", "isRegistered": False, "cid": 1001, "lac": 200, "arfcn": 50, "dbm": -95},
            ],
        },
    }

    pcap_out = tmp_path / "test_rf.pcap"
    report = rf_analyzer.analyze_snapshot(
        sample_snapshot,
        run_tshark=True,
        pcap_path=pcap_out,
        record_history=False,
    )
    assert report["ok"] is True
    assert pcap_out.exists() and pcap_out.stat().st_size > 100
    assert report["cellular"]["servingCell"]["decodedRf"]["bandHint"] == "n78"
    assert any(f["type"] == "OPEN_WIFI_AP" for f in report["wifi"]["findings"])
    # Verify real Kali Linux tshark dissected the synthesized 802.11 Radiotap PCAP
    assert report["tshark"]["ok"] is True, report["tshark"]
    assert report["tshark"]["dissectedFrames"] == 2
    ap0_ts = report["wifi"]["topAps"][0]["tsharkDissected"]
    assert ap0_ts["wlan.ssid"] == "LabTestWiFi"
    assert ap0_ts["wlan.rsn.version"] == "1"
    assert ap0_ts["wlan.rsn.capabilities.mfpc"] == "True"

    # Also verify rf_signal_analyze and rf_rawcap_analyze are registered in antigravity-mobile-hub MCP tools/list
    server_js = (WORKSPACE / "tools" / "antigravity-mcp" / "server.mjs").read_text(encoding="utf-8")
    assert "rf_signal_analyze" in server_js
    assert "rf_rawcap_analyze" in server_js


def test_rawcap_dlt_raw_pcap_and_kali_tshark(tmp_path: Path) -> None:
    import socket
    import struct
    import sys

    sys.path.insert(0, str(WORKSPACE / "tools"))
    import rf_analyzer  # type: ignore

    def cksum(data: bytes) -> int:
        if len(data) % 2:
            data += b"\x00"
        s = sum(struct.unpack(f"!{len(data)//2}H", data))
        while s >> 16:
            s = (s & 0xFFFF) + (s >> 16)
        return (~s) & 0xFFFF

    def ipv4_udp(src: str, sport: int, dst: str, dport: int, payload: bytes) -> bytes:
        s_b, d_b = socket.inet_aton(src), socket.inet_aton(dst)
        udp_len = 8 + len(payload)
        pseudo = struct.pack("!4s4sBBH", s_b, d_b, 0, 17, udp_len)
        udp_hdr0 = struct.pack("!HHHH", sport, dport, udp_len, 0)
        u_ck = cksum(pseudo + udp_hdr0 + payload) or 0xFFFF
        udp = struct.pack("!HHHH", sport, dport, udp_len, u_ck) + payload
        ip0 = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 1, 0x4000, 64, 17, 0, s_b, d_b)
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 1, 0x4000, 64, 17, cksum(ip0), s_b, d_b)
        return ip + udp

    def ipv4_tcp(src: str, sport: int, dst: str, dport: int, payload: bytes) -> bytes:
        s_b, d_b = socket.inet_aton(src), socket.inet_aton(dst)
        tcp_len = 20 + len(payload)
        pseudo = struct.pack("!4s4sBBH", s_b, d_b, 0, 6, tcp_len)
        tcp0 = struct.pack("!HHIIBBHHH", sport, dport, 1000, 1, 0x50, 0x18, 65535, 0, 0)
        t_ck = cksum(pseudo + tcp0 + payload)
        tcp = struct.pack("!HHIIBBHHH", sport, dport, 1000, 1, 0x50, 0x18, 65535, t_ck, 0) + payload
        ip0 = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 2, 0x4000, 64, 6, 0, s_b, d_b)
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 2, 0x4000, 64, 6, cksum(ip0), s_b, d_b)
        return ip + tcp

    dns_payload = (
        b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
        b"\x07testapi\x07example\x03org\x00\x00\x01\x00\x01"
    )
    pkt1 = ipv4_udp("10.215.173.1", 51000, "8.8.8.8", 53, dns_payload)
    pkt2 = ipv4_tcp("10.215.173.1", 51001, "93.184.216.34", 80, b"GET /health HTTP/1.1\r\nHost: testapi.example.org\r\n\r\n")

    pcap_file = tmp_path / "rawcap_test.pcap"
    raw_chunks = [struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101)]
    for i, pkt in enumerate((pkt1, pkt2), start=1):
        raw_chunks.append(struct.pack("<IIII", 1797250000 + i, 0, len(pkt), len(pkt)) + pkt)
    pcap_file.write_bytes(b"".join(raw_chunks))

    rep = rf_analyzer.analyze_rawcap_pcap(pcap_file)
    assert rep["ok"] is True, rep
    assert rep["packetCount"] == 2
    assert "testapi.example.org" in rep["dnsQueries"]
    assert any(h["host"] == "testapi.example.org" and h["uri"] == "/health" for h in rep["httpRequests"])
    assert any(f["type"] == "CLEARTEXT_HTTP_TRAFFIC" for f in rep["findings"])

