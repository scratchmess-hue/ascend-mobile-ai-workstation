"""Pocket DFIR Studio v3.0 — Full-Lifecycle Mobile CPU+GPU Forensics, Binary Lab, 5G/eSIM, Metadata, Crypto & Hybrid Offline AI."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse

from dfir_studio.android_triage import analyze_apk_archive, build_super_timeline
from dfir_studio.binary_inspector import generate_sample_binary, inspect_binary
from dfir_studio.carver import analyze_binary_image
from dfir_studio.copilot import (
    cleanup_derived_files,
    correlate_case_iocs,
    list_workspace_vault,
    run_hybrid_copilot,
)
from dfir_studio.crypto_decoder import (
    decrypt_bytes,
    decrypt_pdf_authorized,
    encrypt_bytes,
    inspect_jwt,
    inspect_x509_pem,
    run_decoder_transform,
)
from dfir_studio.editor import (
    DERIVED_DIR,
    _resolve_allowed_path,
    edit_image_forensic,
    edit_sqlite_working_copy,
    export_case_html,
    export_case_markdown,
    load_journal,
    patch_binary_file,
    read_hex_slice,
    save_journal,
)
from dfir_studio.gpu_engine import get_gpu_engine
from dfir_studio.image_forensics import analyze_image
from dfir_studio.metadata_studio import create_sample_exif_jpeg, edit_metadata, inspect_metadata
from dfir_studio.offline_ai import build_studio_context, create_tiny_selftest_gguf, get_ai_manager
from dfir_studio.pcap_lab import (
    analyze_pcap,
    anonymize_pcap,
    craft_packet_frame,
    generate_crafted_scenario_pcap,
    write_pcap,
)
from dfir_studio.radio_5g import (
    audit_5g_posture,
    decode_nr_arfcn,
    inspect_esim_profile,
    parse_bugreport_radio,
    read_live_radio_state,
    run_live_network_probe,
    simulate_5g_nr_phy,
)
from dfir_studio.sample_case import DEFAULT_CASE_DIR, generate_demo_case
from dfir_studio.sqlite_forensics import analyze_sqlite_database
from dfir_studio.telemetry import snapshot_telemetry
from dfir_studio.yara_diff_term import (
    diff_evidence_files,
    execute_studio_terminal,
    get_offline_playbook,
    scan_yara_rules,
)


app = FastAPI(title="ALT Gemini — Offline Mobile Studio v3.5", version="3.5.0")

UI_HTML_PATH = Path(__file__).resolve().parent / "ui.html"
UPLOAD_DIR = Path(__file__).resolve().parent.parent / "cases" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

STATE: dict[str, Any] = {
    "carve": None,
    "image": None,
    "sqlite": None,
    "apk": None,
    "pcap": None,
    "binary_report": None,
    "metadata_report": None,
    "bugreport": None,
    "active_files": {
        "binary": str(DEFAULT_CASE_DIR / "evidence_disk.raw"),
        "image": str(DEFAULT_CASE_DIR / "suspect_photo.png"),
        "sqlite": str(DEFAULT_CASE_DIR / "messages.db"),
        "apk": str(DEFAULT_CASE_DIR / "sample_app.apk"),
        "pcap": "",
        "metadata": "",
        "binary_inspect": "",
    },
    "crafted_buffer": [],
}


async def _save_request_body(request: Request, default_name: str = "evidence.bin") -> Path:
    raw_name = request.headers.get("x-filename") or default_name
    safe_name = Path(raw_name).name or default_name
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Empty upload body")
    dest = UPLOAD_DIR / safe_name
    dest.write_bytes(body)
    return dest


def _merged_timeline() -> list[dict[str, Any]]:
    events = build_super_timeline(STATE["carve"], STATE["sqlite"], STATE["image"], STATE["apk"])
    journal = load_journal()
    for ev in journal.get("manual_events", []):
        events.append(
            {
                "timestamp": ev.get("timestamp", "INVESTIGATOR_NOTE"),
                "source": "Investigator Annotation",
                "severity": ev.get("severity", "info"),
                "summary": ev.get("summary", ""),
            }
        )
    if STATE.get("pcap"):
        pc = STATE["pcap"]
        for b in pc.get("beacon_alerts", []):
            events.append({"timestamp": "NETWORK_FINDING", "source": f"PCAP Beacon ({pc['filename']})", "severity": "critical", "summary": f"{b['classification']} — {b['flow']}"})
        for d in pc.get("dns_tunnel_alerts", [])[:5]:
            events.append({"timestamp": "NETWORK_FINDING", "source": f"PCAP DNS Tunnel ({pc['filename']})", "severity": "critical", "summary": f"H={d['shannon_entropy']} query={d['query'][:90]}"})
    if STATE.get("binary_report"):
        bn = STATE["binary_report"]
        for w in bn.get("warnings", [])[:5]:
            events.append({"timestamp": "ARTIFACT_FINDING", "source": f"Binary ({bn['filename']})", "severity": "warning", "summary": w})
    if STATE.get("metadata_report"):
        md = STATE["metadata_report"]
        gps = md.get("gps") or {}
        if gps.get("latitude") is not None:
            events.append({"timestamp": "ARTIFACT_FINDING", "source": f"Metadata ({md['filename']})", "severity": "warning", "summary": f"Unstripped GPS: {gps['latitude']}, {gps['longitude']}"})
    events.sort(key=lambda e: (e["timestamp"].startswith(("ARTIFACT", "NETWORK", "UNDATED", "INVESTIGATOR")), e["timestamp"]))
    return events


# --- Core Status & Demo ---

@app.get("/api/status")
def api_status() -> dict[str, Any]:
    return {
        "name": "ALT Gemini",
        "version": "3.5.0",
        "gpu": get_gpu_engine().info,
        "telemetry": snapshot_telemetry(),
        "demo_ready": (DEFAULT_CASE_DIR / "evidence_disk.raw").exists(),
        "active_files": STATE["active_files"],
    }


@app.post("/api/demo/run")
def api_run_demo(cpu_compare: bool = Query(True)) -> dict[str, Any]:
    case = generate_demo_case(DEFAULT_CASE_DIR)
    files = case["files"]

    carve = analyze_binary_image(files["disk_image"], carve_out_dir=DEFAULT_CASE_DIR / "carved", run_cpu_compare=cpu_compare)
    image = analyze_image(files["suspect_photo"], include_preview_uris=True)
    sql = analyze_sqlite_database(files["sqlite_db"])
    apk = analyze_apk_archive(files["sample_apk"])

    STATE["carve"] = carve
    STATE["image"] = image
    STATE["sqlite"] = sql
    STATE["apk"] = apk
    STATE["active_files"].update(
        {
            "binary": files["disk_image"],
            "image": files["suspect_photo"],
            "sqlite": files["sqlite_db"],
            "apk": files["sample_apk"],
        }
    )

    return {"case": case, "carve": carve, "image": image, "sqlite": sql, "apk": apk, "timeline": _merged_timeline()}


@app.post("/api/analyze/binary")
async def api_analyze_binary(request: Request, cpu_compare: bool = Query(False)) -> dict[str, Any]:
    dest = await _save_request_body(request, "evidence.raw")
    try:
        res = analyze_binary_image(dest, carve_out_dir=UPLOAD_DIR / f"{dest.stem}_carved", run_cpu_compare=cpu_compare)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["carve"] = res
    STATE["active_files"]["binary"] = str(dest)
    return res


@app.post("/api/analyze/image")
async def api_analyze_image(request: Request) -> dict[str, Any]:
    dest = await _save_request_body(request, "suspect.png")
    try:
        res = analyze_image(dest, include_preview_uris=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["image"] = res
    STATE["active_files"]["image"] = str(dest)
    return res


@app.post("/api/analyze/sqlite")
async def api_analyze_sqlite(request: Request) -> dict[str, Any]:
    dest = await _save_request_body(request, "evidence.db")
    try:
        res = analyze_sqlite_database(dest)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["sqlite"] = res
    STATE["active_files"]["sqlite"] = str(dest)
    return res


@app.post("/api/analyze/apk")
async def api_analyze_apk(request: Request) -> dict[str, Any]:
    dest = await _save_request_body(request, "evidence.apk")
    try:
        res = analyze_apk_archive(dest)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["apk"] = res
    STATE["active_files"]["apk"] = str(dest)
    return res


@app.get("/api/timeline")
def api_timeline() -> dict[str, Any]:
    return {"events": _merged_timeline()}


# --- Studio Non-Destructive Editor Routes ---

@app.post("/api/editor/image")
async def api_editor_image(request: Request) -> dict[str, Any]:
    body = await request.json()
    src = body.get("source_path") or STATE["active_files"]["image"]
    if not Path(src).exists():
        generate_demo_case(DEFAULT_CASE_DIR)
    try:
        box = body.get("redact_box") or [0, 0, 0, 0]
        return edit_image_forensic(
            src,
            brightness=float(body.get("brightness", 0.0)),
            contrast=float(body.get("contrast", 1.0)),
            gamma=float(body.get("gamma", 1.0)),
            sharpen=float(body.get("sharpen", 0.0)),
            redact_mode=str(body.get("redact_mode", "none")),
            redact_box=(int(box[0]), int(box[1]), int(box[2]), int(box[3])),
            strip_metadata=bool(body.get("strip_metadata", True)),
            lsb_action=str(body.get("lsb_action", "keep")),
            lsb_payload=str(body.get("lsb_payload", "")),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/editor/hex")
def api_editor_hex(file: str = Query(""), offset: int = Query(0), length: int = Query(256)) -> dict[str, Any]:
    target = file or STATE["active_files"]["binary"]
    if not Path(target).exists():
        generate_demo_case(DEFAULT_CASE_DIR)
    try:
        return read_hex_slice(target, offset=offset, length=length)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/editor/hex/patch")
async def api_editor_hex_patch(request: Request) -> dict[str, Any]:
    body = await request.json()
    src = body.get("source_path") or STATE["active_files"]["binary"]
    if not Path(src).exists():
        generate_demo_case(DEFAULT_CASE_DIR)
    try:
        off_raw = body.get("offset", 0)
        offset = int(off_raw, 0) if isinstance(off_raw, str) else int(off_raw)
        res = patch_binary_file(
            src,
            offset=offset,
            hex_bytes=body.get("hex_bytes"),
            ascii_text=body.get("ascii_text"),
            zero_length=int(body.get("zero_length", 0)),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if body.get("rescan_gpu"):
        res["rescan"] = analyze_binary_image(res["derived_file"], run_cpu_compare=False)
        STATE["carve"] = res["rescan"]
    return res


@app.post("/api/editor/sqlite")
async def api_editor_sqlite(request: Request) -> dict[str, Any]:
    body = await request.json()
    src = body.get("source_path") or STATE["active_files"]["sqlite"]
    if not Path(src).exists():
        generate_demo_case(DEFAULT_CASE_DIR)
    try:
        res = edit_sqlite_working_copy(
            src,
            operation=str(body.get("operation", "vacuum")),
            sql_statement=str(body.get("sql_statement", "")),
            redact_find=str(body.get("redact_find", "")),
            redact_replace=str(body.get("redact_replace", "[REDACTED]")),
            table_name=str(body.get("table_name", "messages")),
            where_clause=str(body.get("where_clause", "")),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["sqlite"] = res["forensic_report"]
    return res


@app.get("/api/editor/journal")
def api_get_journal() -> dict[str, Any]:
    return load_journal()


@app.post("/api/editor/journal")
async def api_update_journal(request: Request) -> dict[str, Any]:
    body = await request.json()
    journal = load_journal()
    for k in ("case_id", "title", "investigator", "notes"):
        if k in body:
            journal[k] = str(body[k])
    if body.get("add_event"):
        ev = body["add_event"]
        journal.setdefault("manual_events", []).append(
            {
                "timestamp": str(ev.get("timestamp") or "2026-12-11T22:55:00Z"),
                "severity": str(ev.get("severity") or "warning"),
                "summary": str(ev.get("summary") or ""),
            }
        )
    return save_journal(journal)


@app.get("/api/editor/report.md")
def api_export_report_md() -> PlainTextResponse:
    corr = correlate_case_iocs(STATE, read_live_radio_state())
    return PlainTextResponse(
        content=export_case_markdown(STATE, correlation=corr),
        media_type="text/markdown",
        headers={"Content-Disposition": 'attachment; filename="dfir_case_report.md"'},
    )


@app.get("/api/editor/report.html")
def api_export_report_html() -> HTMLResponse:
    corr = correlate_case_iocs(STATE, read_live_radio_state())
    return HTMLResponse(
        content=export_case_html(STATE, correlation=corr),
        headers={"Content-Disposition": 'attachment; filename="dfir_case_report.html"'},
    )


@app.get("/api/editor/report.json")
def api_export_report_json() -> JSONResponse:
    rd = read_live_radio_state()
    corr = correlate_case_iocs(STATE, rd)
    return JSONResponse(
        content={
            "journal": load_journal(),
            "correlation": corr,
            "timeline": _merged_timeline(),
            "active_files": STATE["active_files"],
            "radio": rd,
        },
        headers={"Content-Disposition": 'attachment; filename="dfir_case_bundle.json"'},
    )


# --- Case Hub, IOC Correlation & Workspace Vault ---

@app.get("/api/case/correlate")
def api_case_correlate() -> dict[str, Any]:
    return correlate_case_iocs(STATE, read_live_radio_state())


@app.get("/api/case/vault")
def api_case_vault() -> dict[str, Any]:
    return list_workspace_vault(STATE)


@app.post("/api/case/vault/cleanup")
async def api_case_vault_cleanup(request: Request) -> dict[str, Any]:
    body = await request.json()
    keep = int(body.get("keep_latest", 8))
    return cleanup_derived_files(keep_latest=keep)


@app.get("/api/editor/download/{filename}")
def api_download_derived(filename: str) -> FileResponse:
    safe = Path(filename).name
    target = (DERIVED_DIR / safe).resolve()
    if DERIVED_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Derived file not found")
    return FileResponse(path=str(target), filename=safe)


# --- Packet Crafter & PCAP Lab Routes ---

@app.post("/api/pcap/craft")
async def api_pcap_craft(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        pkt = craft_packet_frame(
            protocol=str(body.get("protocol", "TCP")),
            src_ip=str(body.get("src_ip", "192.168.1.50")),
            dst_ip=str(body.get("dst_ip", "198.51.100.42")),
            src_port=int(body.get("src_port", 51420)),
            dst_port=int(body.get("dst_port", 443)),
            ttl=int(body.get("ttl", 64)),
            tcp_flags=str(body.get("tcp_flags", "PA")),
            seq=int(body.get("seq", 1000)),
            ack=int(body.get("ack", 1)),
            payload_text=str(body.get("payload_text", "")),
            payload_hex=str(body.get("payload_hex", "")),
            dns_query=str(body.get("dns_query", "")),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if body.get("clear_buffer"):
        STATE["crafted_buffer"] = []
    count = max(1, min(int(body.get("repeat", 1)), 50))
    interval = max(0.0, float(body.get("interval_sec", 1.0)))
    base_ts = time.time()
    for i in range(count):
        STATE["crafted_buffer"].append((base_ts + i * interval, pkt["frame_bytes"]))

    out_info: dict[str, Any] = {
        "protocol": pkt["protocol"],
        "length": pkt["length"],
        "ip_checksum": pkt["ip_checksum"],
        "src": pkt["src"],
        "dst": pkt["dst"],
        "frame_hex": pkt["frame_hex"],
        "buffer_count": len(STATE["crafted_buffer"]),
    }
    if body.get("save_pcap", True):
        ts = int(time.time() * 1000) % 1_000_000
        dest = DERIVED_DIR / f"crafted_capture_{ts}.pcap"
        write_pcap(STATE["crafted_buffer"], dest)
        STATE["active_files"]["pcap"] = str(dest)
        STATE["pcap"] = analyze_pcap(dest)
        out_info["derived_filename"] = dest.name
        out_info["download_url"] = f"/api/editor/download/{dest.name}"
        out_info["analysis"] = STATE["pcap"]
    return out_info


@app.post("/api/pcap/scenario")
def api_pcap_scenario(scenario: str = Query("beacon_and_dns_tunnel")) -> dict[str, Any]:
    res = generate_crafted_scenario_pcap(scenario)
    STATE["active_files"]["pcap"] = res["derived_file"]
    STATE["pcap"] = res["analysis"]
    return res


@app.post("/api/pcap/analyze")
async def api_pcap_analyze(request: Request) -> dict[str, Any]:
    dest = await _save_request_body(request, "capture.pcap")
    try:
        res = analyze_pcap(dest)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["active_files"]["pcap"] = str(dest)
    STATE["pcap"] = res
    return res


@app.post("/api/pcap/anonymize")
async def api_pcap_anonymize(request: Request) -> dict[str, Any]:
    body = await request.json()
    src = body.get("source_path") or STATE["active_files"].get("pcap")
    if not src or not Path(src).exists():
        raise HTTPException(status_code=400, detail="Generate or upload a .pcap first")
    try:
        res = anonymize_pcap(src, replace_src_ip=str(body.get("replace_src_ip", "10.0.0.10")), replace_dst_ip=str(body.get("replace_dst_ip", "10.0.0.20")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["active_files"]["pcap"] = res["derived_file"]
    STATE["pcap"] = res["analysis"]
    return res


# --- Dedicated Metadata Editor Studio Routes ---

@app.post("/api/metadata/sample")
def api_metadata_sample(kind: str = Query("jpeg")) -> dict[str, Any]:
    if kind == "jpeg":
        sample_jpg = create_sample_exif_jpeg(DEFAULT_CASE_DIR / "sample_gps_exif.jpg")
        STATE["active_files"]["metadata"] = str(sample_jpg)
        info = inspect_metadata(sample_jpg)
        STATE["metadata_report"] = info
        return info
    if not (DEFAULT_CASE_DIR / "suspect_photo.png").exists():
        generate_demo_case(DEFAULT_CASE_DIR)
    target = DEFAULT_CASE_DIR / ("sample_app.apk" if kind == "apk" else "suspect_photo.png")
    STATE["active_files"]["metadata"] = str(target)
    info = inspect_metadata(target)
    STATE["metadata_report"] = info
    return info


@app.post("/api/metadata/upload")
async def api_metadata_upload(request: Request) -> dict[str, Any]:
    dest = await _save_request_body(request, "document.jpg")
    try:
        res = inspect_metadata(dest)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["active_files"]["metadata"] = str(dest)
    STATE["metadata_report"] = res
    return res


@app.post("/api/metadata/edit")
async def api_metadata_edit(request: Request) -> dict[str, Any]:
    body = await request.json()
    src = body.get("file") or STATE["active_files"].get("metadata")
    if not src or not Path(src).exists():
        src = str(create_sample_exif_jpeg(DEFAULT_CASE_DIR / "sample_gps_exif.jpg"))
    try:
        lat = body.get("gps_lat")
        lon = body.get("gps_lon")
        res = edit_metadata(
            src,
            fields=body.get("fields"),
            gps_lat=float(lat) if lat not in (None, "") else None,
            gps_lon=float(lon) if lon not in (None, "") else None,
            strip_gps_only=bool(body.get("strip_gps_only", False)),
            strip_all=bool(body.get("strip_all", False)),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["active_files"]["metadata"] = res["derived_file"]
    STATE["metadata_report"] = res["after"]
    return res


# --- Live 2G-5G & eSIM Radio Lab Routes ---

@app.get("/api/radio/state")
def api_radio_state() -> dict[str, Any]:
    return read_live_radio_state()


@app.post("/api/radio/probe")
async def api_radio_probe(request: Request) -> dict[str, Any]:
    body = await request.json()
    return run_live_network_probe(
        host=str(body.get("host", "1.1.1.1")),
        port=int(body.get("port", 443)),
        count=int(body.get("count", 8)),
    )


@app.post("/api/radio/nr-sim")
async def api_radio_nr_sim(request: Request) -> dict[str, Any]:
    body = await request.json()
    return simulate_5g_nr_phy(
        scs_khz=int(body.get("scs_khz", 30)),
        bandwidth_mhz=int(body.get("bandwidth_mhz", 100)),
        modulation=str(body.get("modulation", "64QAM")),
        snr_db=float(body.get("snr_db", 22.0)),
        multipath_taps=int(body.get("multipath_taps", 3)),
    )


@app.post("/api/radio/bugreport")
async def api_radio_bugreport(request: Request) -> dict[str, Any]:
    dest = await _save_request_body(request, "bugreport.txt")
    try:
        res = parse_bugreport_radio(dest)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["bugreport"] = res
    return res


@app.post("/api/radio/esim")
async def api_radio_esim(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return inspect_esim_profile(
            activation_code=str(body.get("activation_code", "")),
            eid=str(body.get("eid", "")),
            probe_tls=bool(body.get("probe_tls", False)),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/radio/arfcn")
def api_radio_arfcn(nrarfcn: int = Query(632628)) -> dict[str, Any]:
    try:
        return decode_nr_arfcn(nrarfcn)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/radio/audit")
def api_radio_audit() -> dict[str, Any]:
    return audit_5g_posture(read_live_radio_state(), STATE.get("bugreport"))


# --- Static Binary Forensics Inspector (ELF / PE / Mach-O / DEX) ---

@app.post("/api/binary/sample")
def api_binary_sample(kind: str = Query("elf")) -> dict[str, Any]:
    try:
        sample = generate_sample_binary(kind, DEFAULT_CASE_DIR)
        rep = inspect_binary(sample)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["binary_report"] = rep
    STATE["active_files"]["binary_inspect"] = str(sample)
    return rep


@app.post("/api/binary/inspect")
async def api_binary_inspect(request: Request) -> dict[str, Any]:
    dest = await _save_request_body(request, "sample.bin")
    try:
        rep = inspect_binary(dest)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["binary_report"] = rep
    STATE["active_files"]["binary_inspect"] = str(dest)
    return rep


@app.post("/api/binary/inspect-path")
async def api_binary_inspect_path(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        target = _resolve_allowed_path(str(body.get("path", "")))
        rep = inspect_binary(target)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE["binary_report"] = rep
    STATE["active_files"]["binary_inspect"] = str(target)
    return rep


# --- Offline Local AI Helper Routes (Java 25 NEON GGUF) ---

@app.get("/api/ai/status")
def api_ai_status() -> dict[str, Any]:
    return get_ai_manager().status()


@app.post("/api/ai/selftest-model")
def api_ai_create_selftest() -> dict[str, Any]:
    p = create_tiny_selftest_gguf()
    return {"created": p.name, "size_bytes": p.stat().st_size, "status": get_ai_manager().status()}


@app.post("/api/ai/download")
async def api_ai_download(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return get_ai_manager().start_download(str(body.get("model_id", "")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai/load")
async def api_ai_load(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return get_ai_manager().load_model(str(body.get("filename", "")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai/unload")
def api_ai_unload() -> dict[str, Any]:
    get_ai_manager().unload()
    return {"loaded": False}


@app.post("/api/ai/chat")
async def api_ai_chat(request: Request) -> dict[str, Any]:
    body = await request.json()
    prompt = str(body.get("prompt", "")).strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt is required")
    system = str(body.get("system") or "You are a concise, accurate offline mobile DFIR, metadata, and 5G radio engineering assistant.")
    if body.get("attach_context", True):
        ctx = build_studio_context(STATE, read_live_radio_state())
        system = f"{system}\n\n{ctx}"
    try:
        return get_ai_manager().chat(
            prompt,
            system=system,
            max_tokens=int(body.get("max_tokens", 128)),
            temperature=float(body.get("temperature", 0.5)),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ai/copilot")
async def api_ai_copilot(request: Request) -> dict[str, Any]:
    body = await request.json()
    prompt = str(body.get("prompt", "")).strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt is required")
    try:
        return run_hybrid_copilot(
            prompt,
            STATE,
            run_demo_cb=api_run_demo,
            attach_context=bool(body.get("attach_context", True)),
            max_tokens=int(body.get("max_tokens", 160)),
            temperature=float(body.get("temperature", 0.4)),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- Authorized Crypto & Defensive Decoder Routes ---

@app.post("/api/crypto/encrypt")
async def api_crypto_encrypt(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        res = encrypt_bytes(
            str(body.get("plaintext", "")).encode("utf-8"),
            passphrase=str(body.get("passphrase", "")),
            algorithm=str(body.get("algorithm", "aes-256-gcm")),
        )
        res.pop("envelope_bytes", None)
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/crypto/decrypt")
async def api_crypto_decrypt(request: Request) -> dict[str, Any]:
    import base64
    body = await request.json()
    try:
        raw = base64.b64decode("".join(str(body.get("envelope_b64", "")).split()))
        res = decrypt_bytes(raw, passphrase=str(body.get("passphrase", "")))
        res.pop("plaintext_raw", None)
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/crypto/decode")
async def api_crypto_decode(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return run_decoder_transform(
            operation=str(body.get("operation", "b64_decode")),
            text_input=str(body.get("text", "")),
            key=str(body.get("key", "")),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/crypto/jwt")
async def api_crypto_jwt(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return inspect_jwt(str(body.get("token", "")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/crypto/x509")
async def api_crypto_x509(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return inspect_x509_pem(str(body.get("pem", "")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/crypto/pdf-decrypt")
async def api_crypto_pdf_decrypt(request: Request) -> dict[str, Any]:
    pwd = request.headers.get("x-pdf-password", "")
    dest = await _save_request_body(request, "protected.pdf")
    try:
        return decrypt_pdf_authorized(dest, password=pwd)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- YARA Scanner, Forensic Evidence Diff, Terminal (altsh) & Offline Playbook ---

@app.post("/api/yara/scan")
async def api_yara_scan(request: Request) -> dict[str, Any]:
    ctype = request.headers.get("content-type", "")
    if "application/json" in ctype:
        body = await request.json()
        target = body.get("path") or STATE["active_files"].get("binary")
        custom = str(body.get("custom_pattern", ""))
        if not target or not Path(target).exists():
            generate_demo_case(DEFAULT_CASE_DIR)
            target = str(DEFAULT_CASE_DIR / "evidence_disk.raw")
        try:
            return scan_yara_rules(target, custom_pattern=custom)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    dest = await _save_request_body(request, "yara_target.bin")
    custom = request.headers.get("x-yara-pattern", "")
    try:
        return scan_yara_rules(dest, custom_pattern=custom)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/diff")
async def api_evidence_diff(request: Request) -> dict[str, Any]:
    body = await request.json()
    try:
        return diff_evidence_files(str(body.get("file_a", "")), str(body.get("file_b", "")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/terminal/exec")
async def api_terminal_exec(request: Request) -> dict[str, Any]:
    body = await request.json()
    cmd = str(body.get("command", ""))
    return execute_studio_terminal(cmd, STATE, run_demo_cb=api_run_demo)


@app.get("/api/playbook")
def api_playbook() -> dict[str, Any]:
    return get_offline_playbook()


@app.get("/download/Antigravity-IDE-v1.0.0.apk")
def download_antigravity_apk() -> FileResponse:
    apk_path = (Path(__file__).resolve().parent.parent / "dist" / "Antigravity-IDE-v1.0.0.apk").resolve()
    if not apk_path.exists():
        raise HTTPException(status_code=404, detail="APK not built yet")
    return FileResponse(
        path=str(apk_path),
        filename="Antigravity-IDE-v1.0.0.apk",
        media_type="application/vnd.android.package-archive",
    )


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(UI_HTML_PATH.read_text(encoding="utf-8"))
