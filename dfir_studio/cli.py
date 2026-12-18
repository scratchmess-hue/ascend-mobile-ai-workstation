"""Pocket DFIR Studio CLI — run GPU forensics, benchmarks, and web UI from terminal."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from dfir_studio.android_triage import analyze_apk_archive, build_super_timeline
from dfir_studio.carver import analyze_binary_image
from dfir_studio.gpu_engine import get_gpu_engine
from dfir_studio.image_forensics import analyze_image
from dfir_studio.sample_case import DEFAULT_CASE_DIR, generate_demo_case
from dfir_studio.sqlite_forensics import analyze_sqlite_database
from dfir_studio.telemetry import snapshot_telemetry


app = typer.Typer(help="Pocket DFIR Studio — Snapdragon 7s Gen 2 & Adreno 710 Mobile Forensics Suite")
console = Console()


@app.command()
def info() -> None:
    """Show Adreno 710 GPU compute status and Snapdragon 7s Gen 2 SoC telemetry."""
    gpu = get_gpu_engine().info
    tel = snapshot_telemetry()
    console.print(Panel.fit(json.dumps({"gpu": gpu, "telemetry": tel}, indent=2), title="Pocket DFIR Studio — Hardware Profile"))


@app.command()
def demo(
    cpu_compare: bool = typer.Option(True, help="Benchmark Adreno 710 GPU vs Cortex-A78 big & Cortex-A55 LITTLE CPU"),
    out_json: Optional[Path] = typer.Option(None, help="Optional path to write full JSON report"),
) -> None:
    """Generate synthetic forensic evidence and run the complete CPU+GPU DFIR pipeline."""
    console.print("[bold cyan]1. Generating synthetic DFIR challenge case...[/bold cyan]")
    case = generate_demo_case(DEFAULT_CASE_DIR)
    files = case["files"]

    console.print("[bold cyan]2. Running Adreno 710 GPU Entropy + Multi-Core File Carver...[/bold cyan]")
    carve_rep = analyze_binary_image(
        files["disk_image"],
        carve_out_dir=Path(case["case_dir"]) / "carved",
        run_cpu_compare=cpu_compare,
    )

    console.print("[bold cyan]3. Running Adreno 710 GPU Image Stego & Splice Forensics...[/bold cyan]")
    img_rep = analyze_image(files["suspect_photo"], include_preview_uris=False)

    console.print("[bold cyan]4. Running SQLite B-Tree / Freelist / WAL Deleted-Record Carver...[/bold cyan]")
    sql_rep = analyze_sqlite_database(files["sqlite_db"])

    console.print("[bold cyan]5. Running Android APK Static + GPU Entropy Triage...[/bold cyan]")
    apk_rep = analyze_apk_archive(files["sample_apk"])

    timeline = build_super_timeline(carve_rep, sql_rep, img_rep, apk_rep)

    # Pretty summary table
    t = Table(title="Pocket DFIR Studio — Demo Case Summary")
    t.add_column("Module", style="bold cyan")
    t.add_column("Accelerator", style="magenta")
    t.add_column("Key Finding", style="green")
    t.add_column("Speed", style="yellow")

    bm = carve_rep["benchmark"]
    speed_str = f"{bm['gpu_ms']} ms ({bm['gpu_mb_s']} MB/s)"
    if "speedup_vs_big" in bm:
        speed_str += f" | {bm['speedup_vs_big']}x vs A78, {bm['speedup_vs_little']}x vs A55"
    t.add_row(
        "Disk Entropy & Carver",
        "Adreno 710 + A78",
        f"{carve_rep['carving']['total_carved']} carved files, {len(carve_rep['hidden_containers'])} hidden container(s)",
        speed_str,
    )
    t.add_row(
        "Image Stego & Splice",
        "Adreno 710 GLES 3.2",
        f"Stego={img_rep['steganography']['stego_detected']}, {img_rep['splice_analysis']['anomalous_tile_count']} splice tiles",
        f"{img_rep['gpu_compute']['elapsed_ms']} ms (GPU)",
    )
    t.add_row(
        "SQLite Deleted Carver",
        "ARMv8 CPU",
        f"{sql_rep['recovered_deleted_count']} deleted/WAL records recovered (live={sum(x.get('row_count',0) for x in sql_rep['live_tables'])})",
        f"{sql_rep['elapsed_ms']} ms",
    )
    t.add_row(
        "Android APK Triage",
        "Adreno 710 + ARMv8",
        f"Risk {apk_rep['risk_score']}/100 | {len(apk_rep['permissions'])} perms | {len(apk_rep['iocs']['urls'])} URLs | {len(apk_rep['native_libs'])} .so",
        f"{apk_rep['elapsed_ms']} ms",
    )
    console.print(t)

    if img_rep["steganography"].get("extracted_lsb_payload"):
        console.print(f"[bold red]Recovered LSB Payload:[/bold red] {img_rep['steganography']['extracted_lsb_payload']}")
    for hc in carve_rep["hidden_containers"]:
        console.print(f"[bold red]Hidden High-Entropy Region:[/bold red] 0x{hc['offset']:x} ({hc['size_bytes']//1024} KB, H={hc['avg_entropy']}, chi2={hc['avg_chi2']})")
    if sql_rep["recovered_deleted"]:
        console.print("[bold yellow]Top Recovered Deleted SQLite Artifacts:[/bold yellow]")
        for rec in sql_rep["recovered_deleted"][:5]:
            console.print(f"  - [dim]({rec['source']} p.{rec['page']})[/dim] {rec['text'][:120]}")

    if out_json:
        out_json.write_text(
            json.dumps({"carve": carve_rep, "image": img_rep, "sqlite": sql_rep, "apk": apk_rep, "timeline": timeline}, indent=2),
            encoding="utf-8",
        )
        console.print(f"[green]Saved JSON report to {out_json}[/green]")


@app.command()
def binary(
    file_path: Optional[Path] = typer.Argument(None, help="Path to ELF, PE, Mach-O, or DEX binary"),
    sample: Optional[str] = typer.Option(None, help="Generate & inspect a sample binary: elf | pe | macho"),
) -> None:
    """Statically inspect ELF, PE32/PE32+, Mach-O, or DEX binaries with Adreno 710 entropy."""
    from dfir_studio.binary_inspector import generate_sample_binary, inspect_binary

    target = generate_sample_binary(sample, DEFAULT_CASE_DIR) if sample else file_path
    if not target:
        console.print("[red]Provide a file path or --sample elf|pe|macho[/red]")
        raise typer.Exit(1)
    rep = inspect_binary(target)
    console.print(Panel.fit(json.dumps({k: v for k, v in rep.items() if k != "strings_and_iocs"}, indent=2), title=f"Binary Inspector — {rep['filename']}"))


@app.command()
def radio(
    nrarfcn: Optional[int] = typer.Option(None, help="Decode 3GPP TS 38.104 NR-ARFCN (e.g. 632628)"),
    esim_lpa: Optional[str] = typer.Option(None, help="Parse GSMA SGP.22 LPA activation string"),
    eid: str = typer.Option("", help="Validate 32-digit eUICC EID"),
) -> None:
    """Inspect live 2G-5G/eSIM state, decode 5G NR-ARFCN, or validate GSMA SGP.22 eSIM profiles."""
    from dfir_studio.radio_5g import audit_5g_posture, decode_nr_arfcn, inspect_esim_profile, read_live_radio_state

    if nrarfcn is not None:
        console.print(Panel.fit(json.dumps(decode_nr_arfcn(nrarfcn), indent=2), title=f"3GPP NR-ARFCN {nrarfcn}"))
        return
    if esim_lpa or eid:
        console.print(Panel.fit(json.dumps(inspect_esim_profile(esim_lpa or "", eid), indent=2), title="GSMA SGP.22 eSIM Inspector"))
        return
    st = read_live_radio_state()
    aud = audit_5g_posture(st)
    console.print(Panel.fit(json.dumps({"radio": st, "audit": aud}, indent=2), title="Live 5G & eSIM Radio State"))


@app.command()
def doctor() -> None:
    """Verify every Pocket DFIR Studio subsystem (Adreno 710 GPU, Java 25 NEON, Binary, 5G, Crypto, AI)."""
    from dfir_studio.binary_inspector import generate_sample_binary, inspect_binary
    from dfir_studio.crypto_decoder import decrypt_bytes, encrypt_bytes
    from dfir_studio.offline_ai import create_tiny_selftest_gguf, get_ai_manager
    from dfir_studio.radio_5g import decode_nr_arfcn, read_live_radio_state

    t = Table(title="Pocket DFIR Studio v3.0 — System Doctor")
    t.add_column("Subsystem", style="bold cyan")
    t.add_column("Status", style="green")
    t.add_column("Details", style="white")

    gpu = get_gpu_engine()
    t.add_row("Adreno 710 GPU", "OK" if gpu.available else "CPU FALLBACK", str(gpu.info.get("renderer")))

    enc = encrypt_bytes(b"doctor-ok", "pass", "aes-256-gcm")
    dec = decrypt_bytes(enc["envelope_bytes"], "pass")
    t.add_row("ARMv8 HW Crypto", "OK" if dec["plaintext_utf8"] == "doctor-ok" else "FAIL", f"AES-256-GCM {enc['elapsed_ms']} ms")

    pe = inspect_binary(generate_sample_binary("pe", DEFAULT_CASE_DIR))
    t.add_row("Binary Inspector", "OK" if pe["format"] == "PE32+" else "FAIL", f"{pe['format']} imphash={pe['imphash']}")

    ar = decode_nr_arfcn(632628)
    rd = read_live_radio_state()
    t.add_row("5G & eSIM Radio", "OK", f"Slot0={rd['slots'][0]['generation']} | NR-ARFCN 632628={ar['frequency_mhz']} MHz")

    mgr = get_ai_manager()
    p = create_tiny_selftest_gguf()
    ld = mgr.load_model(p.name)
    ch = mgr.chat("hello dfir", max_tokens=8, temperature=0.1)
    mgr.unload()
    t.add_row("Java 25 NEON AI", "OK" if ch.get("status") == "ok" else "FAIL", f"{ld['meta']['simd_lanes']}-lane SIMD @ {ch['tok_per_sec']} tok/s")

    console.print(t)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host (use 0.0.0.0 for LAN access)"),
    port: int = typer.Option(8787, help="Bind port"),
) -> None:
    """Launch the Pocket DFIR Studio FastAPI mobile web dashboard."""
    import uvicorn

    console.print(f"[bold green]Pocket DFIR Studio v3.0 running at http://{host}:{port}[/bold green]")
    uvicorn.run("dfir_studio.app:app", host=host, port=port, workers=1, log_level="info")


if __name__ == "__main__":
    app()
