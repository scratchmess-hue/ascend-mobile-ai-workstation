"""3GPP TR 38.901 Urban Drive-Test Simulator & CSV/JSONL/GPX Log Replay Engine."""

from __future__ import annotations

import csv
import io
import json
import math
import random
import time
from dataclasses import dataclass

from ..geo import destination_point, haversine_m, initial_bearing_deg
from ..rf_engineering import pathloss_3gpp_38901
from ..models import GnssFix, GnssSatellite, TelemetryFrame
from .common import enrich_cell


@dataclass
class SimSectorSite:
    rat: str
    mcc: str
    mnc: str
    ci: int
    pci: int
    tac: int
    arfcn: int
    lat: float
    lon: float
    azimuth_deg: float
    eirp_dbm: float
    freq_mhz: float
    bandwidth_khz: int


def build_urban_5g_network(center_lat: float = 27.7108, center_lon: float = 85.3251) -> list[SimSectorSite]:
    """Generate a realistic 4-site 5G NR n78 (3500 MHz) + LTE B3/B40 heterogeneous cluster."""
    offsets = [
        (0.0, 0.0, 101, 41001, "NR", 633334, 3500.0, 100000, 62.0),
        (550.0, 35.0, 102, 41002, "NR", 633334, 3500.0, 100000, 62.0),
        (620.0, 145.0, 204, 12801, "LTE", 1300, 1815.0, 20000, 59.0),
        (580.0, 255.0, 205, 12802, "LTE", 38750, 2310.0, 20000, 60.0),
        (880.0, 325.0, 103, 41003, "NR", 633334, 3500.0, 100000, 62.0),
    ]
    sites: list[SimSectorSite] = []
    for idx, (dist_m, brg, pci, ci_base, rat, arfcn, freq_mhz, bw_khz, eirp) in enumerate(offsets):
        lat, lon = destination_point(center_lat, center_lon, brg, dist_m) if dist_m > 0 else (center_lat, center_lon)
        # Point sectors toward route center
        sec_az = (brg + 180.0) % 360.0 if dist_m > 0 else 60.0
        sites.append(
            SimSectorSite(
                rat=rat,
                mcc="429",
                mnc="01",
                ci=(ci_base << 8) + 1 if rat == "LTE" else (ci_base << 12) + 1,
                pci=pci + idx * 0,
                tac=30101,
                arfcn=arfcn,
                lat=lat,
                lon=lon,
                azimuth_deg=sec_az,
                eirp_dbm=eirp,
                freq_mhz=freq_mhz,
                bandwidth_khz=bw_khz,
            )
        )
    return sites


class DriveTestSimulator:
    """Physics-accurate moving UE simulator with 3GPP TR 38.901 UMa pathloss, sector antennas, fading & TA."""

    def __init__(self, center_lat: float = 27.7108, center_lon: float = 85.3251, seed: int = 42) -> None:
        self.center_lat = center_lat
        self.center_lon = center_lon
        self.sites = build_urban_5g_network(center_lat, center_lon)
        self.rng = random.Random(seed)
        self.step_idx = 0
        self.shadow_state: dict[int, float] = {s.ci: 0.0 for s in self.sites}

    @staticmethod
    def _sector_pattern_loss(az_off_deg: float, hpbw_deg: float = 65.0, sla_max_db: float = 25.0) -> float:
        d = abs(((az_off_deg + 180.0) % 360.0) - 180.0)
        return min(sla_max_db, 12.0 * ((d / hpbw_deg) ** 2))

    def next_frame(self, active_threshold_dbm: float = -105.0) -> TelemetryFrame:
        t_sec = self.step_idx * 1.0
        self.step_idx += 1
        now_ms = int(time.time() * 1000)

        # Figure-8 urban drive loop (~450 m radius, ~11 m/s = 40 km/h)
        theta = 0.035 * t_sec
        north_m = 460.0 * math.sin(theta)
        east_m = 460.0 * math.sin(theta) * math.cos(theta)
        heading_rad = math.atan2(
            460.0 * 0.035 * (math.cos(theta) ** 2 - math.sin(theta) ** 2),
            460.0 * 0.035 * math.cos(theta),
        )
        bearing_deg = (math.degrees(heading_rad) + 360.0) % 360.0
        dist_center = math.hypot(north_m, east_m)
        az_center = (math.degrees(math.atan2(east_m, north_m)) + 360.0) % 360.0
        ue_lat, ue_lon = destination_point(self.center_lat, self.center_lon, az_center, dist_center)

        # Add realistic GPS noise (~3.5 m CEP)
        meas_lat, meas_lon = destination_point(ue_lat, ue_lon, self.rng.uniform(0, 360), abs(self.rng.gauss(0, 2.8)))

        measured_cells: list[tuple[float, dict]] = []
        for site in self.sites:
            d_m = max(35.0, haversine_m(ue_lat, ue_lon, site.lat, site.lon))
            brg_from_site = initial_bearing_deg(site.lat, site.lon, ue_lat, ue_lon)
            ant_loss = self._sector_pattern_loss(brg_from_site - site.azimuth_deg)
            # Realistic 25m mast vertical downtilt coupling loss under tower footprint
            near_field_loss = max(0.0, 18.0 - 0.12 * d_m)
            pl_db = pathloss_3gpp_38901(d_m, site.freq_mhz, scenario="UMa", los=(d_m < 180.0))

            # AR(1) correlated log-normal shadowing + fast Rayleigh-like fluctuation
            prev_sh = self.shadow_state[site.ci]
            sh = 0.85 * prev_sh + self.rng.gauss(0, 1.8)
            self.shadow_state[site.ci] = sh
            fast_fade = self.rng.gauss(0, 2.2)

            # Convert total received power over carrier to per-RE RSRP (~-32 dB RE split for 100MHz/273RB)
            rsrp = round(site.eirp_dbm - ant_loss - near_field_loss - pl_db - 32.0 + sh + fast_fade, 1)
            rsrq = round(max(-19.5, min(-3.5, -6.5 - 0.08 * max(0.0, -90.0 - rsrp) + self.rng.gauss(0, 0.7))), 1)
            sinr = round(max(-5.0, min(32.0, 22.0 - 0.35 * max(0.0, -82.0 - rsrp) + self.rng.gauss(0, 1.3))), 1)
            rssi = round(rsrp + 22.0, 1)

            if site.rat == "NR":
                ta_us = round((2.0 * d_m / 299_792_458.0) * 1e6, 2)
                ta_idx = int(round(d_m / 19.53))
            else:
                ta_us = None
                ta_idx = int(round(d_m / 78.12))

            measured_cells.append(
                (
                    rsrp,
                    {
                        "rat": site.rat,
                        "mcc": site.mcc,
                        "mnc": site.mnc,
                        "ci": site.ci,
                        "pci": site.pci,
                        "tac": site.tac,
                        "arfcn": site.arfcn,
                        "bandwidth_khz": site.bandwidth_khz,
                        "rsrp": rsrp,
                        "rsrq": rsrq,
                        "sinr": sinr,
                        "rssi": rssi,
                        "cqi": int(max(1, min(15, round(6 + sinr * 0.35)))),
                        "timing_advance": ta_idx,
                        "timing_advance_us": ta_us,
                        "level": 4 if rsrp >= -85 else (3 if rsrp >= -95 else (2 if rsrp >= -105 else 1)),
                        "timestamp_ms": now_ms,
                    },
                )
            )

        measured_cells.sort(key=lambda item: item[0], reverse=True)
        cells = []
        for i, (_, raw) in enumerate(measured_cells):
            raw["registered"] = i == 0
            raw["connection_status"] = "PRIMARY_SERVING" if i == 0 else (
                "SECONDARY_SERVING" if i == 1 and raw["rat"] != measured_cells[0][1]["rat"] else "NEIGHBOR"
            )
            cells.append(enrich_cell(raw, active_threshold_dbm=active_threshold_dbm))

        srv = cells[0]
        sats = [
            GnssSatellite(svid=3, constellation="GPS", cn0_dbhz=38.4, elevation_deg=62.0, azimuth_deg=45.0, used_in_fix=True),
            GnssSatellite(svid=14, constellation="GPS", cn0_dbhz=34.1, elevation_deg=41.0, azimuth_deg=140.0, used_in_fix=True),
            GnssSatellite(svid=22, constellation="GALILEO", cn0_dbhz=36.9, elevation_deg=53.0, azimuth_deg=225.0, used_in_fix=True),
            GnssSatellite(svid=7, constellation="BEIDOU", cn0_dbhz=32.5, elevation_deg=29.0, azimuth_deg=310.0, used_in_fix=True),
            GnssSatellite(svid=19, constellation="GLONASS", cn0_dbhz=27.8, elevation_deg=18.0, azimuth_deg=88.0, used_in_fix=False),
        ]

        return TelemetryFrame(
            source="simulation_3gpp_drivetest",
            hardware_verified=False,
            seq=self.step_idx,
            timestamp_ms=now_ms,
            operator_name="Nepal Telecom (Namaste) [SIM]",
            mcc="429",
            mnc="01",
            country_iso="NP",
            rat_label="5G_NSA" if srv.rat == "NR" else "LTE_CA",
            override_label="5G_NSA" if srv.rat == "NR" else "LTE_CA",
            baseband="SIM-3GPP-TR38.901-UMa",
            device_model="RF Sentinel Drive Simulator",
            sim_state="SIMULATED",
            cells=cells,
            location=GnssFix(
                available=True,
                lat=meas_lat,
                lon=meas_lon,
                altitude_m=1320.0 + 4.0 * math.sin(theta),
                accuracy_m=3.5,
                speed_mps=round(11.2 + self.rng.uniform(-1.2, 1.2), 2),
                bearing_deg=round(bearing_deg, 1),
                provider="sim_gnss",
                fix_time_ms=now_ms,
                location_source="sim_gnss",
                satellites_visible=len(sats),
                satellites_used=4,
            ),
            gnss_satellites=sats,
            network_metrics={"simulated": True, "sites": len(self.sites)},
            warnings=["Simulated 3GPP TR 38.901 urban drive-test active (clearly labeled non-hardware data)."],
        )


def load_drive_log(raw_text: str, active_threshold_dbm: float = -105.0) -> list[TelemetryFrame]:
    """Import CSV or JSONL drive-test logs into TelemetryFrame objects."""
    stripped = raw_text.strip()
    if not stripped:
        return []
    frames: list[TelemetryFrame] = []
    if stripped.startswith("{") or stripped.startswith("["):
        rows = json.loads(stripped) if stripped.startswith("[") else [json.loads(line) for line in stripped.splitlines() if line.strip()]
    else:
        reader = csv.DictReader(io.StringIO(stripped))
        rows = list(reader)

    for idx, row in enumerate(rows, start=1):
        ts = int(float(row.get("timestamp_ms") or time.time() * 1000))
        lat = row.get("lat") or row.get("latitude")
        lon = row.get("lon") or row.get("longitude")
        cell = enrich_cell(
            {
                "rat": row.get("rat") or "LTE",
                "mcc": row.get("mcc") or "",
                "mnc": row.get("mnc") or "",
                "ci": row.get("ci") or row.get("cell_id"),
                "pci": row.get("pci"),
                "tac": row.get("tac"),
                "arfcn": row.get("arfcn") or row.get("earfcn"),
                "rsrp": row.get("rsrp") or row.get("rsrp_dbm") or row.get("strength"),
                "rsrq": row.get("rsrq") or row.get("rsrq_db"),
                "sinr": row.get("sinr") or row.get("sinr_db"),
                "timing_advance": row.get("ta") or row.get("timing_advance"),
                "registered": True,
                "connection_status": "PRIMARY_SERVING",
                "timestamp_ms": ts,
            },
            active_threshold_dbm=active_threshold_dbm,
        )
        frames.append(
            TelemetryFrame(
                source="drive_log_replay",
                hardware_verified=False,
                seq=idx,
                timestamp_ms=ts,
                operator_name=str(row.get("operator") or "Imported Log"),
                mcc=cell.mcc,
                mnc=cell.mnc,
                rat_label=cell.rat,
                cells=[cell],
                location=GnssFix(
                    available=(lat is not None and lon is not None and str(lat) != ""),
                    lat=float(lat) if lat not in (None, "") else None,
                    lon=float(lon) if lon not in (None, "") else None,
                    accuracy_m=float(row.get("accuracy_m") or 10.0) if lat not in (None, "") else None,
                    provider="imported_log",
                    fix_time_ms=ts,
                    location_source="imported_log",
                ),
            )
        )
    return frames
