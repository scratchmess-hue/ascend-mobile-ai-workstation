"""Cross-Artifact IOC Correlator, Workspace Vault & Blazing-Fast Hybrid Offline AI Copilot.

Connects every module in Pocket DFIR Studio (Carver, Binary Inspector, Image Stego, SQLite,
APK, PCAP, Metadata, 5G/eSIM Radio, Crypto) with <5ms deterministic DFIR intelligence,
tool execution from natural-language prompts, and seamless Java 25 NEON GGUF augmentation.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from dfir_studio.binary_inspector import generate_sample_binary, inspect_binary
from dfir_studio.crypto_decoder import inspect_jwt, run_decoder_transform
from dfir_studio.editor import CASES_ROOT, DERIVED_DIR, load_journal, read_hex_slice
from dfir_studio.gpu_engine import get_gpu_engine
from dfir_studio.metadata_studio import create_sample_exif_jpeg, edit_metadata, inspect_metadata
from dfir_studio.offline_ai import build_studio_context, get_ai_manager
from dfir_studio.pcap_lab import generate_crafted_scenario_pcap
from dfir_studio.radio_5g import (
    audit_5g_posture,
    decode_nr_arfcn,
    inspect_esim_profile,
    read_live_radio_state,
    simulate_5g_nr_phy,
)
from dfir_studio.sample_case import DEFAULT_CASE_DIR
from dfir_studio.telemetry import snapshot_telemetry


IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
HEX_OFF_RE = re.compile(r"\b0x[0-9a-fA-F]{4,8}\b")
URL_RE = re.compile(r"https?://[^\s\"'<>]+")


def correlate_case_iocs(state: dict[str, Any], radio_state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Cross-correlate IOCs, offsets, domains, IPs, and alerts across all active studio modules."""
    t0 = time.perf_counter()
    occurrences: dict[str, set[str]] = {}
    ioc_kind: dict[str, str] = {}
    findings: list[dict[str, Any]] = []

    def add_ioc(val: str, kind: str, source: str) -> None:
        v = val.strip()
        if not v or v.startswith(("0.", "127.")):
            return
        occurrences.setdefault(v, set()).add(source)
        ioc_kind[v] = kind

    # 1. Disk Carver
    if state.get("carve"):
        c = state["carve"]
        for hc in c.get("hidden_containers", []):
            off_hex = hex(hc["offset"]).lower()
            add_ioc(off_hex, "disk_offset", f"Disk Carver ({c['filename']})")
            findings.append(
                {
                    "severity": "critical" if hc.get("in_unallocated_space") else "warning",
                    "module": "Disk Carver",
                    "detail": f"{hc['classification']} at {off_hex} ({hc['size_bytes']//1024} KB, H={hc['avg_entropy']})",
                }
            )

    # 2. Image Forensics
    if state.get("image"):
        im = state["image"]
        payload = (im.get("steganography") or {}).get("extracted_lsb_payload") or ""
        if payload:
            findings.append({"severity": "critical", "module": "Image Stego", "detail": f"LSB payload in {im['filename']}: {payload}"})
            for off in HEX_OFF_RE.findall(payload):
                add_ioc(off.lower(), "disk_offset", f"Image Stego ({im['filename']})")
            for ip in IP_RE.findall(payload):
                add_ioc(ip, "ipv4", f"Image Stego ({im['filename']})")
            for u in URL_RE.findall(payload):
                add_ioc(u, "url", f"Image Stego ({im['filename']})")

    # 3. SQLite Forensics
    if state.get("sqlite"):
        sq = state["sqlite"]
        if sq.get("recovered_deleted_count", 0) > 0:
            findings.append(
                {
                    "severity": "critical",
                    "module": "SQLite Forensics",
                    "detail": f"Recovered {sq['recovered_deleted_count']} deleted/freelist/WAL records from {sq['filename']}.",
                }
            )
        for rec in sq.get("recovered_deleted", []):
            txt = rec.get("text", "")
            for off in HEX_OFF_RE.findall(txt):
                add_ioc(off.lower(), "disk_offset", f"SQLite Deleted ({sq['filename']})")
            for ip in IP_RE.findall(txt):
                add_ioc(ip, "ipv4", f"SQLite Deleted ({sq['filename']})")
            for u in URL_RE.findall(txt):
                add_ioc(u, "url", f"SQLite Deleted ({sq['filename']})")

    # 4. APK Triage
    if state.get("apk"):
        ap = state["apk"]
        if ap.get("risk_score", 0) >= 40:
            findings.append(
                {
                    "severity": "critical" if ap["risk_score"] >= 70 else "warning",
                    "module": "APK Triage",
                    "detail": f"{ap['filename']} risk={ap['risk_score']}/100 ({len(ap.get('permissions', []))} perms, {len(ap.get('native_libs', []))} .so).",
                }
            )
        for ip in (ap.get("iocs") or {}).get("ips", []):
            add_ioc(ip, "ipv4", f"APK ({ap['filename']})")
        for u in (ap.get("iocs") or {}).get("urls", []):
            add_ioc(u, "url", f"APK ({ap['filename']})")
            for ip in IP_RE.findall(u):
                add_ioc(ip, "ipv4", f"APK ({ap['filename']})")

    # 5. Binary Inspector (PE/ELF/Mach-O/DEX)
    if state.get("binary_report"):
        bn = state["binary_report"]
        if bn.get("risk_score", 0) >= 30 or bn.get("warnings"):
            findings.append(
                {
                    "severity": "warning" if bn.get("risk_score", 0) < 60 else "critical",
                    "module": f"Binary ({bn['format']})",
                    "detail": f"{bn['filename']} ({bn.get('arch')}) risk={bn.get('risk_score')}/100, {len(bn.get('warnings', []))} warnings.",
                }
            )
        si = bn.get("strings_and_iocs") or {}
        for ip in si.get("ips", []):
            add_ioc(ip, "ipv4", f"Binary ({bn['filename']})")
        for u in si.get("urls", []):
            add_ioc(u, "url", f"Binary ({bn['filename']})")

    # 6. PCAP Forensics
    if state.get("pcap"):
        pc = state["pcap"]
        for b in pc.get("beacon_alerts", []):
            findings.append({"severity": "critical", "module": "PCAP Lab", "detail": f"{b['classification']}: {b['flow']}"})
            for ip in IP_RE.findall(b.get("flow", "")):
                add_ioc(ip, "ipv4", f"PCAP Beacon ({pc['filename']})")
        for d in pc.get("dns_tunnel_alerts", [])[:5]:
            add_ioc(d["query"], "dns_tunnel", f"PCAP DNS ({pc['filename']})")
        for t in pc.get("tls_sessions", []):
            if t.get("sni"):
                add_ioc(t["sni"], "tls_sni", f"PCAP TLS ({pc['filename']})")
            if t.get("ja3_hash"):
                add_ioc(t["ja3_hash"], "ja3", f"PCAP TLS ({pc['filename']})")
        for fl in pc.get("flow_summary", []):
            add_ioc(fl["dst_ip"], "ipv4", f"PCAP Flow ({pc['filename']})")

    # 7. Metadata Studio
    if state.get("metadata_report"):
        md = state["metadata_report"]
        gps = md.get("gps") or {}
        if gps.get("latitude") is not None:
            coord = f"{gps['latitude']},{gps['longitude']}"
            add_ioc(coord, "gps", f"Metadata ({md['filename']})")
            findings.append({"severity": "warning", "module": "Metadata Studio", "detail": f"Unstripped GPS in {md['filename']}: {coord}"})

    # 8. Radio 5G Posture
    if radio_state:
        posture = audit_5g_posture(radio_state)
        for ck in posture["checks"]:
            if ck["status"] in ("critical", "warning"):
                findings.append({"severity": ck["status"], "module": "5G Radio", "detail": ck["detail"]})

    # Correlated links (indicators seen in >= 2 distinct evidence modules)
    correlations = []
    all_iocs = []
    for indicator, srcs in sorted(occurrences.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        src_list = sorted(srcs)
        rec = {"indicator": indicator, "kind": ioc_kind[indicator], "sources": src_list, "source_count": len(src_list)}
        all_iocs.append(rec)
        if len(src_list) >= 2:
            correlations.append(rec)

    crit_cnt = sum(1 for f in findings if f["severity"] == "critical")
    warn_cnt = sum(1 for f in findings if f["severity"] == "warning")
    case_risk = min(100, crit_cnt * 18 + warn_cnt * 8 + len(correlations) * 12)

    return {
        "case_risk_score": case_risk,
        "critical_count": crit_cnt,
        "warning_count": warn_cnt,
        "correlated_links": correlations,
        "all_iocs": all_iocs[:60],
        "findings": findings[:40],
        "modules_loaded": [k for k in ("carve", "image", "sqlite", "apk", "pcap", "binary_report", "metadata_report") if state.get(k)],
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def list_workspace_vault(state: dict[str, Any]) -> dict[str, Any]:
    """Inventory all case evidence, carved files, uploads, and derived artifacts."""
    buckets = [
        ("demo_case", DEFAULT_CASE_DIR),
        ("carved", DEFAULT_CASE_DIR / "carved"),
        ("uploads", CASES_ROOT / "uploads"),
        ("derived", DERIVED_DIR),
    ]
    items: list[dict[str, Any]] = []
    for category, folder in buckets:
        if not folder.exists():
            continue
        for p in sorted(folder.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if not p.is_file() or p.name.endswith(("-wal", "-shm")):
                continue
            ext = p.suffix.lower()
            if ext in (".elf", ".exe", ".dll", ".so", ".macho", ".dex"):
                suggested = "binary"
            elif ext in (".pcap", ".cap"):
                suggested = "pcap"
            elif ext in (".jpg", ".jpeg", ".png", ".pdf"):
                suggested = "metadata"
            elif ext in (".db", ".sqlite"):
                suggested = "sqlite"
            elif ext in (".apk", ".zip"):
                suggested = "apk"
            else:
                suggested = "hex"
            items.append(
                {
                    "category": category,
                    "filename": p.name,
                    "path": str(p),
                    "size_kb": round(p.stat().st_size / 1024.0, 2),
                    "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
                    "suggested_action": suggested,
                    "download_url": f"/api/editor/download/{p.name}" if category == "derived" else None,
                }
            )
    return {
        "total_files": len(items),
        "derived_count": sum(1 for i in items if i["category"] == "derived"),
        "active_files": state.get("active_files", {}),
        "files": items[:80],
    }


def cleanup_derived_files(keep_latest: int = 8) -> dict[str, Any]:
    """Prune older derived files in cases/derived/ while retaining the most recent N artifacts."""
    keep_latest = max(0, min(keep_latest, 100))
    if not DERIVED_DIR.exists():
        return {"removed": 0, "kept": 0}
    files = sorted([p for p in DERIVED_DIR.iterdir() if p.is_file()], key=lambda x: x.stat().st_mtime, reverse=True)
    removed = 0
    for p in files[keep_latest:]:
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    return {"removed": removed, "kept": min(len(files), keep_latest)}


# --- Blazing-Fast Hybrid Offline AI Copilot & Studio Action Orchestrator ---

def run_hybrid_copilot(
    prompt: str,
    state: dict[str, Any],
    *,
    run_demo_cb: Any = None,
    attach_context: bool = True,
    max_tokens: int = 160,
    temperature: float = 0.4,
) -> dict[str, Any]:
    """Execute workspace commands or answer DFIR/Binary/5G/Crypto queries in <5ms offline,
    seamlessly augmenting with a loaded Java 25 NEON GGUF model when available."""
    t0 = time.perf_counter()
    p_clean = prompt.strip()
    low = p_clean.lower()
    actions: list[dict[str, Any]] = []
    state_updates: dict[str, Any] = {}
    reply_lines: list[str] = []
    used_tool = False

    # 1. Trigger Full DFIR Demo Pipeline
    if any(k in low for k in ("run demo", "start demo", "full triage", "run pipeline")) and run_demo_cb is not None:
        res = run_demo_cb(cpu_compare=False)
        used_tool = True
        actions.append({"action": "run_demo", "tab": "disk"})
        state_updates["demo"] = res
        corr = correlate_case_iocs(state, read_live_radio_state())
        state_updates["correlation"] = corr
        reply_lines.append(
            f"Executed full DFIR Demo pipeline: carved {res['carve']['carving']['total_carved']} artifacts "
            f"(GPU {res['carve']['gpu_entropy']['throughput_mb_s']} MB/s), detected LSB stego "
            f"`{res['image']['steganography'].get('extracted_lsb_payload')}`, recovered "
            f"{res['sqlite']['recovered_deleted_count']} deleted SQLite records, and triaged APK "
            f"(risk {res['apk']['risk_score']}/100)."
        )
        if corr["correlated_links"]:
            links = ", ".join(f"{c['indicator']} ({c['source_count']} modules)" for c in corr["correlated_links"][:4])
            reply_lines.append(f"Auto-correlated IOCs: {links}.")

    # 2. Static Binary Inspection (ELF / PE / Mach-O)
    elif any(k in low for k in ("inspect elf", "inspect pe", "inspect macho", "inspect mach-o", "scan elf", "scan pe", "sample binary", "binary inspector")):
        kind = "pe" if "pe" in low else ("macho" if "mach" in low else "elf")
        sample = generate_sample_binary(kind, DEFAULT_CASE_DIR)
        rep = inspect_binary(sample)
        state["binary_report"] = rep
        state["active_files"]["binary_inspect"] = str(sample)
        used_tool = True
        actions.append({"action": f"inspect_binary:{kind}", "tab": "binary"})
        state_updates["binary_report"] = rep
        reply_lines.append(
            f"Inspected **{rep['filename']}** ({rep['format']} {rep['arch']}, {rep['size_bytes']} B, risk {rep['risk_score']}/100): "
            f"{len(rep['sections'])} sections, {len(rep['libraries'])} libs, {len(rep['imports'])} imports, "
            f"max block entropy {rep['max_block_entropy']}."
        )
        if rep.get("imphash"):
            reply_lines.append(f"PE Imphash: `{rep['imphash']}`.")
        if rep["warnings"]:
            reply_lines.append("Warnings: " + " | ".join(rep["warnings"][:3]))

    # 3. PCAP Scenario Generation & Analysis
    elif any(k in low for k in ("pcap scenario", "c2 beacon", "dns tunnel", "craft beacon", "generate pcap")):
        res = generate_crafted_scenario_pcap("beacon_and_dns_tunnel")
        state["active_files"]["pcap"] = res["derived_file"]
        state["pcap"] = res["analysis"]
        used_tool = True
        actions.append({"action": "pcap_scenario", "tab": "pcap"})
        state_updates["pcap"] = res["analysis"]
        a = res["analysis"]
        reply_lines.append(
            f"Generated & analyzed `{res['derived_filename']}`: {a['total_packets']} packets, "
            f"{len(a['beacon_alerts'])} beacon alert(s), {len(a['dns_tunnel_alerts'])} DNS tunnel alert(s), "
            f"{len(a['tls_sessions'])} TLS ClientHello SNI/JA3 sessions, {len(a['tcp_streams'])} TCP streams."
        )

    # 4. Metadata Strip GPS / Inspect Sample
    elif "strip gps" in low or "inspect metadata" in low or "exif" in low:
        src = state["active_files"].get("metadata")
        if not src or not Path(src).exists():
            src = str(create_sample_exif_jpeg(DEFAULT_CASE_DIR / "sample_gps_exif.jpg"))
            state["active_files"]["metadata"] = src
        if "strip" in low:
            res = edit_metadata(src, strip_gps_only=True)
            state["active_files"]["metadata"] = res["derived_file"]
            state["metadata_report"] = res["after"]
            used_tool = True
            actions.append({"action": "metadata_strip_gps", "tab": "metadata"})
            state_updates["metadata_report"] = res["after"]
            reply_lines.append(f"Losslessly stripped GPS from `{Path(src).name}` → `{res['derived_filename']}` (EXIF Make/Model preserved, SHA-256 updated).")
        else:
            info = inspect_metadata(src)
            state["metadata_report"] = info
            used_tool = True
            actions.append({"action": "metadata_inspect", "tab": "metadata"})
            state_updates["metadata_report"] = info
            reply_lines.append(f"Inspected `{info['filename']}` ({info['format']}): {len(info['fields'])} tags, GPS={info['gps']}.")

    # 5. Inline Decoder / Hash / JWT
    elif low.startswith(("decode ", "b64 ", "base64 ", "hash ", "jwt ")):
        used_tool = True
        actions.append({"action": "crypto_decode", "tab": "crypto"})
        if low.startswith("jwt "):
            tok = p_clean.split(" ", 1)[1].strip()
            j = inspect_jwt(tok)
            reply_lines.append(f"JWT Header: `{j['header']}` | Payload: `{j['payload']}` | Warnings: {j['warnings'] or ['None']}.")
        elif low.startswith("hash "):
            txt = p_clean.split(" ", 1)[1]
            h = run_decoder_transform("multi_hash", txt)
            reply_lines.append(f"SHA-256: `{h['hashes']['sha256']}` | BLAKE2b: `{h['hashes']['blake2b'][:32]}...` | MD5: `{h['hashes']['md5']}`")
        else:
            payload_txt = p_clean.split(" ", 1)[1].strip()
            if payload_txt.lower().startswith(("b64 ", "base64 ")):
                payload_txt = payload_txt.split(" ", 1)[1].strip()
            dec = run_decoder_transform("b64_decode", payload_txt)
            reply_lines.append(f"Base64 Decoded ({dec['length']} chars): `{dec['output_text']}`")

    # 6. Hex Slice Lookup
    elif low.startswith("hex "):
        m = HEX_OFF_RE.search(p_clean)
        off = int(m.group(0), 16) if m else 0
        target = state["active_files"].get("binary") or str(DEFAULT_CASE_DIR / "evidence_disk.raw")
        if Path(target).exists():
            sl = read_hex_slice(target, offset=off, length=64)
            used_tool = True
            actions.append({"action": f"hex_view:{hex(off)}", "tab": "editor"})
            preview = "\n".join(f"{r['offset_hex']}  {r['hex']}  |{r['ascii']}|" for r in sl["rows"][:4])
            reply_lines.append(f"Hex slice of `{sl['filename']}` @ `{hex(off)}`:\n{preview}")

    # 7. 5G NR-ARFCN / eSIM / Radio Posture / PHY Simulation
    elif any(k in low for k in ("arfcn", "esim", "lpa:1$", "5g", "radio", "256qam", "64qam")):
        used_tool = True
        actions.append({"action": "radio_5g", "tab": "radio"})
        m_lpa = re.search(r"(LPA:1\$[^\s]+)", p_clean, re.IGNORECASE)
        m_eid = re.search(r"\b(\d{32})\b", p_clean)
        m_arfcn = re.search(r"arfcn[^\d]{0,6}(\d{4,7})", low)
        if m_lpa or m_eid:
            eres = inspect_esim_profile(m_lpa.group(1) if m_lpa else "", m_eid.group(1) if m_eid else "")
            reply_lines.append(f"GSMA SGP.22 eSIM Inspection: {eres}")
        elif m_arfcn:
            ares = decode_nr_arfcn(int(m_arfcn.group(1)))
            bands = ", ".join(f"{b['band']} ({b['duplex']})" for b in ares["matching_bands"]) or "Custom/Unlisted"
            reply_lines.append(
                f"NR-ARFCN `{ares['nrarfcn']}` → **{ares['frequency_mhz']} MHz** ({ares['frequency_range']}), "
                f"Band(s): {bands}, FSPL@1km: {ares['fspl_1km_db']} dB."
            )
        elif "sim" in low or "qam" in low:
            mod = "256QAM" if "256" in low else ("16QAM" if "16" in low else ("QPSK" if "qpsk" in low else "64QAM"))
            sim = simulate_5g_nr_phy(modulation=mod, snr_db=24.0)
            reply_lines.append(
                f"5G NR PHY Slot ({sim['modulation']} @ {sim['bandwidth_mhz']} MHz / {sim['scs_khz']} kHz): "
                f"Est. Throughput **{sim['est_throughput_mbps']} Mbps**, EVM {sim['evm_pct']}%, BER {sim['est_ber']} ({sim['elapsed_ms']} ms)."
            )
        else:
            rd = read_live_radio_state()
            aud = audit_5g_posture(rd)
            s0 = rd["slots"][0]
            reply_lines.append(
                f"Live Radio: Slot 0 `{s0['operator']}` on **{s0['generation']} ({s0['rat']})**, "
                f"Baseband `{rd['baseband']}`, eSIM slot `{rd['esim_slot_id']}`, CGNAT={rd['cgnat_detected']}."
            )
            reply_lines.append("Posture: " + " | ".join(f"[{c['status'].upper()}] {c['check']}" for c in aud["checks"]))

    # 8. Correlate IOCs / Executive Summary / Case Status / Hardware
    elif any(k in low for k in ("correlate", "ioc", "summary", "brief", "report", "findings", "status", "hardware", "gpu", "help")):
        used_tool = True
        rd = read_live_radio_state()
        corr = correlate_case_iocs(state, rd)
        state_updates["correlation"] = corr
        if "help" in low:
            reply_lines.append(
                "Offline Copilot Commands (instant <5ms execution):\n"
                "- `run demo` — Run full Adreno 710 GPU DFIR demo & auto-correlate IOCs\n"
                "- `inspect elf` / `inspect pe` / `inspect macho` — Static binary analysis (headers/imports/entropy)\n"
                "- `pcap scenario` — Generate C2 beacon + DNS tunnel + TLS JA3 capture\n"
                "- `strip gps` / `inspect metadata` — Lossless EXIF/GPS metadata studio\n"
                "- `arfcn 632628` / `simulate 5g 256qam` / `5g status` — 5G NR & eSIM lab\n"
                "- `decode b64 <str>` / `hash <str>` / `jwt <token>` / `hex 0x700000` — Inline tools\n"
                "- `correlate iocs` — Full cross-artifact IOC correlation & case risk brief"
            )
        elif "hardware" in low or "gpu" in low:
            g = get_gpu_engine().info
            tel = snapshot_telemetry()
            cl = tel.get("cpu_clusters", {})
            reply_lines.append(
                f"Hardware: **{g.get('renderer')}** (GLES `{g.get('version')}`), "
                f"A78 big avg {cl.get('big_avg_mhz')} MHz, A55 LITTLE avg {cl.get('little_avg_mhz')} MHz, "
                f"RAM {tel['memory']['ram_available_gb']}/{tel['memory']['ram_total_gb']} GB free, "
                f"CPU max {tel['thermals'].get('cpu_max_c')}°C."
            )
        else:
            actions.append({"action": "correlate_iocs", "tab": "hub"})
            reply_lines.append(
                f"**Executive Case Brief** — Overall Risk: **{corr['case_risk_score']}/100** "
                f"({corr['critical_count']} critical, {corr['warning_count']} warnings across {len(corr['modules_loaded'])} loaded modules)."
            )
            if corr["correlated_links"]:
                reply_lines.append("Cross-Module Correlated IOCs:")
                for lk in corr["correlated_links"][:6]:
                    reply_lines.append(f"  • `{lk['indicator']}` ({lk['kind']}) linked across: {', '.join(lk['sources'])}")
            else:
                reply_lines.append("No multi-module IOC overlaps yet — run `run demo` or `pcap scenario` to populate evidence.")
            for f in corr["findings"][:5]:
                reply_lines.append(f"  - [{f['severity'].upper()}] {f['module']}: {f['detail']}")

    # 9. Seamless Java 25 ARMv8 NEON GGUF Augmentation (if a real local LLM is loaded, or fallback summary)
    mgr = get_ai_manager()
    st = mgr.status()
    gguf_meta: dict[str, Any] | None = None
    is_real_gguf = bool(st["loaded"] and st["loaded_model"] and "selftest" not in st["loaded_model"].lower())

    if is_real_gguf and (not used_tool or "explain" in low or "why" in low or "analyze" in low):
        sys_prompt = "You are a concise, accurate offline mobile DFIR, binary triage, metadata, and 5G engineering copilot."
        if attach_context:
            sys_prompt += "\n\n" + build_studio_context(state, read_live_radio_state())
        llm_res = mgr.chat(p_clean, system=sys_prompt, max_tokens=max_tokens, temperature=temperature)
        gguf_meta = {
            "model": llm_res.get("model"),
            "generated_tokens": llm_res.get("generated_tokens", 0),
            "tok_per_sec": llm_res.get("tok_per_sec", 0.0),
            "prefill_ms": llm_res.get("prefill_ms", 0.0),
        }
        if llm_res.get("text"):
            reply_lines.append(llm_res["text"])
    elif not used_tool:
        # Instant context-aware fallback so the copilot NEVER errors out even without a downloaded GGUF
        rd = read_live_radio_state()
        corr = correlate_case_iocs(state, rd)
        journal = load_journal()
        reply_lines.append(
            f"[Instant Offline DFIR Engine — Case `{journal.get('case_id')}` | Risk {corr['case_risk_score']}/100]\n"
            f"Active modules: {', '.join(corr['modules_loaded']) or 'none yet'}. "
            f"Live radio: {rd['slots'][0]['generation']} ({rd['slots'][0]['operator']})."
        )
        if corr["findings"]:
            reply_lines.append("Top active findings: " + " ; ".join(f["detail"] for f in corr["findings"][:3]))
        reply_lines.append(
            "Tip: Type `help` for instant workspace commands (`run demo`, `inspect pe`, `pcap scenario`, `arfcn 632628`, `correlate iocs`), "
            "or load SmolLM2 / Qwen2.5 in Tab 10 for free-form generative reasoning."
        )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "status": "ok",
        "mode": "hybrid_gguf+tools" if gguf_meta else "instant_offline_engine",
        "text": "\n".join(reply_lines),
        "actions_executed": actions,
        "state_updates": state_updates,
        "gguf": gguf_meta,
        "elapsed_ms": elapsed_ms,
    }
