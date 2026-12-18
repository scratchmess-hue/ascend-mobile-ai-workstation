"""Rich CLI for RF Sentinel 5G — Cell Tracing, Live Server & 5G Engineering Calculators."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from .bands_3gpp import resolve_lte_earfcn, resolve_nr_arfcn, unpack_cell_identity
from .reports import export_csv, export_geojson, export_html_report, export_kml
from .rf_engineering import compute_link_budget, fresnel_zone_analysis, nr_peak_throughput_mbps
from .server import create_app
from .telemetry.manager import TelemetryManager
from .tracker import RfSessionTracker

app = typer.Typer(name="rf-sentinel", help="RF Sentinel 5G — Cellular & Radio Engineering Telemetry Toolkit")
console = Console()


@app.command()
def probe(
    mode: str = typer.Option("auto", help="auto | android_bridge | adb | sandbox | simulation"),
    samples: int = typer.Option(3, min=1, max=100, help="Number of sequential samples to capture"),
) -> None:
    """Probe live hardware cellular & GNSS telemetry right from terminal."""
    mgr = TelemetryManager(mode=mode)
    tracker = RfSessionTracker()
    console.print(f"[bold cyan]Provider Status:[/bold cyan] {mgr.status()}")
    for _ in range(samples):
        frame = mgr.sample(refresh=True)
        summary = tracker.ingest(frame)
        pt = summary["point"]
        console.print(
            f"[green]#{frame.seq}[/green] src={frame.source} hw={frame.hardware_verified} "
            f"op='{frame.operator_name}' RAT={pt['rat']} PCI={pt['pci']} "
            f"RSRP={pt['rsrp_raw']} (Kalman={pt['rsrp_kalman']}) SINR={pt['sinr_raw']} "
            f"Loc=({pt['smooth_lat']}, {pt['smooth_lon']}) Cells={pt['total_cells']}"
        )
        for w in frame.warnings:
            console.print(f"  [yellow]Note:[/yellow] {w}")


@app.command()
def server(
    host: str = typer.Option("127.0.0.1", help="Bind host (127.0.0.1 recommended)"),
    port: int = typer.Option(8798, help="HTTP/WebSocket server port"),
    mode: str = typer.Option("auto", help="Initial telemetry mode"),
) -> None:
    """Start the live RF Sentinel 5G Web Workbench & Geo-Map Server."""
    console.print(f"[bold cyan]RF Sentinel 5G Workbench[/bold cyan] starting on http://{host}:{port} (mode={mode})")
    fastapi_app = create_app(initial_mode=mode)
    uvicorn.run(fastapi_app, host=host, port=port, log_level="info")


@app.command()
def trace(
    mode: str = typer.Option("auto", help="auto | android_bridge | adb | sandbox | simulation"),
    samples: int = typer.Option(20, min=1, max=500),
    out_dir: Path = typer.Option(Path("reports"), help="Output directory for GeoJSON/CSV/KML/HTML reports"),
) -> None:
    """Capture a drive-test trace, run DSP + multilateration, and export GeoJSON/CSV/KML/HTML."""
    mgr = TelemetryManager(mode=mode)
    tracker = RfSessionTracker()
    for _ in range(samples):
        tracker.ingest(mgr.sample(refresh=True))

    out_dir.mkdir(parents=True, exist_ok=True)
    tl = list(tracker.timeline)
    tw = [t.to_dict() for t in tracker.tower_estimates.values()]
    ho = [e.to_dict() for e in tracker.handover_analyzer.events]

    (out_dir / "trace.geojson").write_text(json.dumps(export_geojson(tl, tw), indent=2), encoding="utf-8")
    (out_dir / "trace.csv").write_text(export_csv(tl), encoding="utf-8")
    (out_dir / "trace.kml").write_text(export_kml(tl, tw), encoding="utf-8")
    (out_dir / "report.html").write_text(export_html_report(tl, tw, ho), encoding="utf-8")

    tbl = Table(title=f"RF Sentinel 5G Trace Summary ({len(tl)} samples)")
    tbl.add_column("Tower Key")
    tbl.add_column("RAT / Band")
    tbl.add_column("PCI")
    tbl.add_column("Max RSRP")
    tbl.add_column("Estimated Location")
    tbl.add_column("Method")
    for t in tw:
        tbl.add_row(
            str(t["tower_key"]),
            f"{t['rat']} {t['band']}",
            str(t["pci"]),
            f"{t['max_rsrp_dbm']} dBm",
            f"{t['est_lat']}, {t['est_lon']}",
            f"{t['method']} (+/-{t['uncertainty_m']}m)",
        )
    console.print(tbl)
    console.print(f"[green]Reports exported to {out_dir.resolve()}[/green]")


@app.command()
def calc(
    freq_mhz: float = typer.Option(3500.0, help="Carrier frequency in MHz"),
    bw_mhz: float = typer.Option(100.0, help="Channel bandwidth in MHz"),
    distance_m: float = typer.Option(600.0, help="Link distance in meters"),
    nrarfcn: Optional[int] = typer.Option(None, help="Optional NR-ARFCN to decode"),
    earfcn: Optional[int] = typer.Option(None, help="Optional LTE EARFCN to decode"),
    ci: Optional[int] = typer.Option(None, help="Optional Cell Identity to unpack"),
) -> None:
    """Run 5G NR / LTE RF engineering calculations from CLI."""
    lb = compute_link_budget(freq_mhz=freq_mhz, bandwidth_mhz=bw_mhz, distance_m=distance_m)
    nr = nr_peak_throughput_mbps(bandwidth_mhz=bw_mhz, scs_khz=30 if freq_mhz >= 2300 else 15)
    fr = fresnel_zone_analysis(distance_km=max(0.1, distance_m / 1000.0), freq_mhz=freq_mhz)
    out = {"link_budget": lb, "nr_peak_throughput": nr, "fresnel": fr}
    if nrarfcn is not None:
        out["nrarfcn"] = resolve_nr_arfcn(nrarfcn)
    if earfcn is not None:
        out["earfcn"] = resolve_lte_earfcn(earfcn)
    if ci is not None:
        out["ci_unpacked"] = unpack_cell_identity("LTE" if earfcn is not None else "NR", ci)
    console.print_json(data=out)


if __name__ == "__main__":
    app()
