"""Localhost Android RF Telemetry Bridge client (http://127.0.0.1:8799)."""

from __future__ import annotations

import json
import time
import urllib.request
from typing import Any

from ..models import GnssFix, GnssSatellite, TelemetryFrame, clean_int, clean_num
from .common import enrich_cell


class AndroidBridgeProvider:
    def __init__(self, base_url: str = "http://127.0.0.1:8799", timeout_s: float = 1.5) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def is_available(self) -> bool:
        try:
            req = urllib.request.Request(f"{self.base_url}/health")
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                data = json.loads(r.read().decode("utf-8"))
                return bool(data.get("ok")) and data.get("service", "rf-sentinel-bridge") == "rf-sentinel-bridge"
        except Exception:
            return False

    def fetch(self, active_threshold_dbm: float = -105.0, refresh: bool = False) -> TelemetryFrame | None:
        endpoint = "/refresh" if refresh else "/telemetry"
        try:
            req = urllib.request.Request(f"{self.base_url}{endpoint}")
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                data: dict[str, Any] = json.loads(r.read().decode("utf-8"))
        except Exception:
            return None

        if not data.get("ok"):
            return None

        tel = data.get("telephony") or {}
        dev = data.get("device") or {}
        perms = data.get("permissions") or {}
        loc_raw = data.get("location") or {}
        gnss_raw = data.get("gnss") or {}
        net_raw = data.get("network") or {}

        op_num = str(tel.get("operator_numeric") or tel.get("sim_operator_numeric") or "")
        mcc = op_num[:3] if len(op_num) >= 5 else ""
        mnc = op_num[3:] if len(op_num) >= 5 else ""

        cells = [enrich_cell(c, active_threshold_dbm=active_threshold_dbm) for c in (data.get("cells") or [])]

        sats = []
        for s in gnss_raw.get("satellites") or []:
            cn0 = clean_num(s.get("cn0_dbhz"), 0.0, 90.0)
            elev = clean_num(s.get("elevation_deg"), -10.0, 90.0)
            az = clean_num(s.get("azimuth_deg"), 0.0, 360.0)
            if cn0 is None or elev is None or az is None:
                continue
            sats.append(
                GnssSatellite(
                    svid=int(s.get("svid", 0)),
                    constellation=str(s.get("constellation", "OTHER")),
                    cn0_dbhz=round(cn0, 1),
                    elevation_deg=round(elev, 1),
                    azimuth_deg=round(az, 1),
                    used_in_fix=bool(s.get("used_in_fix", False)),
                    carrier_freq_hz=clean_num(s.get("carrier_freq_hz"), 1e8, 5e9),
                )
            )

        loc = GnssFix(
            available=bool(loc_raw.get("available", False)),
            lat=clean_num(loc_raw.get("lat"), -90.0, 90.0),
            lon=clean_num(loc_raw.get("lon"), -180.0, 180.0),
            altitude_m=clean_num(loc_raw.get("altitude_m"), -500.0, 20000.0),
            accuracy_m=clean_num(loc_raw.get("accuracy_m"), 0.1, 50000.0),
            speed_mps=clean_num(loc_raw.get("speed_mps"), 0.0, 500.0),
            bearing_deg=clean_num(loc_raw.get("bearing_deg"), 0.0, 360.0),
            provider=str(loc_raw.get("provider") or "none"),
            fix_time_ms=int(loc_raw.get("fix_time_ms") or 0),
            location_source="android_gnss" if loc_raw.get("available") else "unavailable",
            satellites_visible=int(gnss_raw.get("total", len(sats))),
            satellites_used=int(gnss_raw.get("used_in_fix", 0)),
        )

        warnings: list[str] = []
        if not perms.get("fine_location"):
            warnings.append("RF Sentinel Bridge needs ACCESS_FINE_LOCATION permission for hardware CellInfo & GPS.")
        if not perms.get("read_phone_state"):
            warnings.append("RF Sentinel Bridge needs READ_PHONE_STATE permission for 5G RAT & multi-SIM state.")

        return TelemetryFrame(
            source="android_bridge",
            hardware_verified=bool(perms.get("fine_location") or perms.get("read_phone_state")),
            seq=int(data.get("seq") or 0),
            timestamp_ms=int(data.get("timestamp_ms") or int(time.time() * 1000)),
            operator_name=str(tel.get("operator_name") or tel.get("sim_operator_name") or ""),
            mcc=mcc,
            mnc=mnc,
            rat_label=str(tel.get("data_network_label") or "UNKNOWN"),
            override_label=str(tel.get("override_network_label") or "NONE"),
            device_model=f"{dev.get('manufacturer', '')} {dev.get('model', '')}".strip(),
            is_ntn=bool(tel.get("is_ntn", False)),
            roaming=bool(tel.get("roaming", False)),
            cells=cells,
            location=loc,
            gnss_satellites=sats,
            network_metrics=net_raw,
            permissions={k: bool(v) for k, v in perms.items()},
            warnings=warnings,
        )
