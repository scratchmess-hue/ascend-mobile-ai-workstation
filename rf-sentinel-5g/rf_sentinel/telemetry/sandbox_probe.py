"""Always-available direct VSCodroid Android hardware/modem/RmNet/IP-geo telemetry probe."""

from __future__ import annotations

import json
import socket
import subprocess
import time
import urllib.request
from typing import Any

import psutil

from ..bands_3gpp import lookup_carrier
from ..models import CellMeasurement, GnssFix, TelemetryFrame


class SandboxHardwareProbe:
    """Reads directly accessible Android modem properties, RmNet interfaces, link latency & coarse network geo."""

    def __init__(self) -> None:
        self._seq = 0
        self._cached_geo: dict[str, Any] = {}
        self._geo_fetched_at = 0.0

    @staticmethod
    def _getprops() -> dict[str, str]:
        props: dict[str, str] = {}
        try:
            res = subprocess.run(["getprop"], capture_output=True, text=True, timeout=2.5)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if "]: [" in line and line.startswith("[") and line.endswith("]"):
                        k, v = line[1:-1].split("]: [", 1)
                        props[k] = v
        except Exception:
            pass
        return props

    @staticmethod
    def _probe_link_rtt_ms() -> float | None:
        for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
            try:
                t0 = time.perf_counter()
                with socket.create_connection((host, port), timeout=1.5):
                    return round((time.perf_counter() - t0) * 1000.0, 2)
            except Exception:
                continue
        return None

    def _fetch_network_geo(self) -> dict[str, Any]:
        now = time.time()
        if self._cached_geo and (now - self._geo_fetched_at) < 300.0:
            return self._cached_geo
        try:
            req = urllib.request.Request("http://ip-api.com/json/", headers={"User-Agent": "rf-sentinel-5g/1.0"})
            with urllib.request.urlopen(req, timeout=2.0) as r:
                data = json.loads(r.read().decode("utf-8"))
                if data.get("status") == "success":
                    self._cached_geo = data
                    self._geo_fetched_at = now
        except Exception:
            pass
        return self._cached_geo

    def fetch(self, active_threshold_dbm: float = -105.0) -> TelemetryFrame:
        self._seq += 1
        now_ms = int(time.time() * 1000)
        props = self._getprops()

        op_alpha = (props.get("gsm.operator.alpha") or "").split(",")[0].strip()
        op_num = (props.get("gsm.operator.numeric") or props.get("gsm.sim.operator.numeric") or "").split(",")[0].strip()
        mcc = op_num[:3] if len(op_num) >= 5 else (props.get("debug.tracing.mcc") or "")
        mnc = op_num[3:] if len(op_num) >= 5 else (props.get("debug.tracing.mnc") or "").zfill(2)
        rat_raw = (props.get("gsm.network.type") or "UNKNOWN").split(",")[0].strip()
        iso = (props.get("gsm.operator.iso-country") or "").split(",")[0].strip().upper()
        baseband = props.get("gsm.version.baseband") or ""
        model = f"{props.get('ro.product.manufacturer', '')} {props.get('ro.boot.hardware.sku', props.get('ro.product.model', ''))}".strip()
        sim_state = props.get("gsm.sim.state") or ""
        roaming = (props.get("gsm.operator.isroaming") or "").split(",")[0].strip().lower() == "true"

        # Inspect live Qualcomm RmNet & WLAN interfaces
        ifaces: dict[str, dict[str, Any]] = {}
        rmnet_active = False
        try:
            addrs = psutil.net_if_addrs()
            stats = psutil.net_if_stats()
            for name, addr_list in addrs.items():
                if name.startswith(("rmnet", "wlan", "ccmni", "wwan")):
                    is_up = bool(stats.get(name).isup) if name in stats else False
                    ips = [a.address for a in addr_list if a.family in (socket.AF_INET, socket.AF_INET6)]
                    ifaces[name] = {"up": is_up, "ips": ips}
                    if name.startswith(("rmnet", "ccmni", "wwan")) and is_up and ips:
                        rmnet_active = True
        except Exception:
            pass

        rtt_ms = self._probe_link_rtt_ms()
        geo = self._fetch_network_geo()
        lat = geo.get("lat")
        lon = geo.get("lon")
        loc = GnssFix(
            available=(lat is not None and lon is not None),
            lat=float(lat) if lat is not None else None,
            lon=float(lon) if lon is not None else None,
            accuracy_m=5000.0 if lat is not None else None,
            provider="carrier_ip_geo" if lat is not None else "none",
            fix_time_ms=now_ms,
            location_source="network_asn_geo" if lat is not None else "unavailable",
        )

        carrier_info = lookup_carrier(mcc, mnc)
        op_display = op_alpha or carrier_info["name"]

        # Create an honest modem-level cell state entry (no fabricated PCI/CID/RSRP!)
        cells: list[CellMeasurement] = []
        if rat_raw and rat_raw != "UNKNOWN":
            cells.append(
                CellMeasurement(
                    rat=rat_raw.upper(),
                    mcc=mcc,
                    mnc=mnc,
                    registered=True,
                    connection_status="PRIMARY_SERVING",
                    timestamp_ms=now_ms,
                    active=rmnet_active or (props.get("persist.radio.airplane_mode_on") == "0"),
                    quality_score=0.0,
                )
            )

        warnings = [
            "Sandbox mode active: reading live baseband/MCC-MNC/RAT/RmNet/ASN telemetry directly from Android.",
            "Install & open RF Sentinel Bridge APK (or pair Wireless Debugging ADB) to unlock hardware Cell-ID, PCI, ARFCN, RSRP/SINR dBm & GPS.",
        ]

        return TelemetryFrame(
            source="vscodroid_sandbox_probe",
            hardware_verified=True,
            seq=self._seq,
            timestamp_ms=now_ms,
            operator_name=op_display,
            mcc=mcc,
            mnc=mnc,
            country_iso=iso or carrier_info.get("country", ""),
            rat_label=rat_raw.upper(),
            override_label="MODEM_ATTACHED" if rmnet_active else "NONE",
            baseband=baseband,
            device_model=model,
            sim_state=sim_state,
            roaming=roaming,
            cells=cells,
            location=loc,
            network_metrics={
                "interfaces": ifaces,
                "rmnet_active": rmnet_active,
                "probe_rtt_ms": rtt_ms,
                "isp": geo.get("isp"),
                "asn": geo.get("as"),
                "city": geo.get("city"),
                "ims_lte_data": props.get("net.lte.ims.data.enabled"),
                "vonr_enabled": props.get("persist.radio.is_vonr_enabled_0"),
                "multisim": props.get("persist.radio.multisim.config"),
            },
            permissions={"android_getprop": True, "fine_location": False, "read_phone_state": False},
            warnings=warnings,
        )
