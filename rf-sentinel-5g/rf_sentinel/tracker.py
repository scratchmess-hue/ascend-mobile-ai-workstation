"""Stateful real-time RF & 5G NR Cell Tower Tracing Engine."""

from __future__ import annotations

from collections import deque
from typing import Any

from .dsp import (
    AdaptiveKalman1D,
    HandoverAnalyzer,
    decompose_fading,
    doppler_metrics,
    hampel_filter,
    is_tower_active,
    savitzky_golay,
)
from .geo import TowerObservation, TrajectoryKalman2D, estimate_tower_location, initial_bearing_deg
from .models import HandoverEvent, TelemetryFrame, TowerEstimate
from .rf_engineering import analyze_pci_plan, shannon_capacity_mbps


class RfSessionTracker:
    """Ingests TelemetryFrames, filters RF signals, tracks UE movement, detects handovers & localizes towers."""

    def __init__(self, active_threshold_dbm: float = -105.0, max_points: int = 1200) -> None:
        self.active_threshold_dbm = active_threshold_dbm
        self.max_points = max_points
        self.rsrp_kalman = AdaptiveKalman1D(process_var=0.4, meas_var=4.5)
        self.sinr_kalman = AdaptiveKalman1D(process_var=0.5, meas_var=3.0)
        self.handover_analyzer = HandoverAnalyzer()
        self.traj_kalman: TrajectoryKalman2D | None = None

        self.timeline: deque[dict[str, Any]] = deque(maxlen=max_points)
        self.tower_obs: dict[str, list[TowerObservation]] = {}
        self.tower_meta: dict[str, dict[str, Any]] = {}
        self.tower_estimates: dict[str, TowerEstimate] = {}
        self.latest_frame: TelemetryFrame | None = None
        self.latest_summary: dict[str, Any] = {}

    def reset(self) -> None:
        self.rsrp_kalman = AdaptiveKalman1D(process_var=0.4, meas_var=4.5)
        self.sinr_kalman = AdaptiveKalman1D(process_var=0.5, meas_var=3.0)
        self.handover_analyzer = HandoverAnalyzer()
        self.traj_kalman = None
        self.timeline.clear()
        self.tower_obs.clear()
        self.tower_meta.clear()
        self.tower_estimates.clear()
        self.latest_frame = None
        self.latest_summary = {}

    def ingest(self, frame: TelemetryFrame) -> dict[str, Any]:
        self.latest_frame = frame
        loc = frame.location
        smooth_lat = loc.lat
        smooth_lon = loc.lon
        speed_mps = loc.speed_mps or 0.0
        heading_deg = loc.bearing_deg or 0.0
        total_dist_m = 0.0

        if loc.available and loc.lat is not None and loc.lon is not None:
            if self.traj_kalman is None:
                self.traj_kalman = TrajectoryKalman2D(loc.lat, loc.lon)
            k_pos = self.traj_kalman.update(loc.lat, loc.lon, loc.accuracy_m, frame.timestamp_ms)
            smooth_lat = k_pos["smooth_lat"]
            smooth_lon = k_pos["smooth_lon"]
            if loc.speed_mps is None or loc.speed_mps == 0.0:
                speed_mps = k_pos["speed_mps"]
            if loc.bearing_deg is None or loc.bearing_deg == 0.0:
                heading_deg = k_pos["heading_deg"]
            total_dist_m = k_pos["total_distance_m"]

        srv = frame.serving_cell
        raw_rsrp = srv.rsrp_dbm if srv else None
        raw_sinr = srv.sinr_db if srv else None

        rsrp_step = self.rsrp_kalman.update(raw_rsrp, frame.timestamp_ms) if raw_rsrp is not None else None
        sinr_step = self.sinr_kalman.update(raw_sinr, frame.timestamp_ms) if raw_sinr is not None else None

        neighbors_dict = [c.to_dict() for c in frame.cells if srv is None or c.cell_key != srv.cell_key]
        new_events = self.handover_analyzer.process(
            timestamp_ms=frame.timestamp_ms,
            serving_key=srv.cell_key if srv else None,
            serving_pci=srv.pci if srv else None,
            serving_rat=srv.rat if srv else frame.rat_label,
            serving_rsrp=raw_rsrp,
            neighbors=neighbors_dict,
            lat=smooth_lat,
            lon=smooth_lon,
        )

        # Accumulate tower observations & solve localization
        for c in frame.cells:
            key = c.cell_key
            self.tower_meta[key] = {
                "rat": c.rat,
                "mcc": c.mcc,
                "mnc": c.mnc,
                "ci": c.ci,
                "node_id": c.gnb_id if c.gnb_id is not None else c.enb_id,
                "sector_id": c.sector_id,
                "pci": c.pci,
                "tac": c.tac,
                "band": c.band,
                "dl_freq_mhz": c.dl_freq_mhz,
                "last_rsrp_dbm": c.rsrp_dbm,
                "last_seen_ms": frame.timestamp_ms,
            }
            if smooth_lat is not None and smooth_lon is not None and c.rsrp_dbm is not None:
                obs_list = self.tower_obs.setdefault(key, [])
                obs_list.append(
                    TowerObservation(
                        lat=smooth_lat,
                        lon=smooth_lon,
                        rsrp_dbm=c.rsrp_dbm,
                        ta_distance_m=c.ta_distance_m,
                        timestamp_ms=frame.timestamp_ms,
                    )
                )
                if len(obs_list) > 300:
                    del obs_list[: len(obs_list) - 300]

            obs_for_key = self.tower_obs.get(key, [])
            if obs_for_key:
                geo_est = estimate_tower_location(obs_for_key)
                rsrps = [o.rsrp_dbm for o in obs_for_key]
                est_lat = geo_est["lat"]
                est_lon = geo_est["lon"]
                az_est = None
                if est_lat is not None and est_lon is not None and smooth_lat is not None and smooth_lon is not None:
                    az_est = round(initial_bearing_deg(float(est_lat), float(est_lon), smooth_lat, smooth_lon), 1)
                self.tower_estimates[key] = TowerEstimate(
                    tower_key=key,
                    rat=c.rat,
                    mcc=c.mcc,
                    mnc=c.mnc,
                    ci=c.ci,
                    node_id=c.gnb_id if c.gnb_id is not None else c.enb_id,
                    sector_id=c.sector_id,
                    pci=c.pci,
                    tac=c.tac,
                    band=c.band,
                    dl_freq_mhz=c.dl_freq_mhz,
                    est_lat=float(est_lat) if est_lat is not None else None,
                    est_lon=float(est_lon) if est_lon is not None else None,
                    uncertainty_m=float(geo_est["uncertainty_m"]),
                    method=str(geo_est["method"]),
                    sample_count=len(obs_for_key),
                    max_rsrp_dbm=round(max(rsrps), 1),
                    mean_rsrp_dbm=round(sum(rsrps) / len(rsrps), 1),
                    last_rsrp_dbm=c.rsrp_dbm,
                    active=is_tower_active(c.rsrp_dbm, self.active_threshold_dbm),
                    last_seen_ms=frame.timestamp_ms,
                    estimated_azimuth_deg=az_est,
                )
            else:
                # Modem-attached / no-RSRP cell metadata fallback
                self.tower_estimates[key] = TowerEstimate(
                    tower_key=key,
                    rat=c.rat,
                    mcc=c.mcc,
                    mnc=c.mnc,
                    ci=c.ci,
                    node_id=c.gnb_id if c.gnb_id is not None else c.enb_id,
                    sector_id=c.sector_id,
                    pci=c.pci,
                    tac=c.tac,
                    band=c.band,
                    dl_freq_mhz=c.dl_freq_mhz,
                    est_lat=smooth_lat,
                    est_lon=smooth_lon,
                    uncertainty_m=5000.0,
                    method="coarse_region" if smooth_lat is not None else "unlocalized",
                    sample_count=1,
                    max_rsrp_dbm=c.rsrp_dbm,
                    mean_rsrp_dbm=c.rsrp_dbm,
                    last_rsrp_dbm=c.rsrp_dbm,
                    active=c.active,
                    last_seen_ms=frame.timestamp_ms,
                )

        # Compute DSP & physical layer derived metrics
        freq_mhz = (srv.dl_freq_mhz if srv and srv.dl_freq_mhz else None) or 1800.0
        bw_mhz = (srv.bandwidth_mhz if srv and srv.bandwidth_mhz else None) or (100.0 if (srv and "NR" in srv.rat) else 20.0)
        doppler = doppler_metrics(speed_mps, freq_mhz)
        shannon_mbps = (
            shannon_capacity_mbps(bw_mhz, raw_sinr, mimo_layers=4 if (srv and "NR" in srv.rat) else 2)
            if raw_sinr is not None
            else None
        )

        point = {
            "seq": frame.seq,
            "timestamp_ms": frame.timestamp_ms,
            "source": frame.source,
            "rat": srv.rat if srv else frame.rat_label,
            "pci": srv.pci if srv else None,
            "ci": srv.ci if srv else None,
            "band": srv.band if srv else "",
            "rsrp_raw": raw_rsrp,
            "rsrp_kalman": rsrp_step.filtered if rsrp_step else None,
            "rsrp_slope": rsrp_step.slope_per_sec if rsrp_step else None,
            "rsrp_anomaly": rsrp_step.is_anomaly if rsrp_step else False,
            "rsrq_db": srv.rsrq_db if srv else None,
            "sinr_raw": raw_sinr,
            "sinr_kalman": sinr_step.filtered if sinr_step else None,
            "ta_distance_m": srv.ta_distance_m if srv else None,
            "quality_score": srv.quality_score if srv else 0.0,
            "lat": loc.lat,
            "lon": loc.lon,
            "smooth_lat": smooth_lat,
            "smooth_lon": smooth_lon,
            "accuracy_m": loc.accuracy_m,
            "speed_mps": speed_mps,
            "heading_deg": heading_deg,
            "total_distance_m": total_dist_m,
            "shannon_mbps": shannon_mbps,
            "doppler_hz": doppler["max_doppler_hz"],
            "active_cells": sum(1 for c in frame.cells if c.active),
            "total_cells": len(frame.cells),
        }
        self.timeline.append(point)

        pci_audit = analyze_pci_plan([c.to_dict() for c in frame.cells])
        self.latest_summary = {
            "point": point,
            "frame": frame.to_dict(),
            "doppler": doppler,
            "pci_audit": pci_audit,
            "new_events": [e.to_dict() for e in new_events],
            "towers": [t.to_dict() for t in self.tower_estimates.values()],
            "handovers": [e.to_dict() for e in self.handover_analyzer.events[-50:]],
        }
        return self.latest_summary

    def dsp_analysis(self) -> dict[str, Any]:
        """Run batch Hampel + Savitzky-Golay + Fading Decomposition across timeline RSRP."""
        pts = list(self.timeline)
        rsrps = [p["rsrp_raw"] for p in pts if p.get("rsrp_raw") is not None]
        if not rsrps:
            return {"count": 0, "hampel": [], "outliers": [], "savgol": [], "fading": {}}
        h_clean, outliers = hampel_filter(rsrps)
        sg = savitzky_golay(h_clean, window=7, poly_order=2)
        fading = decompose_fading(h_clean, slow_window=9)
        return {
            "count": len(rsrps),
            "hampel": h_clean,
            "outlier_indices": outliers,
            "savgol": sg,
            "fading": fading,
            "min_dbm": min(rsrps),
            "max_dbm": max(rsrps),
            "mean_dbm": round(sum(rsrps) / len(rsrps), 2),
        }
