"""Offline Packet Crafter, Wireshark PCAP Parser/Editor/Anonymizer & Defensive Threat-Hunting Analyzer.

Includes:
- Standards-compliant Ethernet + IPv4 + TCP/UDP/ICMP/DNS/HTTP/TLS-ClientHello crafting (RFC-1071 checksums)
- PCAP parsing, non-destructive IPv4 anonymization & Wireshark-compatible export
- TCP stream reassembly, TLS ClientHello SNI & JA3 fingerprinting, HTTP session extraction, Flow Summary
- Periodic C2 beacon detection & high-entropy DNS tunneling detection
"""

from __future__ import annotations

import hashlib
import socket
import struct
import time
from pathlib import Path
from typing import Any

import numpy as np

from dfir_studio.editor import DERIVED_DIR, _resolve_allowed_path, record_audit_entry


PCAP_GLOBAL_HDR_MAGIC = 0xA1B2C3D4
LINKTYPE_ETHERNET = 1

# Standard GREASE values excluded from JA3 fingerprints (RFC 8701)
GREASE_VALUES = {
    0x0A0A, 0x1A1A, 0x2A2A, 0x3A3A, 0x4A4A, 0x5A5A, 0x6A6A, 0x7A7A,
    0x8A8A, 0x9A9A, 0xAAAA, 0xBABA, 0xCACA, 0xDADA, 0xEAEA, 0xFAFA,
}


def _rfc1071_checksum(data: bytes) -> int:
    if len(data) % 2 == 1:
        data += b"\x00"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def _parse_mac(mac: str) -> bytes:
    parts = mac.replace("-", ":").split(":")
    if len(parts) != 6:
        raise ValueError(f"Invalid MAC address: {mac}")
    return bytes(int(p, 16) for p in parts)


def _encode_dns_query(domain: str, qtype: int = 1, txid: int = 0x1337) -> bytes:
    hdr = struct.pack("!HHHHHH", txid & 0xFFFF, 0x0100, 1, 0, 0, 0)
    labels = b"".join(
        bytes([len(lbl.encode("ascii"))]) + lbl.encode("ascii")
        for lbl in domain.strip(".").split(".")
        if lbl
    ) + b"\x00"
    return hdr + labels + struct.pack("!HH", qtype, 1)


def _build_tls_client_hello(sni: str = "sync.darkrelay.example") -> bytes:
    """Build a valid TLS 1.2/1.3 ClientHello record with SNI, Supported Groups & EC Point Formats for JA3 testing."""
    sni_b = sni.encode("ascii")
    sni_list = struct.pack("!BH", 0, len(sni_b)) + sni_b
    sni_ext_body = struct.pack("!H", len(sni_list)) + sni_list
    ext_sni = struct.pack("!HH", 0x0000, len(sni_ext_body)) + sni_ext_body

    # Extension 0x000a: supported_groups (x25519=29, secp256r1=23, secp384r1=24)
    groups = struct.pack("!HHHH", 6, 29, 23, 24)
    ext_groups = struct.pack("!HH", 0x000A, len(groups)) + groups

    # Extension 0x000b: ec_point_formats (uncompressed=0)
    ec_fmt = struct.pack("!BB", 1, 0)
    ext_ec = struct.pack("!HH", 0x000B, len(ec_fmt)) + ec_fmt

    exts = ext_sni + ext_groups + ext_ec
    ciphers = struct.pack("!HHHHH", 0x1301, 0x1302, 0xC02F, 0xC030, 0xCCA9)
    ch_body = (
        struct.pack("!H", 0x0303)          # ClientVersion TLS 1.2
        + (b"\x42" * 32)                   # Random
        + b"\x00"                          # Session ID len = 0
        + struct.pack("!H", len(ciphers)) + ciphers
        + b"\x01\x00"                      # Compression methods: null
        + struct.pack("!H", len(exts)) + exts
    )
    hs = struct.pack("!B", 0x01) + len(ch_body).to_bytes(3, "big") + ch_body
    return struct.pack("!BHH", 0x16, 0x0301, len(hs)) + hs


def _parse_tls_client_hello(payload: bytes) -> dict[str, Any] | None:
    """Parse TLS Handshake ClientHello to extract SNI hostname and exact JA3 string + MD5 fingerprint."""
    if len(payload) < 48 or payload[0] != 0x16:
        return None
    rec_len = struct.unpack("!H", payload[3:5])[0]
    if 5 + rec_len > len(payload) or payload[5] != 0x01:
        return None
    pos = 9  # Skip 5B record header + 1B hs type + 3B hs len
    if pos + 34 > len(payload):
        return None
    client_ver = struct.unpack("!H", payload[pos : pos + 2])[0]
    pos += 34  # version (2) + random (32)
    if pos >= len(payload):
        return None
    sid_len = payload[pos]
    pos += 1 + sid_len
    if pos + 2 > len(payload):
        return None
    cs_len = struct.unpack("!H", payload[pos : pos + 2])[0]
    pos += 2
    if pos + cs_len > len(payload):
        return None
    ciphers = [
        c for c in struct.unpack(f"!{cs_len // 2}H", payload[pos : pos + cs_len])
        if c not in GREASE_VALUES
    ]
    pos += cs_len
    if pos >= len(payload):
        return None
    comp_len = payload[pos]
    pos += 1 + comp_len

    sni = None
    ext_ids: list[int] = []
    curves: list[int] = []
    ec_formats: list[int] = []

    if pos + 2 <= len(payload):
        ext_total = struct.unpack("!H", payload[pos : pos + 2])[0]
        pos += 2
        ext_end = min(len(payload), pos + ext_total)
        while pos + 4 <= ext_end:
            etype, elen = struct.unpack("!HH", payload[pos : pos + 4])
            pos += 4
            edata = payload[pos : pos + elen]
            pos += elen
            if etype in GREASE_VALUES:
                continue
            ext_ids.append(etype)
            if etype == 0x0000 and len(edata) >= 5:
                name_len = struct.unpack("!H", edata[3:5])[0]
                if 5 + name_len <= len(edata):
                    sni = edata[5 : 5 + name_len].decode("ascii", errors="replace")
            elif etype == 0x000A and len(edata) >= 2:
                glen = struct.unpack("!H", edata[:2])[0]
                if 2 + glen <= len(edata):
                    curves = [
                        g for g in struct.unpack(f"!{glen // 2}H", edata[2 : 2 + glen])
                        if g not in GREASE_VALUES
                    ]
            elif etype == 0x000B and len(edata) >= 1:
                flen = edata[0]
                if 1 + flen <= len(edata):
                    ec_formats = list(edata[1 : 1 + flen])

    ja3_str = ",".join(
        [
            str(client_ver),
            "-".join(str(c) for c in ciphers),
            "-".join(str(e) for e in ext_ids),
            "-".join(str(g) for g in curves),
            "-".join(str(f) for f in ec_formats),
        ]
    )
    ja3_hash = hashlib.md5(ja3_str.encode("ascii")).hexdigest()
    return {
        "tls_version": f"0x{client_ver:04x}",
        "sni": sni or "(no SNI)",
        "cipher_count": len(ciphers),
        "ja3_hash": ja3_hash,
        "ja3_string": ja3_str,
    }


def _parse_http_message(payload: bytes) -> dict[str, Any] | None:
    """Parse HTTP/1.x request or response headers cleanly for defensive session inspection."""
    if not payload.startswith((b"GET ", b"POST ", b"PUT ", b"DELETE ", b"HEAD ", b"OPTIONS ", b"PATCH ", b"HTTP/")):
        return None
    head_raw = payload.split(b"\r\n\r\n", 1)[0]
    lines = head_raw.decode("iso-8859-1", errors="replace").splitlines()
    if not lines:
        return None
    first = lines[0]
    headers: dict[str, str] = {}
    for ln in lines[1:20]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip()] = v.strip()
    is_resp = first.startswith("HTTP/")
    parts = first.split(" ", 2)
    return {
        "kind": "response" if is_resp else "request",
        "first_line": first[:120],
        "method_or_status": parts[1] if is_resp and len(parts) > 1 else parts[0],
        "uri_or_reason": parts[2] if is_resp and len(parts) > 2 else (parts[1] if len(parts) > 1 else ""),
        "host": headers.get("Host", ""),
        "user_agent": headers.get("User-Agent", ""),
        "content_type": headers.get("Content-Type", ""),
        "headers": headers,
    }


def craft_packet_frame(
    *,
    protocol: str = "TCP",  # TCP | UDP | ICMP | DNS | HTTP | TLS
    src_ip: str = "192.168.1.50",
    dst_ip: str = "198.51.100.42",
    src_port: int = 51420,
    dst_port: int = 443,
    ttl: int = 64,
    tcp_flags: str = "PA",
    seq: int = 1000,
    ack: int = 1,
    payload_text: str = "",
    payload_hex: str = "",
    dns_query: str = "",
    src_mac: str = "02:42:ac:11:00:02",
    dst_mac: str = "02:42:ac:11:00:01",
    ip_id: int = 0x4242,
) -> dict[str, Any]:
    """Craft a complete Ethernet + IPv4 + L4 packet with real RFC-1071 checksums."""
    proto_upper = protocol.upper()
    s_ip = socket.inet_aton(src_ip)
    d_ip = socket.inet_aton(dst_ip)

    if payload_hex.strip():
        payload = bytes.fromhex("".join(payload_hex.split()))
    elif proto_upper == "DNS":
        qname = dns_query.strip() or "beacon-check.darkrelay.example"
        payload = _encode_dns_query(qname, qtype=16, txid=ip_id)
        dst_port = dst_port or 53
    elif proto_upper == "TLS":
        sni = (dns_query or payload_text).strip() or "api.example.com"
        payload = _build_tls_client_hello(sni)
        dst_port = dst_port or 443
    elif proto_upper == "HTTP":
        payload = (
            payload_text.encode("utf-8")
            if payload_text
            else f"GET /api/v2/beacon HTTP/1.1\r\nHost: {dst_ip}\r\nUser-Agent: PocketDFIR-Lab/2.0\r\n\r\n".encode("ascii")
        )
        dst_port = dst_port or 80
    else:
        payload = payload_text.encode("utf-8") if payload_text else b""

    if proto_upper in ("TCP", "HTTP", "TLS"):
        ip_proto = 6
        flag_map = {"F": 0x01, "S": 0x02, "R": 0x04, "P": 0x08, "A": 0x10, "U": 0x20}
        f_byte = 0
        for ch in tcp_flags.upper():
            f_byte |= flag_map.get(ch, 0)
        tcp_hdr_zero = struct.pack(
            "!HHIIBBHHH",
            src_port & 0xFFFF, dst_port & 0xFFFF, seq & 0xFFFFFFFF, ack & 0xFFFFFFFF,
            (5 << 4), f_byte, 65535, 0, 0,
        )
        pseudo = struct.pack("!4s4sBBH", s_ip, d_ip, 0, ip_proto, len(tcp_hdr_zero) + len(payload))
        csum = _rfc1071_checksum(pseudo + tcp_hdr_zero + payload)
        l4 = struct.pack(
            "!HHIIBBHHH",
            src_port & 0xFFFF, dst_port & 0xFFFF, seq & 0xFFFFFFFF, ack & 0xFFFFFFFF,
            (5 << 4), f_byte, 65535, csum, 0,
        ) + payload
    elif proto_upper in ("UDP", "DNS"):
        ip_proto = 17
        udp_len = 8 + len(payload)
        udp_zero = struct.pack("!HHHH", src_port & 0xFFFF, dst_port & 0xFFFF, udp_len, 0)
        pseudo = struct.pack("!4s4sBBH", s_ip, d_ip, 0, ip_proto, udp_len)
        csum = _rfc1071_checksum(pseudo + udp_zero + payload) or 0xFFFF
        l4 = struct.pack("!HHHH", src_port & 0xFFFF, dst_port & 0xFFFF, udp_len, csum) + payload
    elif proto_upper == "ICMP":
        ip_proto = 1
        icmp_zero = struct.pack("!BBHHH", 8, 0, 0, ip_id & 0xFFFF, seq & 0xFFFF) + (payload or b"DFIR_PING_PAYLOAD")
        csum = _rfc1071_checksum(icmp_zero)
        l4 = struct.pack("!BBHHH", 8, 0, csum, ip_id & 0xFFFF, seq & 0xFFFF) + (payload or b"DFIR_PING_PAYLOAD")
    else:
        raise ValueError(f"Unsupported protocol: {protocol}")

    total_len = 20 + len(l4)
    ip_hdr_zero = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total_len, ip_id & 0xFFFF, 0x4000, ttl & 0xFF, ip_proto, 0, s_ip, d_ip)
    ip_csum = _rfc1071_checksum(ip_hdr_zero)
    ip_hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total_len, ip_id & 0xFFFF, 0x4000, ttl & 0xFF, ip_proto, ip_csum, s_ip, d_ip)

    eth_hdr = _parse_mac(dst_mac) + _parse_mac(src_mac) + struct.pack("!H", 0x0800)
    frame = eth_hdr + ip_hdr + l4
    return {
        "protocol": proto_upper,
        "length": len(frame),
        "ip_checksum": f"0x{ip_csum:04x}",
        "src": f"{src_ip}:{src_port}" if proto_upper != "ICMP" else src_ip,
        "dst": f"{dst_ip}:{dst_port}" if proto_upper != "ICMP" else dst_ip,
        "frame_bytes": frame,
        "frame_hex": frame.hex(),
    }


def write_pcap(packets: list[tuple[float, bytes]], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    global_hdr = struct.pack("<IHHiIII", PCAP_GLOBAL_HDR_MAGIC, 2, 4, 0, 0, 65535, LINKTYPE_ETHERNET)
    chunks = [global_hdr]
    for ts, frame in packets:
        sec = int(ts)
        usec = int((ts - sec) * 1_000_000)
        chunks.append(struct.pack("<IIII", sec, usec, len(frame), len(frame)))
        chunks.append(frame)
    out_path.write_bytes(b"".join(chunks))
    return out_path


def _parse_dns_qname(dns_payload: bytes) -> str | None:
    if len(dns_payload) < 17:
        return None
    pos = 12
    labels = []
    while pos < len(dns_payload):
        ln = dns_payload[pos]
        if ln == 0:
            break
        if ln > 63 or pos + 1 + ln > len(dns_payload):
            return None
        labels.append(dns_payload[pos + 1 : pos + 1 + ln].decode("ascii", errors="replace"))
        pos += 1 + ln
    return ".".join(labels) if labels else None


def _shannon_entropy_str(s: str) -> float:
    if not s:
        return 0.0
    arr = np.frombuffer(s.encode("utf-8", "ignore"), dtype=np.uint8)
    hist = np.bincount(arr, minlength=256).astype(np.float64)
    p = hist[hist > 0] / len(arr)
    return round(float(-np.sum(p * np.log2(p))), 3)


def analyze_pcap(pcap_path: str | Path) -> dict[str, Any]:
    """Parse libpcap capture: TCP stream reassembly, TLS SNI/JA3, HTTP sessions, flow summary, beacons & DNS tunnels."""
    path = Path(pcap_path)
    t0 = time.perf_counter()
    raw = path.read_bytes()
    if len(raw) < 24:
        raise ValueError("File too small to be a valid .pcap")

    magic_le = struct.unpack("<I", raw[:4])[0]
    magic_be = struct.unpack(">I", raw[:4])[0]
    if magic_le in (0xA1B2C3D4, 0xA1B23C4D):
        endian = "<"
    elif magic_be in (0xA1B2C3D4, 0xA1B23C4D):
        endian = ">"
    else:
        raise ValueError("Unsupported capture magic (expected classic libpcap .pcap)")

    _, vmaj, vmin, _, _, snaplen, linktype = struct.unpack(f"{endian}IHHiIII", raw[:24])
    pos = 24
    parsed_packets: list[dict[str, Any]] = []
    flows: dict[tuple[str, str, int, str], dict[str, Any]] = {}
    tcp_streams: dict[tuple[str, str], list[tuple[float, int, str, bytes]]] = {}
    tls_sessions: list[dict[str, Any]] = []
    http_messages: list[dict[str, Any]] = []
    dns_alerts: list[dict[str, Any]] = []
    proto_counts: dict[str, int] = {}

    idx = 0
    while pos + 16 <= len(raw):
        sec, usec, incl_len, orig_len = struct.unpack(f"{endian}IIII", raw[pos : pos + 16])
        pos += 16
        if pos + incl_len > len(raw):
            break
        frame = raw[pos : pos + incl_len]
        pos += incl_len
        idx += 1
        ts = sec + usec / 1_000_000.0

        ip_off = 14 if linktype == 1 else (0 if linktype == 101 else -1)
        if ip_off == -1 or len(frame) < ip_off + 20:
            continue
        if linktype == 1 and struct.unpack("!H", frame[12:14])[0] != 0x0800:
            continue

        ihl = (frame[ip_off] & 0x0F) * 4
        ttl = frame[ip_off + 8]
        ip_proto = frame[ip_off + 9]
        src_ip = socket.inet_ntoa(frame[ip_off + 12 : ip_off + 16])
        dst_ip = socket.inet_ntoa(frame[ip_off + 16 : ip_off + 20])
        l4 = frame[ip_off + ihl :]

        proto_name = {1: "ICMP", 6: "TCP", 17: "UDP"}.get(ip_proto, f"IP/{ip_proto}")
        src_p = dst_p = 0
        summary = ""
        payload = b""

        if ip_proto == 6 and len(l4) >= 20:
            src_p, dst_p, seq, ack, doff_b, flags = struct.unpack("!HHIIBB", l4[:14])
            thl = (doff_b >> 4) * 4
            payload = l4[thl:]
            flag_str = "".join(ch for bit, ch in [(1, "F"), (2, "S"), (4, "R"), (8, "P"), (16, "A"), (32, "U")] if flags & bit)

            if payload:
                ep_a, ep_b = f"{src_ip}:{src_p}", f"{dst_ip}:{dst_p}"
                skey = (ep_a, ep_b) if ep_a <= ep_b else (ep_b, ep_a)
                tcp_streams.setdefault(skey, []).append((ts, seq, f"{ep_a} -> {ep_b}", payload))

            tls_info = _parse_tls_client_hello(payload)
            http_info = _parse_http_message(payload) if not tls_info else None
            if tls_info:
                proto_name = "TLS"
                summary = f"ClientHello SNI={tls_info['sni']} JA3={tls_info['ja3_hash']}"
                tls_sessions.append({"packet": idx, "src": f"{src_ip}:{src_p}", "dst": f"{dst_ip}:{dst_p}", **tls_info})
            elif http_info:
                proto_name = "HTTP"
                summary = http_info["first_line"]
                http_messages.append({"packet": idx, "src": f"{src_ip}:{src_p}", "dst": f"{dst_ip}:{dst_p}", **http_info})
            else:
                summary = f"flags=[{flag_str}] seq={seq} len={len(payload)}"
        elif ip_proto == 17 and len(l4) >= 8:
            src_p, dst_p, _, _ = struct.unpack("!HHHH", l4[:8])
            payload = l4[8:]
            if dst_p == 53 or src_p == 53:
                proto_name = "DNS"
                qname = _parse_dns_qname(payload)
                summary = f"DNS query: {qname}" if qname else f"DNS len={len(payload)}"
                if qname:
                    left_label = qname.split(".")[0]
                    ent = _shannon_entropy_str(left_label)
                    if len(left_label) >= 20 and ent >= 3.7:
                        dns_alerts.append(
                            {
                                "packet": idx,
                                "src_ip": src_ip,
                                "dst_ip": dst_ip,
                                "query": qname,
                                "subdomain_len": len(left_label),
                                "shannon_entropy": ent,
                                "classification": "Suspected DNS Tunneling / Exfiltration",
                            }
                        )
            else:
                summary = f"len={len(payload)}"
        elif ip_proto == 1 and len(l4) >= 8:
            itype, icode = l4[0], l4[1]
            payload = l4[8:]
            summary = f"type={itype} code={icode} len={len(payload)}"

        proto_counts[proto_name] = proto_counts.get(proto_name, 0) + 1
        fkey = (src_ip, dst_ip, dst_p, proto_name)
        if fkey not in flows:
            flows[fkey] = {"times": [], "bytes": 0}
        flows[fkey]["times"].append(ts)
        flows[fkey]["bytes"] += incl_len

        if len(parsed_packets) < 120:
            parsed_packets.append(
                {
                    "no": idx,
                    "timestamp": round(ts, 4),
                    "src": f"{src_ip}:{src_p}" if src_p else src_ip,
                    "dst": f"{dst_ip}:{dst_p}" if dst_p else dst_ip,
                    "protocol": proto_name,
                    "ttl": ttl,
                    "length": incl_len,
                    "summary": summary,
                    "payload_preview": payload[:48].decode("ascii", "replace") if payload else "",
                }
            )

    # Flow summary & C2 beacon detector
    flow_summary: list[dict[str, Any]] = []
    beacon_alerts: list[dict[str, Any]] = []
    for (sip, dip, dport, pname), fdata in flows.items():
        times = fdata["times"]
        ts_arr = np.sort(np.array(times, dtype=np.float64))
        dur = float(ts_arr[-1] - ts_arr[0]) if len(ts_arr) > 1 else 0.0
        flow_summary.append(
            {
                "src_ip": sip,
                "dst_ip": dip,
                "dst_port": dport,
                "protocol": pname,
                "packets": len(times),
                "total_bytes": fdata["bytes"],
                "duration_sec": round(dur, 2),
                "avg_pkt_bytes": round(fdata["bytes"] / max(len(times), 1), 1),
            }
        )
        if len(times) >= 5:
            deltas = np.diff(ts_arr)
            mean_dt = float(np.mean(deltas))
            std_dt = float(np.std(deltas))
            cv = std_dt / max(mean_dt, 1e-6)
            if mean_dt >= 0.5 and cv <= 0.25:
                beacon_alerts.append(
                    {
                        "flow": f"{sip} -> {dip}:{dport} ({pname})",
                        "packet_count": len(times),
                        "interval_sec": round(mean_dt, 2),
                        "jitter_cv": round(cv, 4),
                        "confidence": "HIGH" if cv <= 0.12 else "MEDIUM",
                        "classification": f"Periodic C2 Beaconing (~{mean_dt:.1f}s cadence)",
                    }
                )
    flow_summary.sort(key=lambda f: f["total_bytes"], reverse=True)

    # Reassemble TCP streams cleanly (up to 25 streams)
    reassembled_streams: list[dict[str, Any]] = []
    for (ep_a, ep_b), segs in list(tcp_streams.items())[:25]:
        segs.sort(key=lambda x: (x[0], x[1]))
        merged = b"".join(s[3] for s in segs)
        printable = "".join(chr(b) if (32 <= b <= 126 or b in (9, 10, 13)) else "." for b in merged[:1024])
        reassembled_streams.append(
            {
                "stream": f"{ep_a} <-> {ep_b}",
                "segments": len(segs),
                "total_payload_bytes": len(merged),
                "ascii_preview": printable,
                "hex_preview": merged[:128].hex(),
            }
        )

    return {
        "file": str(path),
        "filename": path.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
        "pcap_version": f"{vmaj}.{vmin}",
        "total_packets": idx,
        "protocol_counts": proto_counts,
        "flow_summary": flow_summary[:40],
        "tls_sessions": tls_sessions[:40],
        "http_messages": http_messages[:40],
        "tcp_streams": reassembled_streams,
        "beacon_alerts": beacon_alerts,
        "dns_tunnel_alerts": dns_alerts[:40],
        "packets": parsed_packets,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def generate_crafted_scenario_pcap(scenario: str = "beacon_and_dns_tunnel") -> dict[str, Any]:
    """Generate a rich crafted DFIR PCAP capture (TLS SNI/JA3 + HTTP C2 beacons + DNS tunneling + TCP stream)."""
    rng = np.random.default_rng(42)
    base_ts = time.time() - 600.0
    pkts: list[tuple[float, bytes]] = []

    # 1. TLS ClientHello handshakes (with realistic SNI + JA3!)
    for i, sni in enumerate(["cdn.googleapis.com", "sync-relay.darkrelay.example", "telemetry.motorola.com"]):
        f = craft_packet_frame(
            protocol="TLS",
            src_ip="192.168.1.50",
            dst_ip="142.250.190.78" if i != 1 else "198.51.100.42",
            src_port=49200 + i,
            dst_port=443,
            tcp_flags="PA",
            dns_query=sni,
            ip_id=100 + i,
        )
        pkts.append((base_ts + i * 22.0, f["frame_bytes"]))

    # 2. Multi-segment TCP/HTTP conversation (for TCP Stream Reassembly + HTTP inspection)
    stream_port = 54321
    req = craft_packet_frame(
        protocol="HTTP",
        src_ip="192.168.1.50",
        dst_ip="198.51.100.42",
        src_port=stream_port,
        dst_port=8080,
        seq=1000,
        tcp_flags="PA",
        payload_text="GET /status?node=edge50 HTTP/1.1\r\nHost: 198.51.100.42:8080\r\nUser-Agent: PocketDFIR-Lab/2.0\r\n\r\n",
        ip_id=150,
    )
    resp = craft_packet_frame(
        protocol="HTTP",
        src_ip="198.51.100.42",
        dst_ip="192.168.1.50",
        src_port=8080,
        dst_port=stream_port,
        seq=5000,
        tcp_flags="PA",
        payload_text="HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{\"status\":\"ok\",\"cadence_sec\":15}",
        ip_id=151,
    )
    pkts.append((base_ts + 5.0, req["frame_bytes"]))
    pkts.append((base_ts + 5.2, resp["frame_bytes"]))

    # 3. Periodic C2 HTTP Beacon every ~15.0s (+/- 0.5s jitter)
    for i in range(10):
        f = craft_packet_frame(
            protocol="HTTP",
            src_ip="192.168.1.50",
            dst_ip="198.51.100.42",
            src_port=55200 + i,
            dst_port=8443,
            tcp_flags="PA",
            payload_text=f"POST /api/v2/beacon HTTP/1.1\r\nHost: 198.51.100.42\r\nUser-Agent: SyncAgent/1.2\r\n\r\nseq={i}",
            ip_id=200 + i,
        )
        pkts.append((base_ts + 10.0 + i * 15.0 + float(rng.uniform(-0.5, 0.5)), f["frame_bytes"]))

    # 4. High-entropy DNS Tunneling queries
    if scenario == "beacon_and_dns_tunnel":
        alphabet = list("abcdefghijklmnopqrstuvwxyz0123456789")
        for i in range(5):
            chunk = "".join(rng.choice(alphabet, size=36))
            f = craft_packet_frame(
                protocol="DNS",
                src_ip="192.168.1.50",
                dst_ip="8.8.8.8",
                src_port=53000 + i,
                dst_port=53,
                dns_query=f"{chunk}.exfil.darkrelay.example",
                ip_id=300 + i,
            )
            pkts.append((base_ts + 25.0 + i * 9.0, f["frame_bytes"]))

    pkts.sort(key=lambda x: x[0])
    ts = int(time.time() * 1000) % 1_000_000
    dest = DERIVED_DIR / f"crafted_{scenario}_{ts}.pcap"
    write_pcap(pkts, dest)
    report = analyze_pcap(dest)
    return {
        "derived_file": str(dest),
        "derived_filename": dest.name,
        "download_url": f"/api/editor/download/{dest.name}",
        "analysis": report,
    }


def anonymize_pcap(source_path: str | Path, replace_src_ip: str = "10.0.0.10", replace_dst_ip: str = "10.0.0.20") -> dict[str, Any]:
    """Non-destructively rewrite IPv4 addresses inside a PCAP & recalculate IPv4 checksums."""
    src = _resolve_allowed_path(source_path)
    raw = bytearray(src.read_bytes())
    src_sha = hashlib.sha256(raw).hexdigest()
    if len(raw) < 24:
        raise ValueError("Invalid PCAP")

    magic_le = struct.unpack("<I", raw[:4])[0]
    endian = "<" if magic_le in (0xA1B2C3D4, 0xA1B23C4D) else ">"
    _, _, _, _, _, _, linktype = struct.unpack(f"{endian}IHHiIII", raw[:24])
    new_s = socket.inet_aton(replace_src_ip)
    new_d = socket.inet_aton(replace_dst_ip)

    pos = 24
    rewritten = 0
    while pos + 16 <= len(raw):
        _, _, incl_len, _ = struct.unpack(f"{endian}IIII", raw[pos : pos + 16])
        pos += 16
        if pos + incl_len > len(raw):
            break
        ip_off = pos + (14 if linktype == 1 else 0)
        if incl_len >= (34 if linktype == 1 else 20):
            if linktype != 1 or struct.unpack("!H", raw[pos + 12 : pos + 14])[0] == 0x0800:
                ihl = (raw[ip_off] & 0x0F) * 4
                raw[ip_off + 12 : ip_off + 16] = new_s
                raw[ip_off + 16 : ip_off + 20] = new_d
                raw[ip_off + 10 : ip_off + 12] = b"\x00\x00"
                csum = _rfc1071_checksum(bytes(raw[ip_off : ip_off + ihl]))
                raw[ip_off + 10 : ip_off + 12] = struct.pack("!H", csum)
                rewritten += 1
        pos += incl_len

    ts = int(time.time() * 1000) % 1_000_000
    dest = DERIVED_DIR / f"{src.stem}_anon_{ts}.pcap"
    dest.write_bytes(raw)
    dest_sha = hashlib.sha256(raw).hexdigest()
    audit = record_audit_entry(
        action="pcap_anonymize",
        source_path=src,
        source_sha256=src_sha,
        derived_path=dest,
        derived_sha256=dest_sha,
        details={"packets_rewritten": rewritten, "new_src_ip": replace_src_ip, "new_dst_ip": replace_dst_ip},
    )
    return {
        "derived_file": str(dest),
        "derived_filename": dest.name,
        "download_url": f"/api/editor/download/{dest.name}",
        "packets_rewritten": rewritten,
        "audit": audit,
        "analysis": analyze_pcap(dest),
    }
