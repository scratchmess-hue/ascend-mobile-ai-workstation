"""FastAPI + WebSocket Real-Time RF Telemetry & 5G Engineering Workbench Server."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from .bands_3gpp import (
    freq_mhz_to_nrarfcn,
    nrarfcn_to_freq_mhz,
    resolve_gsm_arfcn,
    resolve_lte_earfcn,
    resolve_nr_arfcn,
    resolve_wcdma_uarfcn,
    unpack_cell_identity,
)
from .reports import export_csv, export_geojson, export_html_report, export_kml, render_signal_svg
from .rf_engineering import (
    compute_link_budget,
    convert_rf_units,
    fresnel_zone_analysis,
    fspl_db,
    nr_peak_throughput_mbps,
    pathloss_3gpp_38901,
    rf_exposure_icnirp,
    shannon_capacity_mbps,
)
from .storage import TelemetryStore
from .telemetry.manager import TelemetryManager
from .telemetry.replay import load_drive_log
from .tracker import RfSessionTracker

PKG_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PKG_DIR.parent
STATIC_INDEX = PKG_DIR / "static" / "index.html"
BRIDGE_APK = PROJECT_DIR / "android_bridge" / "dist" / "RF-Sentinel-Bridge-v1.0.0.apk"


class ModeRequest(BaseModel):
    mode: str = Field(..., pattern="^(auto|android_bridge|adb|sandbox|simulation)$")


class ImportLogRequest(BaseModel):
    content: str
    reset_before: bool = True


class LinkBudgetRequest(BaseModel):
    freq_mhz: float = 3500.0
    bandwidth_mhz: float = 100.0
    tx_power_dbm: float = 46.0
    tx_antenna_gain_dbi: float = 18.0
    tx_cable_loss_db: float = 1.5
    rx_antenna_gain_dbi: float = 0.0
    rx_noise_figure_db: float = 7.0
    required_sinr_db: float = 0.0
    body_penetration_shadow_margin_db: float = 18.0
    scenario: str = "UMa"
    los: bool = False
    distance_m: float = 500.0


class NrThroughputRequest(BaseModel):
    bandwidth_mhz: float = 100.0
    scs_khz: int = 30
    mimo_layers: int = 4
    modulation_order_qm: int = 8
    num_cc: int = 1
    tdd_dl_ratio: float = 0.75
    overhead: float = 0.14
    fr: str = "FR1"
    sinr_db: float = 20.0


class PathlossRequest(BaseModel):
    freq_mhz: float = 3500.0
    scenario: str = "UMa"
    h_bs_m: float = 25.0
    h_ut_m: float = 1.5
    max_distance_m: float = 3000.0


class FresnelRequest(BaseModel):
    distance_km: float = 5.0
    freq_mhz: float = 3500.0
    obstacle_pos_km: float | None = None
    obstacle_clearance_m: float | None = None


class BandLookupRequest(BaseModel):
    rat: str = "NR"
    arfcn: int | None = None
    freq_mhz: float | None = None
    ci: int | None = None


class ExposureRequest(BaseModel):
    eirp_dbm: float = 62.0
    distance_m: float = 20.0
    freq_mhz: float = 3500.0
    unit_dbm: float = -75.0


def create_app(
    db_path: str | Path | None = None,
    initial_mode: str = "auto",
    bridge_url: str = "http://127.0.0.1:8799",
) -> FastAPI:
    resolved_db = Path(db_path) if db_path else (PROJECT_DIR / "data" / "rf_sentinel.db")
    store = TelemetryStore(resolved_db)
    manager = TelemetryManager(bridge_url=bridge_url, mode=initial_mode)
    tracker = RfSessionTracker(active_threshold_dbm=-105.0)
    ws_clients: set[WebSocket] = set()
    poll_lock = asyncio.Lock()

    def _ingest_and_persist(refresh: bool = False) -> dict[str, Any]:
        frame = manager.sample(refresh=refresh)
        summary = tracker.ingest(frame)
        try:
            store.save_frame(frame)
            for tw in tracker.tower_estimates.values():
                store.upsert_tower(tw)
            for ev in summary.get("new_events") or []:
                store.save_handover(ev)
        except Exception:
            pass
        return summary

    async def _poll_loop() -> None:
        while True:
            try:
                if ws_clients:
                    async with poll_lock:
                        summary = await asyncio.to_thread(_ingest_and_persist, True)
                    payload = {
                        "type": "telemetry",
                        "summary": summary,
                        "dsp": tracker.dsp_analysis(),
                        "provider_status": manager.status(),
                    }
                    stale: list[WebSocket] = []
                    for ws in list(ws_clients):
                        try:
                            await ws.send_json(payload)
                        except Exception:
                            stale.append(ws)
                    for ws in stale:
                        ws_clients.discard(ws)
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(1.0)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Take initial hardware baseline sample on startup
        await asyncio.to_thread(_ingest_and_persist, False)
        task = asyncio.create_task(_poll_loop())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="RF Sentinel 5G", version="1.0.0", lifespan=lifespan)
    app.state.tracker = tracker
    app.state.manager = manager
    app.state.store = store

    @app.get("/", response_class=HTMLResponse)
    async def root() -> HTMLResponse:
        if STATIC_INDEX.exists():
            return HTMLResponse(STATIC_INDEX.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>RF Sentinel 5G</h1><p>Static UI missing.</p>")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "rf-sentinel-5g",
            "version": "1.0.0",
            "provider_status": manager.status(),
            "db_stats": store.stats(),
            "apk_available": BRIDGE_APK.exists(),
        }

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        return {
            "provider_status": manager.status(),
            "timeline_count": len(tracker.timeline),
            "tower_count": len(tracker.tower_estimates),
            "handover_count": len(tracker.handover_analyzer.events),
            "db_stats": store.stats(),
        }

    @app.post("/api/mode")
    async def set_mode(req: ModeRequest) -> dict[str, Any]:
        manager.set_mode(req.mode)
        tracker.reset()
        async with poll_lock:
            summary = await asyncio.to_thread(_ingest_and_persist, True)
        return {"ok": True, "mode": req.mode, "summary": summary, "provider_status": manager.status()}

    @app.post("/api/reset")
    async def reset_session() -> dict[str, Any]:
        tracker.reset()
        async with poll_lock:
            summary = await asyncio.to_thread(_ingest_and_persist, False)
        return {"ok": True, "summary": summary}

    @app.get("/api/sample")
    async def sample(refresh: bool = Query(default=True)) -> dict[str, Any]:
        async with poll_lock:
            summary = await asyncio.to_thread(_ingest_and_persist, refresh)
        return {
            "ok": True,
            "summary": summary,
            "dsp": tracker.dsp_analysis(),
            "provider_status": manager.status(),
        }

    @app.get("/api/state")
    async def state(limit: int = Query(default=240, ge=1, le=1200)) -> dict[str, Any]:
        return {
            "ok": True,
            "provider_status": manager.status(),
            "latest": tracker.latest_summary,
            "timeline": list(tracker.timeline)[-limit:],
            "towers": [t.to_dict() for t in tracker.tower_estimates.values()],
            "handovers": [e.to_dict() for e in tracker.handover_analyzer.events[-100:]],
            "dsp": tracker.dsp_analysis(),
            "db_stats": store.stats(),
        }

    @app.post("/api/import")
    async def import_log(req: ImportLogRequest) -> dict[str, Any]:
        try:
            frames = load_drive_log(req.content)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid CSV/JSONL log: {exc}") from exc
        if not frames:
            raise HTTPException(status_code=400, detail="No valid telemetry rows found in log.")
        if req.reset_before:
            tracker.reset()
        last_summary = {}
        for fr in frames:
            last_summary = tracker.ingest(fr)
            store.save_frame(fr)
        for tw in tracker.tower_estimates.values():
            store.upsert_tower(tw)
        return {
            "ok": True,
            "imported_frames": len(frames),
            "towers": len(tracker.tower_estimates),
            "handovers": len(tracker.handover_analyzer.events),
            "summary": last_summary,
        }

    @app.get("/api/bridge/apk")
    async def download_apk() -> FileResponse:
        if not BRIDGE_APK.exists():
            raise HTTPException(status_code=404, detail="Bridge APK not built yet.")
        return FileResponse(
            path=BRIDGE_APK,
            media_type="application/vnd.android.package-archive",
            filename="RF-Sentinel-Bridge-v1.0.0.apk",
        )

    @app.get("/api/export/geojson")
    async def exp_geojson() -> JSONResponse:
        data = export_geojson(list(tracker.timeline), [t.to_dict() for t in tracker.tower_estimates.values()])
        return JSONResponse(data)

    @app.get("/api/export/csv")
    async def exp_csv() -> PlainTextResponse:
        return PlainTextResponse(
            export_csv(list(tracker.timeline)),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=rf_sentinel_trace.csv"},
        )

    @app.get("/api/export/kml")
    async def exp_kml() -> Response:
        kml = export_kml(list(tracker.timeline), [t.to_dict() for t in tracker.tower_estimates.values()])
        return Response(
            content=kml,
            media_type="application/vnd.google-earth.kml+xml",
            headers={"Content-Disposition": "attachment; filename=rf_sentinel_trace.kml"},
        )

    @app.get("/api/export/svg")
    async def exp_svg() -> Response:
        svg = render_signal_svg(list(tracker.timeline))
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/api/export/html")
    async def exp_html() -> HTMLResponse:
        html_doc = export_html_report(
            list(tracker.timeline),
            [t.to_dict() for t in tracker.tower_estimates.values()],
            [e.to_dict() for e in tracker.handover_analyzer.events],
        )
        return HTMLResponse(
            html_doc,
            headers={"Content-Disposition": "attachment; filename=rf_sentinel_report.html"},
        )

    @app.post("/api/rf/link-budget")
    async def api_link_budget(req: LinkBudgetRequest) -> dict[str, Any]:
        return compute_link_budget(
            freq_mhz=req.freq_mhz,
            bandwidth_mhz=req.bandwidth_mhz,
            tx_power_dbm=req.tx_power_dbm,
            tx_antenna_gain_dbi=req.tx_antenna_gain_dbi,
            tx_cable_loss_db=req.tx_cable_loss_db,
            rx_antenna_gain_dbi=req.rx_antenna_gain_dbi,
            rx_noise_figure_db=req.rx_noise_figure_db,
            required_sinr_db=req.required_sinr_db,
            body_penetration_shadow_margin_db=req.body_penetration_shadow_margin_db,
            scenario=req.scenario,
            los=req.los,
            distance_m=req.distance_m,
        )

    @app.post("/api/rf/nr-throughput")
    async def api_nr_throughput(req: NrThroughputRequest) -> dict[str, Any]:
        peak = nr_peak_throughput_mbps(
            bandwidth_mhz=req.bandwidth_mhz,
            scs_khz=req.scs_khz,
            mimo_layers=req.mimo_layers,
            modulation_order_qm=req.modulation_order_qm,
            num_cc=req.num_cc,
            tdd_dl_ratio=req.tdd_dl_ratio,
            overhead=req.overhead,
            fr=req.fr,
        )
        peak["shannon_capacity_mbps"] = shannon_capacity_mbps(
            req.bandwidth_mhz * req.num_cc, req.sinr_db, mimo_layers=req.mimo_layers
        )
        return peak

    @app.post("/api/rf/pathloss")
    async def api_pathloss(req: PathlossRequest) -> dict[str, Any]:
        dists = [int(round(20 + (req.max_distance_m - 20) * i / 24)) for i in range(25)]
        return {
            "distances_m": dists,
            "fspl_db": [fspl_db(d, req.freq_mhz) for d in dists],
            "los_db": [pathloss_3gpp_38901(d, req.freq_mhz, req.scenario, True, req.h_bs_m, req.h_ut_m) for d in dists],
            "nlos_db": [pathloss_3gpp_38901(d, req.freq_mhz, req.scenario, False, req.h_bs_m, req.h_ut_m) for d in dists],
        }

    @app.post("/api/rf/fresnel")
    async def api_fresnel(req: FresnelRequest) -> dict[str, Any]:
        return fresnel_zone_analysis(
            distance_km=req.distance_km,
            freq_mhz=req.freq_mhz,
            obstacle_pos_km=req.obstacle_pos_km,
            obstacle_clearance_m=req.obstacle_clearance_m,
        )

    @app.post("/api/rf/band-lookup")
    async def api_band_lookup(req: BandLookupRequest) -> dict[str, Any]:
        rat = req.rat.upper()
        out: dict[str, Any] = {"rat": rat}
        if req.arfcn is not None:
            if "NR" in rat or "5G" in rat:
                out.update(resolve_nr_arfcn(req.arfcn))
            elif "LTE" in rat:
                out.update(resolve_lte_earfcn(req.arfcn))
            elif "WCDMA" in rat:
                out.update(resolve_wcdma_uarfcn(req.arfcn))
            elif "GSM" in rat:
                out.update(resolve_gsm_arfcn(req.arfcn))
        elif req.freq_mhz is not None and ("NR" in rat or "5G" in rat):
            arf = freq_mhz_to_nrarfcn(req.freq_mhz)
            out["arfcn"] = arf
            if arf is not None:
                out.update(resolve_nr_arfcn(arf))
        if req.ci is not None:
            node_id, sec_id = unpack_cell_identity(rat, req.ci)
            out["node_id"] = node_id
            out["sector_id"] = sec_id
        return out

    @app.post("/api/rf/exposure")
    async def api_exposure(req: ExposureRequest) -> dict[str, Any]:
        res = rf_exposure_icnirp(req.eirp_dbm, req.distance_m, req.freq_mhz)
        res["units"] = convert_rf_units(req.unit_dbm)
        return res

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        await websocket.accept()
        ws_clients.add(websocket)
        try:
            await websocket.send_json(
                {
                    "type": "init",
                    "summary": tracker.latest_summary,
                    "timeline": list(tracker.timeline)[-200:],
                    "towers": [t.to_dict() for t in tracker.tower_estimates.values()],
                    "handovers": [e.to_dict() for e in tracker.handover_analyzer.events[-50:]],
                    "dsp": tracker.dsp_analysis(),
                    "provider_status": manager.status(),
                }
            )
            while True:
                msg = await websocket.receive_text()
                if msg == "ping":
                    await websocket.send_text("pong")
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            ws_clients.discard(websocket)

    return app
