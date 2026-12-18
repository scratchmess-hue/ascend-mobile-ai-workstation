"""Offline YARA-Style Rule Scanner, Forensic Evidence Diff Comparator, Interactive Terminal (altsh) & Playbook."""

from __future__ import annotations

import hashlib
import re
import shlex
import time
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from dfir_studio.binary_inspector import generate_sample_binary, inspect_binary
from dfir_studio.copilot import correlate_case_iocs, list_workspace_vault, run_hybrid_copilot
from dfir_studio.crypto_decoder import inspect_jwt, run_decoder_transform
from dfir_studio.editor import CASES_ROOT, DERIVED_DIR, _resolve_allowed_path, read_hex_slice
from dfir_studio.gpu_engine import get_gpu_engine
from dfir_studio.pcap_lab import generate_crafted_scenario_pcap
from dfir_studio.radio_5g import decode_nr_arfcn, inspect_esim_profile, read_live_radio_state, simulate_5g_nr_phy
from dfir_studio.sample_case import DEFAULT_CASE_DIR
from dfir_studio.telemetry import snapshot_telemetry


BUILTIN_YARA_RULES: list[dict[str, Any]] = [
    {"id": "DFIR_LSB_STEGO_MARKER", "severity": "critical", "category": "Steganography", "regex": rb"STEGO:[A-Za-z0-9_=\-.:/]{3,}", "desc": "Embedded STEGO payload signature"},
    {"id": "ANDROID_SUSPICIOUS_API", "severity": "high", "category": "Mobile Triage", "regex": rb"(?:DexClassLoader|Runtime\.getRuntime|AccessibilityService|DevicePolicyManager)", "desc": "Dynamic loader or privileged Android API reference"},
    {"id": "EMBEDDED_PRIVATE_KEY", "severity": "critical", "category": "Credentials", "regex": rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", "desc": "Unencrypted PEM private key material"},
    {"id": "EMBEDDED_X509_CERT", "severity": "info", "category": "Crypto", "regex": rb"-----BEGIN CERTIFICATE-----", "desc": "X.509 PEM certificate block"},
    {"id": "JWT_BEARER_TOKEN", "severity": "medium", "category": "Credentials", "regex": rb"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*", "desc": "JSON Web Token artifact"},
    {"id": "EXEC_ELF_BINARY", "severity": "info", "category": "Binary", "regex": rb"\x7fELF[\x01\x02][\x01\x02]", "desc": "Embedded ELF executable or shared library"},
    {"id": "EXEC_PE_BINARY", "severity": "info", "category": "Binary", "regex": rb"MZ.{32,256}?PE\x00\x00", "desc": "Embedded Windows PE/COFF binary"},
    {"id": "EXEC_MACHO_64", "severity": "info", "category": "Binary", "regex": rb"(?:\xcf\xfa\xed\xfe|\xfe\xed\xfa\xcf)", "desc": "Embedded 64-bit Mach-O executable"},
    {"id": "ANDROID_DEX_BYTECODE", "severity": "info", "category": "Mobile Triage", "regex": rb"dex\n0[34][0-9]\x00", "desc": "Android Dalvik DEX bytecode header"},
    {"id": "SQLITE3_HEADER", "severity": "info", "category": "Database", "regex": rb"SQLite format 3\x00", "desc": "SQLite 3 database header"},
    {"id": "ESIM_LPA_STRING", "severity": "medium", "category": "5G / eSIM", "regex": rb"LPA:1\$[A-Za-z0-9._-]+\$[A-Za-z0-9._-]*", "desc": "GSMA SGP.22 eSIM LPA activation code"},
    {"id": "RAW_IP_HTTP_ENDPOINT", "severity": "high", "category": "Network IOC", "regex": rb"https?://\d{1,3}(?:\.\d{1,3}){3}[:/][^\s\"'<>]{0,80}", "desc": "Hardcoded raw-IP HTTP/HTTPS endpoint"},
    {"id": "HARDCODED_SECRET_HINT", "severity": "high", "category": "Credentials", "regex": rb"(?i)(?:password|passwd|api[_-]?key|secret[_-]?key|vault[_-]?offset)\s*[:=]\s*[^\s\"'&;]{3,64}", "desc": "Possible hardcoded secret, credential, or vault pointer"},
    {"id": "PDF_ACTIVE_ACTION", "severity": "medium", "category": "Document", "regex": rb"(?:/JavaScript|/OpenAction|/Launch|/EmbeddedFile)", "desc": "Active script or embedded object in PDF"},
    {"id": "DELETED_SQL_MARKER", "severity": "high", "category": "Forensics", "regex": rb"DELETED_[A-Z0-9_]{3,}", "desc": "Forensic deleted-record test/artifact indicator"},
]


def _shannon_entropy(blob: bytes) -> float:
    if not blob:
        return 0.0
    arr = np.frombuffer(blob, dtype=np.uint8)
    counts = np.bincount(arr, minlength=256).astype(np.float64)
    probs = counts[counts > 0] / len(arr)
    return round(float(-np.sum(probs * np.log2(probs))), 3)


def scan_yara_rules(file_path: str | Path, custom_pattern: str = "") -> dict[str, Any]:
    """Scan any evidence file against built-in DFIR YARA-style rules plus an optional custom string/hex/regex rule."""
    src = _resolve_allowed_path(file_path)
    t0 = time.perf_counter()
    data = src.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()

    rules = list(BUILTIN_YARA_RULES)
    custom = custom_pattern.strip()
    if custom:
        if custom.lower().startswith("hex:"):
            hx = bytes.fromhex("".join(custom[4:].split()))
            pat = re.compile(re.escape(hx))
        elif custom.lower().startswith("re:"):
            pat = re.compile(custom[3:].encode("utf-8"), re.IGNORECASE)
        else:
            pat = re.compile(re.escape(custom.encode("utf-8")), re.IGNORECASE)
        rules.insert(0, {"id": "CUSTOM_USER_RULE", "severity": "critical", "category": "Custom Rule", "regex": pat, "desc": f"User pattern: {custom}"})

    hits: list[dict[str, Any]] = []
    for r in rules:
        compiled = r["regex"] if isinstance(r["regex"], re.Pattern) else re.compile(r["regex"], re.DOTALL)
        matches = list(compiled.finditer(data))
        if matches:
            sample_offsets = [hex(m.start()) for m in matches[:8]]
            preview = matches[0].group(0)[:80].decode("utf-8", errors="replace")
            hits.append(
                {
                    "rule": r["id"],
                    "severity": r["severity"],
                    "category": r["category"],
                    "description": r["desc"],
                    "count": len(matches),
                    "offsets": sample_offsets,
                    "preview": preview,
                }
            )

    # Adreno 710 GPU entropy rule
    eng = get_gpu_engine()
    if len(data) >= 4096:
        gres = eng.compute_block_entropy(data)
        max_h = round(float(np.max(gres["metrics"][:, 0])), 3) if len(gres["metrics"]) else _shannon_entropy(data)
        high_blocks = int(np.sum(gres["metrics"][:, 0] >= 7.75)) if len(gres["metrics"]) else 0
        gpu_backend = gres["backend"]
    else:
        max_h = _shannon_entropy(data)
        high_blocks = 1 if max_h >= 7.75 else 0
        gpu_backend = "CPU (<4KB)"

    if high_blocks > 0:
        hits.append(
            {
                "rule": "HIGH_ENTROPY_PACKED_REGION",
                "severity": "high",
                "category": "Adreno GPU Entropy",
                "description": f"{high_blocks} block(s) >= 7.75 Shannon entropy (max H={max_h})",
                "count": high_blocks,
                "offsets": ["GPU_BLOCK_SCAN"],
                "preview": f"max_entropy={max_h} ({gpu_backend})",
            }
        )

    return {
        "file": str(src),
        "filename": src.name,
        "size_bytes": len(data),
        "sha256": sha256,
        "rules_evaluated": len(rules) + 1,
        "matched_rules": len(hits),
        "hits": hits,
        "max_block_entropy": max_h,
        "gpu_backend": gpu_backend,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def diff_evidence_files(file_a: str | Path, file_b: str | Path) -> dict[str, Any]:
    """Forensic side-by-side hash, size, entropy, and byte-level diff comparator."""
    pa = _resolve_allowed_path(file_a)
    pb = _resolve_allowed_path(file_b)
    t0 = time.perf_counter()
    ba = pa.read_bytes()
    bb = pb.read_bytes()

    sha_a, sha_b = hashlib.sha256(ba).hexdigest(), hashlib.sha256(bb).hexdigest()
    ent_a, ent_b = _shannon_entropy(ba), _shannon_entropy(bb)
    min_len = min(len(ba), len(bb))
    max_len = max(len(ba), len(bb), 1)

    arr_a = np.frombuffer(ba[:min_len], dtype=np.uint8)
    arr_b = np.frombuffer(bb[:min_len], dtype=np.uint8)
    diff_idx = np.nonzero(arr_a != arr_b)[0]
    diff_bytes = int(len(diff_idx)) + abs(len(ba) - len(bb))
    similarity_pct = round((1.0 - diff_bytes / max_len) * 100.0, 2)

    # Group first 20 distinct diff regions (16-byte windows)
    windows: list[dict[str, Any]] = []
    seen_win: set[int] = set()
    for idx in diff_idx[:2000]:
        win = (int(idx) // 16) * 16
        if win in seen_win:
            continue
        seen_win.add(win)
        sa = ba[win : win + 16]
        sb = bb[win : win + 16]
        windows.append(
            {
                "offset": hex(win),
                "a_hex": " ".join(f"{x:02x}" for x in sa),
                "b_hex": " ".join(f"{x:02x}" for x in sb),
                "a_ascii": "".join(chr(x) if 32 <= x <= 126 else "." for x in sa),
                "b_ascii": "".join(chr(x) if 32 <= x <= 126 else "." for x in sb),
            }
        )
        if len(windows) >= 20:
            break

    return {
        "identical": sha_a == sha_b,
        "similarity_pct": similarity_pct,
        "bytes_different": diff_bytes,
        "size_delta_bytes": len(bb) - len(ba),
        "entropy_delta": round(ent_b - ent_a, 3),
        "file_a": {"filename": pa.name, "path": str(pa), "size_bytes": len(ba), "sha256": sha_a, "entropy": ent_a},
        "file_b": {"filename": pb.name, "path": str(pb), "size_bytes": len(bb), "sha256": sha_b, "entropy": ent_b},
        "diff_windows": windows,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _find_vault_file(token: str, state: dict[str, Any]) -> Path:
    """Resolve a filename or path inside cases/ for terminal convenience."""
    p = Path(token)
    if p.is_absolute():
        return _resolve_allowed_path(p)
    for base in (DEFAULT_CASE_DIR, DEFAULT_CASE_DIR / "carved", CASES_ROOT / "uploads", DERIVED_DIR, CASES_ROOT):
        cand = base / token
        if cand.exists() and cand.is_file():
            return _resolve_allowed_path(cand)
    # Fallback to active file aliases
    aliases = state.get("active_files", {})
    if token in aliases and aliases[token]:
        return _resolve_allowed_path(aliases[token])
    raise FileNotFoundError(f"File '{token}' not found in cases/ vault (try 'ls' to list files).")


def execute_studio_terminal(
    command: str,
    state: dict[str, Any],
    *,
    run_demo_cb: Any = None,
) -> dict[str, Any]:
    """Sandboxed, Play-Store-compliant interactive DFIR & Engineering Shell (altsh)."""
    t0 = time.perf_counter()
    raw = command.strip()
    if not raw:
        return {"output": "", "exit_code": 0, "clear": False, "elapsed_ms": 0.0}

    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        return {"output": f"altsh: parse error: {exc}", "exit_code": 2, "clear": False, "elapsed_ms": 0.1}

    cmd = tokens[0].lower()
    args = tokens[1:]
    state_updates: dict[str, Any] = {}

    try:
        if cmd in ("clear", "cls"):
            return {"output": "", "exit_code": 0, "clear": True, "elapsed_ms": 0.1}

        if cmd in ("help", "?"):
            out = (
                "ALT Gemini Shell (altsh) — Offline DFIR, Binary, 5G/eSIM & Crypto CLI\n"
                "  sysinfo / uname / free   Hardware, Adreno 710 GPU, RAM & thermal telemetry\n"
                "  demo                     Run full GPU Carver + Stego + SQLite + APK demo\n"
                "  ls [demo|carved|derived] List files in the workspace evidence vault\n"
                "  hex <offset> [file]      Inspect 128 bytes at hex/dec offset\n"
                "  hash <file|text>         Compute SHA-256, SHA-512, BLAKE2b, MD5, CRC32\n"
                "  strings <file> [filter]  Extract printable ASCII strings & IOCs\n"
                "  bininfo <elf|pe|macho|f> Static ELF/PE/Mach-O/DEX inspection + Imphash\n"
                "  yara [file] [pattern]    Scan file with built-in + custom YARA rules\n"
                "  diff <fileA> <fileB>     Forensic byte, hash & entropy diff comparator\n"
                "  pcap                     Generate & analyze C2 beacon + DNS tunnel + JA3\n"
                "  arfcn <n>                Decode 3GPP TS 38.104 5G NR-ARFCN & band\n"
                "  esim <LPA_or_EID>        Validate GSMA SGP.22 eSIM LPA / 32-digit EID\n"
                "  nrsim [mod] [snr_db]     Simulate 3GPP 5G NR OFDM+QAM PHY slot\n"
                "  b64d / b64e / jwt <val>  Inline defensive decoders & JWT inspector\n"
                "  correlate                Run cross-artifact IOC correlation report\n"
                "  ai <prompt>              Ask Hybrid Offline AI Copilot\n"
                "  clear                    Clear terminal screen"
            )
            return {"output": out, "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd in ("sysinfo", "uname", "free", "hw"):
            g = get_gpu_engine().info
            tel = snapshot_telemetry()
            rd = read_live_radio_state()
            cl = tel.get("cpu_clusters", {})
            mem = tel.get("memory", {})
            th = tel.get("thermals", {})
            out = (
                f"ALT Gemini Engine v3.5 | Android aarch64\n"
                f"GPU      : {g.get('renderer')} ({g.get('version')})\n"
                f"CPU      : A78 big {cl.get('big_avg_mhz')} MHz | A55 LITTLE {cl.get('little_avg_mhz')} MHz\n"
                f"Memory   : {mem.get('ram_available_gb')}/{mem.get('ram_total_gb')} GB RAM free\n"
                f"Thermals : {th.get('cpu_max_c')} C ({th.get('total_sensors')} sensors)\n"
                f"Radio    : Slot0={rd['slots'][0]['generation']} ({rd['slots'][0]['operator']}) | Baseband={rd['baseband']}"
            )
            return {"output": out, "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "demo" and run_demo_cb is not None:
            res = run_demo_cb(cpu_compare=False)
            state_updates["demo"] = res
            corr = correlate_case_iocs(state, read_live_radio_state())
            state_updates["correlation"] = corr
            out = (
                f"[OK] Full DFIR Demo complete:\n"
                f"  Carved     : {res['carve']['carving']['total_carved']} files (GPU {res['carve']['gpu_entropy']['throughput_mb_s']} MB/s)\n"
                f"  Image Stego: {res['image']['steganography'].get('extracted_lsb_payload')}\n"
                f"  SQLite     : {res['sqlite']['recovered_deleted_count']} deleted/WAL records\n"
                f"  APK Triage : risk {res['apk']['risk_score']}/100\n"
                f"  Case Risk  : {corr['case_risk_score']}/100 ({len(corr['correlated_links'])} cross-module IOC links)"
            )
            return {"output": out, "exit_code": 0, "clear": False, "state_updates": state_updates, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd in ("ls", "vault"):
            v = list_workspace_vault(state)
            flt = args[0].lower() if args else ""
            rows = [f for f in v["files"] if not flt or flt in f["category"].lower() or flt in f["filename"].lower()]
            lines = [f"{'CATEGORY':10} {'SIZE_KB':>9}  FILENAME"]
            for f in rows[:35]:
                lines.append(f"{f['category']:10} {f['size_kb']:9.2f}  {f['filename']}")
            return {"output": "\n".join(lines), "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "hex":
            off = int(args[0], 0) if args else 0
            target = _find_vault_file(args[1], state) if len(args) > 1 else Path(state["active_files"]["binary"])
            sl = read_hex_slice(target, offset=off, length=128)
            lines = [f"File: {sl['filename']} ({sl['size_bytes']} B) @ {hex(off)}"]
            for r in sl["rows"]:
                lines.append(f"{r['offset_hex']}  {r['hex']:<47}  |{r['ascii']}|")
            return {"output": "\n".join(lines), "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "hash":
            if not args:
                return {"output": "Usage: hash <filename|text>", "exit_code": 1, "clear": False, "elapsed_ms": 0.1}
            try:
                fp = _find_vault_file(args[0], state)
                blob = fp.read_bytes()
                label = f"File: {fp.name} ({len(blob)} B)"
            except Exception:
                blob = " ".join(args).encode("utf-8")
                label = f"Text ({len(blob)} B)"
            out = (
                f"{label}\n"
                f"  SHA-256 : {hashlib.sha256(blob).hexdigest()}\n"
                f"  SHA-512 : {hashlib.sha512(blob).hexdigest()[:64]}...\n"
                f"  BLAKE2b : {hashlib.blake2b(blob).hexdigest()[:64]}...\n"
                f"  MD5     : {hashlib.md5(blob).hexdigest()}\n"
                f"  CRC32   : {zlib.crc32(blob) & 0xFFFFFFFF:08x}"
            )
            return {"output": out, "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "strings":
            fp = _find_vault_file(args[0], state) if args else Path(state["active_files"]["binary"])
            flt = args[1].lower() if len(args) > 1 else ""
            raw_b = fp.read_bytes()
            found = [m.group(0).decode("ascii", "ignore") for m in re.finditer(rb"[\x20-\x7e]{6,120}", raw_b)]
            if flt:
                found = [s for s in found if flt in s.lower()]
            out = f"Strings in {fp.name} (showing {min(len(found), 30)}/{len(found)}):\n" + "\n".join(found[:30])
            return {"output": out, "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "bininfo":
            arg = args[0] if args else "pe"
            if arg.lower() in ("elf", "pe", "macho"):
                fp = generate_sample_binary(arg.lower(), DEFAULT_CASE_DIR)
            else:
                fp = _find_vault_file(arg, state)
            rep = inspect_binary(fp)
            state["binary_report"] = rep
            state_updates["binary_report"] = rep
            out = (
                f"Binary: {rep['filename']} | {rep['format']} ({rep['bits']}b {rep['arch']}) | Risk {rep['risk_score']}/100\n"
                f"Entry : {rep['entry_point']} | Max H: {rep['max_block_entropy']} | Imphash: {rep.get('imphash') or 'N/A'}\n"
                f"Hardening: {rep['hardening']}\n"
                f"Sections : {', '.join(s['name'] + '(H=' + str(s['entropy']) + ')' for s in rep['sections'])}\n"
                f"Libs     : {', '.join(rep['libraries']) or 'None'}\n"
                f"Warnings : {' | '.join(rep['warnings']) or 'None'}"
            )
            return {"output": out, "exit_code": 0, "clear": False, "state_updates": state_updates, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "yara":
            fp = _find_vault_file(args[0], state) if args else Path(state["active_files"]["binary"])
            custom = " ".join(args[1:]) if len(args) > 1 else ""
            res = scan_yara_rules(fp, custom_pattern=custom)
            state_updates["yara_report"] = res
            lines = [f"YARA Scan: {res['filename']} ({res['rules_evaluated']} rules, {res['matched_rules']} hits, {res['elapsed_ms']} ms)"]
            for h in res["hits"]:
                lines.append(f"  [{h['severity'].upper():8}] {h['rule']} x{h['count']} @ {', '.join(h['offsets'][:3])} — {h['preview'][:60]}")
            return {"output": "\n".join(lines), "exit_code": 0, "clear": False, "state_updates": state_updates, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "diff":
            if len(args) < 2:
                return {"output": "Usage: diff <fileA> <fileB>", "exit_code": 1, "clear": False, "elapsed_ms": 0.1}
            res = diff_evidence_files(_find_vault_file(args[0], state), _find_vault_file(args[1], state))
            out = (
                f"Diff: {res['file_a']['filename']} vs {res['file_b']['filename']}\n"
                f"  Identical   : {res['identical']} | Similarity: {res['similarity_pct']}%\n"
                f"  Diff Bytes  : {res['bytes_different']} | Size Delta: {res['size_delta_bytes']} B | Entropy Delta: {res['entropy_delta']}\n"
                f"  SHA-256 (A) : {res['file_a']['sha256']}\n"
                f"  SHA-256 (B) : {res['file_b']['sha256']}"
            )
            return {"output": out, "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "pcap":
            res = generate_crafted_scenario_pcap("beacon_and_dns_tunnel")
            state["active_files"]["pcap"] = res["derived_file"]
            state["pcap"] = res["analysis"]
            state_updates["pcap"] = res["analysis"]
            a = res["analysis"]
            out = (
                f"PCAP: {res['derived_filename']} ({a['total_packets']} pkts, {len(a['flow_summary'])} flows)\n"
                f"  Beacons: {len(a['beacon_alerts'])} | DNS Tunnels: {len(a['dns_tunnel_alerts'])} | TLS JA3: {len(a['tls_sessions'])} | HTTP: {len(a['http_messages'])}"
            )
            return {"output": out, "exit_code": 0, "clear": False, "state_updates": state_updates, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "arfcn":
            val = int(args[0]) if args else 632628
            d = decode_nr_arfcn(val)
            bands = ", ".join(f"{b['band']}({b['duplex']})" for b in d["matching_bands"]) or "Unlisted"
            out = f"NR-ARFCN {d['nrarfcn']} -> {d['frequency_mhz']} MHz ({d['frequency_range']}) | Bands: {bands} | FSPL@1km: {d['fspl_1km_db']} dB"
            return {"output": out, "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "esim":
            val = args[0] if args else "89033023426200000000005432109832"
            d = inspect_esim_profile(val if val.upper().startswith("LPA:") else "", "" if val.upper().startswith("LPA:") else val)
            return {"output": str(d), "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "nrsim":
            mod = args[0].upper() if args else "64QAM"
            snr = float(args[1]) if len(args) > 1 else 22.0
            d = simulate_5g_nr_phy(modulation=mod, snr_db=snr)
            out = f"5G NR Slot ({d['modulation']} @ {d['snr_db']} dB, {d['bandwidth_mhz']} MHz): {d['est_throughput_mbps']} Mbps | EVM={d['evm_pct']}% | BER={d['est_ber']} ({d['elapsed_ms']} ms)"
            return {"output": out, "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd in ("b64d", "b64e"):
            op = "b64_decode" if cmd == "b64d" else "b64_encode"
            d = run_decoder_transform(op, " ".join(args))
            return {"output": d["output_text"], "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "jwt":
            d = inspect_jwt(" ".join(args))
            return {"output": f"Header: {d['header']}\nPayload: {d['payload']}\nUTC: {d['timestamps_utc']}\nWarnings: {d['warnings']}", "exit_code": 0, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "correlate":
            c = correlate_case_iocs(state, read_live_radio_state())
            state_updates["correlation"] = c
            lines = [f"Case Risk: {c['case_risk_score']}/100 | Critical: {c['critical_count']} | Warnings: {c['warning_count']} | Links: {len(c['correlated_links'])}"]
            for lk in c["correlated_links"]:
                lines.append(f"  * {lk['indicator']} ({lk['kind']}) <-> {', '.join(lk['sources'])}")
            return {"output": "\n".join(lines), "exit_code": 0, "clear": False, "state_updates": state_updates, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

        if cmd == "ai":
            res = run_hybrid_copilot(" ".join(args) or "correlate iocs", state, run_demo_cb=run_demo_cb)
            return {"output": res["text"], "exit_code": 0, "clear": False, "state_updates": res.get("state_updates", {}), "elapsed_ms": res["elapsed_ms"]}

        # Route unknown natural-language inputs gracefully to Hybrid Copilot
        res = run_hybrid_copilot(raw, state, run_demo_cb=run_demo_cb)
        return {"output": res["text"], "exit_code": 0, "clear": False, "state_updates": res.get("state_updates", {}), "elapsed_ms": res["elapsed_ms"]}
    except Exception as exc:
        return {"output": f"altsh error: {exc}", "exit_code": 1, "clear": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}


def get_offline_playbook() -> dict[str, Any]:
    """Built-in offline DFIR, 5G NR, eSIM, Binary & Network quick reference playbook."""
    return {
        "magic_signatures": [
            {"format": "ELF (Linux/Android)", "hex": "7F 45 4C 46", "notes": "32/64-bit executables & .so libs"},
            {"format": "PE (Windows)", "hex": "4D 5A ... 50 45 00 00", "notes": "MZ DOS stub + PE\\0\\0 COFF header"},
            {"format": "Mach-O 64 (macOS/iOS)", "hex": "CF FA ED FE / FE ED FA CF", "notes": "ARM64/x86_64 or CA FE BA BE Fat"},
            {"format": "Android DEX", "hex": "64 65 78 0A 30 33 35 00", "notes": "Dalvik bytecode with Adler32 + SHA-1"},
            {"format": "SQLite 3", "hex": "53 51 4C 69 74 65 20 66 6F 72 6D 61 74 20 33 00", "notes": "Check -wal, -shm, and freelist pages"},
            {"format": "PNG / JPEG / PDF", "hex": "89 50 4E 47 / FF D8 FF / 25 50 44 46", "notes": "Check trailing bytes after IEND / EOI / %%EOF"},
        ],
        "nr_5g_bands": [
            {"band": "n28", "freq": "758–803 MHz", "duplex": "FDD", "use": "Wide-area rural & indoor 5G coverage"},
            {"band": "n41", "freq": "2496–2690 MHz", "duplex": "TDD", "use": "Mid-band high-capacity urban 5G"},
            {"band": "n78", "freq": "3300–3800 MHz", "duplex": "TDD", "use": "Global C-band 5G NR (100 MHz @ 30 kHz SCS)"},
            {"band": "n77", "freq": "3300–4200 MHz", "duplex": "TDD", "use": "Extended C-band 5G NR"},
            {"band": "n257 / n258", "freq": "24.25–29.5 GHz", "duplex": "TDD (FR2)", "use": "Ultra-wideband mmWave 5G"},
        ],
        "triage_checklist": [
            "1. Hash original evidence (SHA-256) before any inspection; never mutate originals.",
            "2. Scan disk/firmware blobs with Adreno 710 4 KB entropy map to locate hidden encrypted containers (H >= 7.75).",
            "3. Inspect binary headers (ELF/PE/Mach-O/DEX) for RWX sections, missing PIE/ASLR/NX, Imphash, and YARA hits.",
            "4. Check photos for LSB steganography, splice noise anomalies, and unstripped GPS EXIF metadata.",
            "5. Carve SQLite freelist + WAL frames before any VACUUM operation.",
            "6. Inspect PCAP flows for periodic C2 beaconing, high-entropy DNS tunneling, and TLS ClientHello SNI/JA3.",
            "7. Correlate IOCs across all artifacts and export signed Chain-of-Custody HTML/MD/JSON case reports.",
        ],
    }
