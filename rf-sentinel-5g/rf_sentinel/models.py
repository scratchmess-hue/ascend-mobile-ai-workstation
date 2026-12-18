"""Typed, crash-proof data schemas for RF Sentinel 5G."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def clean_num(val: Any, min_val: float = -1e9, max_val: float = 1e9) -> float | None:
    """Reject Android UNAVAILABLE sentinels (2147483647), NaNs, and infinities."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    if abs(num) >= 2147483640:
        return None
    if num < min_val or num > max_val:
        return None
    return num


def clean_int(val: Any, min_val: int = -(2**31) + 10, max_val: int = (2**31) - 10) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        iv = int(val)
    except (TypeError, ValueError):
        return None
    if iv >= 2147483640 or iv <= -2147483640:
        return None
    if iv < min_val or iv > max_val:
        return None
    return iv


@dataclass
class CellMeasurement:
    rat: str
    mcc: str = ""
    mnc: str = ""
    ci: int | None = None
    enb_id: int | None = None
    gnb_id: int | None = None
    sector_id: int | None = None
    pci: int | None = None
    tac: int | None = None
    arfcn: int | None = None
    band: str = ""
    dl_freq_mhz: float | None = None
    ul_freq_mhz: float | None = None
    duplex: str = ""
    bandwidth_mhz: float | None = None
    rsrp_dbm: float | None = None
    rsrq_db: float | None = None
    sinr_db: float | None = None
    rssi_dbm: float | None = None
    csi_rsrp_dbm: float | None = None
    csi_sinr_db: float | None = None
    cqi: int | None = None
    timing_advance: int | None = None
    timing_advance_us: float | None = None
    ta_distance_m: float | None = None
    asu: int | None = None
    level: int | None = None
    registered: bool = False
    connection_status: str = "UNKNOWN"
    timestamp_ms: int = 0
    active: bool = False
    quality_score: float = 0.0

    @property
    def cell_key(self) -> str:
        plmn = f"{self.mcc or '000'}-{self.mnc or '00'}"
        cid = self.ci if self.ci is not None else f"pci{self.pci}"
        arf = self.arfcn if self.arfcn is not None else "unk"
        return f"{self.rat}:{plmn}:{cid}:{arf}"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["cell_key"] = self.cell_key
        return d


@dataclass
class GnssFix:
    available: bool = False
    lat: float | None = None
    lon: float | None = None
    altitude_m: float | None = None
    accuracy_m: float | None = None
    speed_mps: float | None = None
    bearing_deg: float | None = None
    provider: str = "none"
    fix_time_ms: int = 0
    location_source: str = "unavailable"
    satellites_visible: int = 0
    satellites_used: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GnssSatellite:
    svid: int
    constellation: str
    cn0_dbhz: float
    elevation_deg: float
    azimuth_deg: float
    used_in_fix: bool
    carrier_freq_hz: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TelemetryFrame:
    source: str
    hardware_verified: bool
    seq: int
    timestamp_ms: int
    operator_name: str = ""
    mcc: str = ""
    mnc: str = ""
    country_iso: str = ""
    rat_label: str = "UNKNOWN"
    override_label: str = "NONE"
    baseband: str = ""
    device_model: str = ""
    sim_state: str = ""
    is_ntn: bool = False
    roaming: bool = False
    cells: list[CellMeasurement] = field(default_factory=list)
    location: GnssFix = field(default_factory=GnssFix)
    gnss_satellites: list[GnssSatellite] = field(default_factory=list)
    network_metrics: dict[str, Any] = field(default_factory=dict)
    permissions: dict[str, bool] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def serving_cell(self) -> CellMeasurement | None:
        for c in self.cells:
            if c.registered and c.connection_status == "PRIMARY_SERVING":
                return c
        for c in self.cells:
            if c.registered:
                return c
        return self.cells[0] if self.cells else None

    def to_dict(self) -> dict[str, Any]:
        srv = self.serving_cell
        return {
            "source": self.source,
            "hardware_verified": self.hardware_verified,
            "seq": self.seq,
            "timestamp_ms": self.timestamp_ms,
            "operator_name": self.operator_name,
            "mcc": self.mcc,
            "mnc": self.mnc,
            "country_iso": self.country_iso,
            "rat_label": self.rat_label,
            "override_label": self.override_label,
            "baseband": self.baseband,
            "device_model": self.device_model,
            "sim_state": self.sim_state,
            "is_ntn": self.is_ntn,
            "roaming": self.roaming,
            "serving_cell": srv.to_dict() if srv else None,
            "cells": [c.to_dict() for c in self.cells],
            "location": self.location.to_dict(),
            "gnss_satellites": [s.to_dict() for s in self.gnss_satellites],
            "network_metrics": self.network_metrics,
            "permissions": self.permissions,
            "warnings": self.warnings,
        }


@dataclass
class TowerEstimate:
    tower_key: str
    rat: str
    mcc: str
    mnc: str
    ci: int | None
    node_id: int | None
    sector_id: int | None
    pci: int | None
    tac: int | None
    band: str
    dl_freq_mhz: float | None
    est_lat: float | None
    est_lon: float | None
    uncertainty_m: float
    method: str
    sample_count: int
    max_rsrp_dbm: float | None
    mean_rsrp_dbm: float | None
    last_rsrp_dbm: float | None
    active: bool
    last_seen_ms: int
    estimated_azimuth_deg: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HandoverEvent:
    timestamp_ms: int
    event_type: str
    from_key: str
    to_key: str
    from_pci: int | None
    to_pci: int | None
    from_rat: str
    to_rat: str
    from_rsrp_dbm: float | None
    to_rsrp_dbm: float | None
    lat: float | None
    lon: float | None
    details: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
