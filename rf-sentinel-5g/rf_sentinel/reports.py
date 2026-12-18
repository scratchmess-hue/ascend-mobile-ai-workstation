"""Headless-safe GeoJSON, CSV, KML, SVG & Standalone Interactive HTML Report Exporters."""

from __future__ import annotations

import csv
import html
import io
import json
from typing import Any


def export_geojson(timeline: list[dict[str, Any]], towers: list[dict[str, Any]]) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    coords: list[list[float]] = []

    for pt in timeline:
        lat = pt.get("smooth_lat") or pt.get("lat")
        lon = pt.get("smooth_lon") or pt.get("lon")
        if lat is None or lon is None:
            continue
        coords.append([float(lon), float(lat)])
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
                "properties": {
                    "kind": "ue_sample",
                    "timestamp_ms": pt.get("timestamp_ms"),
                    "rat": pt.get("rat"),
                    "pci": pt.get("pci"),
                    "band": pt.get("band"),
                    "rsrp_raw": pt.get("rsrp_raw"),
                    "rsrp_kalman": pt.get("rsrp_kalman"),
                    "sinr_raw": pt.get("sinr_raw"),
                    "speed_mps": pt.get("speed_mps"),
                },
            }
        )

    if len(coords) >= 2:
        features.insert(
            0,
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords},
                "properties": {"kind": "ue_trajectory", "point_count": len(coords)},
            },
        )

    for tw in towers:
        if tw.get("est_lat") is None or tw.get("est_lon") is None:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(tw["est_lon"]), float(tw["est_lat"])]},
                "properties": {
                    "kind": "estimated_tower",
                    "tower_key": tw.get("tower_key"),
                    "rat": tw.get("rat"),
                    "pci": tw.get("pci"),
                    "ci": tw.get("ci"),
                    "band": tw.get("band"),
                    "uncertainty_m": tw.get("uncertainty_m"),
                    "method": tw.get("method"),
                    "active": tw.get("active"),
                    "max_rsrp_dbm": tw.get("max_rsrp_dbm"),
                },
            }
        )

    return {"type": "FeatureCollection", "features": features}


def export_csv(timeline: list[dict[str, Any]]) -> str:
    cols = [
        "seq", "timestamp_ms", "source", "rat", "band", "ci", "pci",
        "rsrp_raw", "rsrp_kalman", "rsrq_db", "sinr_raw", "sinr_kalman",
        "ta_distance_m", "quality_score", "lat", "lon", "smooth_lat", "smooth_lon",
        "accuracy_m", "speed_mps", "heading_deg", "total_distance_m", "shannon_mbps", "doppler_hz",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for pt in timeline:
        writer.writerow(pt)
    return buf.getvalue()


def export_kml(timeline: list[dict[str, Any]], towers: list[dict[str, Any]]) -> str:
    coords_str = " ".join(
        f"{pt.get('smooth_lon') or pt.get('lon')},{pt.get('smooth_lat') or pt.get('lat')},0"
        for pt in timeline
        if (pt.get("smooth_lat") or pt.get("lat")) is not None and (pt.get("smooth_lon") or pt.get("lon")) is not None
    )
    placemarks = []
    for tw in towers:
        if tw.get("est_lat") is None or tw.get("est_lon") is None:
            continue
        name = html.escape(f"{tw.get('rat')} PCI {tw.get('pci')} ({tw.get('band')})")
        desc = html.escape(f"CI={tw.get('ci')} | Max RSRP={tw.get('max_rsrp_dbm')} dBm | Method={tw.get('method')} (+/-{tw.get('uncertainty_m')}m)")
        placemarks.append(
            f"<Placemark><name>{name}</name><description>{desc}</description>"
            f"<Point><coordinates>{tw['est_lon']},{tw['est_lat']},0</coordinates></Point></Placemark>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>RF Sentinel 5G Trace</name>\n'
        f'<Placemark><name>UE Trajectory</name><LineString><coordinates>{coords_str}</coordinates></LineString></Placemark>\n'
        + "\n".join(placemarks)
        + "\n</Document></kml>\n"
    )


def render_signal_svg(timeline: list[dict[str, Any]], width: int = 860, height: int = 280) -> str:
    """Zero-dependency pure-SVG dual-trace (Raw vs Kalman RSRP) chart."""
    pts = [p for p in timeline if p.get("rsrp_raw") is not None]
    if not pts:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#0b1220"/><text x="50%" y="50%" fill="#94a3b8" text-anchor="middle" font-family="monospace">No RF RSRP Samples Yet</text></svg>'

    pad_l, pad_r, pad_t, pad_b = 54, 20, 26, 32
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    y_min, y_max = -130.0, -50.0

    def map_x(idx: int) -> float:
        return pad_l + (idx / max(1, len(pts) - 1)) * plot_w

    def map_y(val: float) -> float:
        clamped = max(y_min, min(y_max, val))
        return pad_t + (1.0 - (clamped - y_min) / (y_max - y_min)) * plot_h

    raw_poly = " ".join(f"{map_x(i):.1f},{map_y(float(p['rsrp_raw'])):.1f}" for i, p in enumerate(pts))
    kal_poly = " ".join(
        f"{map_x(i):.1f},{map_y(float(p.get('rsrp_kalman') if p.get('rsrp_kalman') is not None else p['rsrp_raw'])):.1f}"
        for i, p in enumerate(pts)
    )

    grid_lines = []
    for dbm in (-120, -105, -90, -75, -60):
        yy = map_y(dbm)
        color = "#ef4444" if dbm == -105 else "#1e293b"
        dash = ' stroke-dasharray="4 4"' if dbm == -105 else ""
        grid_lines.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{width - pad_r}" y2="{yy:.1f}" stroke="{color}"{dash}/>')
        grid_lines.append(f'<text x="{pad_l - 8}" y="{yy + 4:.1f}" fill="#94a3b8" font-size="11" font-family="monospace" text-anchor="end">{dbm}</text>')

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        '<rect width="100%" height="100%" fill="#0b1220" rx="8"/>'
        + "".join(grid_lines)
        + f'<polyline fill="none" stroke="#38bdf8" stroke-opacity="0.45" stroke-width="1.5" points="{raw_poly}"/>'
        + f'<polyline fill="none" stroke="#34d399" stroke-width="2.5" points="{kal_poly}"/>'
        + f'<text x="{pad_l}" y="18" fill="#e2e8f0" font-size="12" font-family="monospace">RSRP (dBm): Raw (Cyan) vs Adaptive Kalman (Emerald) | -105 dBm Active Threshold</text>'
        + "</svg>"
    )


def export_html_report(timeline: list[dict[str, Any]], towers: list[dict[str, Any]], handovers: list[dict[str, Any]]) -> str:
    svg = render_signal_svg(timeline)
    tower_rows = "".join(
        f"<tr><td>{html.escape(str(t.get('rat')))}</td><td>{html.escape(str(t.get('band')))}</td>"
        f"<td>{t.get('pci')}</td><td>{t.get('ci')}</td><td>{t.get('max_rsrp_dbm')} dBm</td>"
        f"<td>{t.get('est_lat')}, {t.get('est_lon')}</td><td>{html.escape(str(t.get('method')))} (+/-{t.get('uncertainty_m')}m)</td>"
        f"<td>{'ACTIVE' if t.get('active') else 'INACTIVE'}</td></tr>"
        for t in towers
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>RF Sentinel 5G Field Report</title>
<style>
body{{background:#080d14;color:#e2e8f0;font-family:system-ui,sans-serif;margin:24px;}}
h1{{color:#38bdf8;margin-bottom:4px;}} table{{width:100%;border-collapse:collapse;margin-top:16px;font-size:13px;}}
th,td{{border:1px solid #1e293b;padding:8px;text-align:left;}} th{{background:#0f172a;color:#93c5fd;}}
</style></head><body>
<h1>RF Sentinel 5G — Drive-Test & Tower Localization Report</h1>
<p>Samples: {len(timeline)} | Localized Towers: {len(towers)} | Handovers/A3 Events: {len(handovers)}</p>
{svg}
<h2>Estimated Cell Towers</h2>
<table><thead><tr><th>RAT</th><th>Band</th><th>PCI</th><th>Cell ID</th><th>Max RSRP</th><th>Estimated Lat, Lon</th><th>Method</th><th>State</th></tr></thead>
<tbody>{tower_rows}</tbody></table>
</body></html>"""
