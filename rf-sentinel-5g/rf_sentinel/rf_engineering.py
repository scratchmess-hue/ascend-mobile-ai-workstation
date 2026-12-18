"""Comprehensive 5G NR & RF Radio Engineering Calculator Suite (3GPP TR 38.901, TS 38.306, Link Budget, TA, Fresnel, PCI, Exposure)."""

from __future__ import annotations

import math
from typing import Any

SPEED_OF_LIGHT_MPS = 299_792_458.0

# 3GPP TS 38.101-1 Table 5.3.2-1 FR1 max transmission bandwidth PRB lookup (BW MHz -> {scs_khz: N_RB})
NR_FR1_PRBS: dict[int, dict[int, int]] = {
    5: {15: 25, 30: 11},
    10: {15: 52, 30: 24, 60: 11},
    15: {15: 79, 30: 38, 60: 18},
    20: {15: 106, 30: 51, 60: 24},
    25: {15: 133, 30: 65, 60: 31},
    30: {15: 160, 30: 78, 60: 38},
    40: {15: 216, 30: 106, 60: 51},
    50: {15: 270, 30: 133, 60: 65},
    60: {30: 162, 60: 79},
    70: {30: 189, 60: 93},
    80: {30: 217, 60: 107},
    90: {30: 245, 60: 121},
    100: {30: 273, 60: 135},
}

# 3GPP TS 38.101-2 Table 5.3.2-1 FR2 max PRBs
NR_FR2_PRBS: dict[int, dict[int, int]] = {
    50: {60: 66, 120: 32},
    100: {60: 132, 120: 66},
    200: {60: 264, 120: 132},
    400: {120: 264},
}


def fspl_db(distance_m: float, freq_mhz: float) -> float:
    """Free-Space Path Loss (Friis) in dB."""
    d = max(1.0, float(distance_m))
    f = max(1.0, float(freq_mhz))
    return round(32.44 + 20.0 * math.log10(f) + 20.0 * math.log10(d / 1000.0), 3)


def pathloss_3gpp_38901(
    distance_m: float,
    freq_mhz: float,
    scenario: str = "UMa",
    los: bool = True,
    h_bs_m: float = 25.0,
    h_ut_m: float = 1.5,
) -> float:
    """3GPP TR 38.901 Table 7.4.1-1 pathloss models (UMa, UMi, RMa) for 0.5-100 GHz."""
    d_2d = max(10.0, float(distance_m))
    fc_ghz = max(0.5, float(freq_mhz) / 1000.0)
    d_3d = math.hypot(d_2d, max(0.0, h_bs_m - h_ut_m))
    sc = scenario.upper()

    if sc == "UMI":
        h_bs = min(h_bs_m, 15.0)
        d_bp = 4.0 * max(1.0, h_bs - 1.0) * max(0.5, h_ut_m - 1.0) * (fc_ghz * 1e9) / SPEED_OF_LIGHT_MPS
        pl1 = 32.4 + 21.0 * math.log10(d_3d) + 20.0 * math.log10(fc_ghz)
        pl2 = 32.4 + 40.0 * math.log10(d_3d) + 20.0 * math.log10(fc_ghz) - 9.5 * math.log10(d_bp**2 + (h_bs - h_ut_m) ** 2)
        pl_los = pl1 if d_2d <= d_bp else pl2
        if los:
            return round(pl_los, 3)
        pl_nlos_prime = 35.3 * math.log10(d_3d) + 22.4 + 21.3 * math.log10(fc_ghz) - 0.3 * (h_ut_m - 1.5)
        return round(max(pl_los, pl_nlos_prime), 3)

    if sc == "RMA":
        h_avg = 5.0
        d_bp = 2.0 * math.pi * h_bs_m * h_ut_m * (fc_ghz * 1e9) / SPEED_OF_LIGHT_MPS
        pl1 = (
            20.0 * math.log10(40.0 * math.pi * d_3d * fc_ghz / 3.0)
            + min(0.03 * (h_avg**1.72), 10.0) * math.log10(d_3d)
            - min(0.044 * (h_avg**1.72), 14.77)
            + 0.002 * math.log10(h_avg) * d_3d
        )
        pl_los = pl1 if d_2d <= d_bp else pl1 + 40.0 * math.log10(d_3d / max(1.0, d_bp))
        if los:
            return round(pl_los, 3)
        w = 20.0
        pl_nlos_prime = (
            161.04
            - 7.1 * math.log10(w)
            + 7.5 * math.log10(h_avg)
            - (24.37 - 3.7 * (h_avg / h_bs_m) ** 2) * math.log10(h_bs_m)
            + (43.42 - 3.1 * math.log10(h_bs_m)) * (math.log10(d_3d) - 3.0)
            + 20.0 * math.log10(fc_ghz)
            - (3.2 * (math.log10(11.75 * h_ut_m)) ** 2 - 4.97)
        )
        return round(max(pl_los, pl_nlos_prime), 3)

    # Default UMa (Urban Macro)
    d_bp = 4.0 * max(1.0, h_bs_m - 1.0) * max(0.5, h_ut_m - 1.0) * (fc_ghz * 1e9) / SPEED_OF_LIGHT_MPS
    pl1 = 28.0 + 22.0 * math.log10(d_3d) + 20.0 * math.log10(fc_ghz)
    pl2 = 28.0 + 40.0 * math.log10(d_3d) + 20.0 * math.log10(fc_ghz) - 9.0 * math.log10(d_bp**2 + (h_bs_m - h_ut_m) ** 2)
    pl_los = pl1 if d_2d <= d_bp else pl2
    if los:
        return round(pl_los, 3)
    pl_nlos_prime = 13.54 + 39.08 * math.log10(d_3d) + 20.0 * math.log10(fc_ghz) - 0.6 * (h_ut_m - 1.5)
    return round(max(pl_los, pl_nlos_prime), 3)


def invert_pathloss_distance_m(
    target_pl_db: float,
    freq_mhz: float,
    scenario: str = "UMa",
    los: bool = False,
) -> float:
    """Invert 3GPP TR 38.901 pathloss via bisection to estimate UE-to-tower distance (meters)."""
    lo, hi = 10.0, 45000.0
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if pathloss_3gpp_38901(mid, freq_mhz, scenario=scenario, los=los) < target_pl_db:
            lo = mid
        else:
            hi = mid
    return round(0.5 * (lo + hi), 1)


def compute_link_budget(
    freq_mhz: float = 3500.0,
    bandwidth_mhz: float = 100.0,
    tx_power_dbm: float = 46.0,
    tx_antenna_gain_dbi: float = 18.0,
    tx_cable_loss_db: float = 1.5,
    rx_antenna_gain_dbi: float = 0.0,
    rx_noise_figure_db: float = 7.0,
    required_sinr_db: float = 0.0,
    body_penetration_shadow_margin_db: float = 18.0,
    scenario: str = "UMa",
    los: bool = False,
    distance_m: float = 500.0,
) -> dict[str, Any]:
    """Complete 5G NR / LTE RF Link Budget & Cell Range Estimator."""
    eirp_dbm = tx_power_dbm + tx_antenna_gain_dbi - tx_cable_loss_db
    bw_hz = max(1.0, bandwidth_mhz * 1e6)
    thermal_noise_dbm = -174.0 + 10.0 * math.log10(bw_hz) + rx_noise_figure_db
    rx_sensitivity_dbm = thermal_noise_dbm + required_sinr_db
    mapl_db = eirp_dbm + rx_antenna_gain_dbi - body_penetration_shadow_margin_db - rx_sensitivity_dbm

    pl_at_dist_db = pathloss_3gpp_38901(distance_m, freq_mhz, scenario=scenario, los=los)
    rx_power_at_dist_dbm = eirp_dbm + rx_antenna_gain_dbi - body_penetration_shadow_margin_db - pl_at_dist_db
    fade_margin_at_dist_db = rx_power_at_dist_dbm - rx_sensitivity_dbm
    est_max_radius_m = invert_pathloss_distance_m(mapl_db, freq_mhz, scenario=scenario, los=los)

    return {
        "eirp_dbm": round(eirp_dbm, 2),
        "thermal_noise_dbm": round(thermal_noise_dbm, 2),
        "rx_sensitivity_dbm": round(rx_sensitivity_dbm, 2),
        "max_allowable_path_loss_db": round(mapl_db, 2),
        "path_loss_at_distance_db": round(pl_at_dist_db, 2),
        "fspl_at_distance_db": fspl_db(distance_m, freq_mhz),
        "rx_power_at_distance_dbm": round(rx_power_at_dist_dbm, 2),
        "link_margin_db": round(fade_margin_at_dist_db, 2),
        "estimated_cell_radius_m": est_max_radius_m,
        "scenario": scenario,
        "los": los,
    }


def nr_peak_throughput_mbps(
    bandwidth_mhz: float = 100.0,
    scs_khz: int = 30,
    mimo_layers: int = 4,
    modulation_order_qm: int = 8,
    num_cc: int = 1,
    tdd_dl_ratio: float = 0.75,
    overhead: float = 0.14,
    fr: str = "FR1",
) -> dict[str, Any]:
    """3GPP TS 38.306 exact 5G NR peak data rate formula (in Mbps) + Shannon capacity."""
    bw_int = int(round(bandwidth_mhz))
    table = NR_FR2_PRBS if fr.upper() == "FR2" or scs_khz >= 120 else NR_FR1_PRBS
    n_prb = table.get(bw_int, {}).get(scs_khz)
    if n_prb is None:
        # Fallback approximation: ~90% spectrum utilization
        n_prb = max(11, int((bandwidth_mhz * 1000.0 * 0.90) / (12.0 * scs_khz)))

    mu = {15: 0, 30: 1, 60: 2, 120: 3, 240: 4}.get(scs_khz, 1)
    ts_us = 1000.0 / (14.0 * (2**mu))  # OFDM symbol duration in microseconds
    r_max = 948.0 / 1024.0
    scaling = 1.0
    # 3GPP TS 38.306 formula: 10^-6 * sum(v * Qm * f * Rmax * (N_PRB * 12 / Ts) * (1 - OH))
    raw_bps_per_cc = mimo_layers * modulation_order_qm * scaling * r_max * ((n_prb * 12.0) / (ts_us * 1e-6)) * (1.0 - overhead)
    peak_dl_mbps = (raw_bps_per_cc * num_cc * tdd_dl_ratio) / 1e6
    peak_fdd_mbps = (raw_bps_per_cc * num_cc) / 1e6
    mod_label = {2: "QPSK", 4: "16QAM", 6: "64QAM", 8: "256QAM", 10: "1024QAM"}.get(modulation_order_qm, f"{modulation_order_qm}b")

    return {
        "n_prb": n_prb,
        "numerology_mu": mu,
        "ofdm_symbol_us": round(ts_us, 3),
        "modulation": mod_label,
        "mimo_layers": mimo_layers,
        "num_cc": num_cc,
        "tdd_dl_ratio": tdd_dl_ratio,
        "peak_dl_mbps": round(peak_dl_mbps, 2),
        "peak_continuous_mbps": round(peak_fdd_mbps, 2),
    }


def shannon_capacity_mbps(bandwidth_mhz: float, sinr_db: float, mimo_layers: int = 1, efficiency: float = 0.75) -> float:
    """Practical MIMO Shannon-Hartley channel capacity C = eta * L * B * log2(1 + SINR_linear)."""
    snr_lin = max(0.01, 10.0 ** (sinr_db / 10.0))
    cap = efficiency * max(1, mimo_layers) * max(0.1, bandwidth_mhz) * math.log2(1.0 + snr_lin)
    return round(cap, 2)


def timing_advance_distance_m(
    rat: str,
    ta: int | None = None,
    ta_micros: float | None = None,
    scs_khz: int = 30,
) -> float | None:
    """Convert LTE/GSM Timing Advance index or 5G NR microseconds to round-trip slant distance (meters)."""
    if ta_micros is not None and ta_micros >= 0:
        return round((SPEED_OF_LIGHT_MPS * (ta_micros * 1e-6)) / 2.0, 2)
    if ta is None or ta < 0:
        return None
    r = rat.upper()
    if "GSM" in r:
        return round(ta * 553.85, 2)
    if "NR" in r or "5G" in r:
        # 3GPP TS 38.213: 16 * 64 * Tc / 2^mu = 39.06m (15kHz), 19.53m (30kHz), 9.77m (60kHz), 4.88m (120kHz)
        mu = {15: 0, 30: 1, 60: 2, 120: 3}.get(scs_khz, 1)
        step = 39.06 / (2**mu)
        return round(ta * step, 2)
    # LTE 3GPP TS 36.213: 1 TA = 16 * Ts = 78.12 m
    return round(ta * 78.12, 2)


def fresnel_zone_analysis(
    distance_km: float,
    freq_mhz: float,
    obstacle_pos_km: float | None = None,
    obstacle_clearance_m: float | None = None,
    k_factor: float = 4.0 / 3.0,
) -> dict[str, Any]:
    """1st Fresnel Zone radius + Earth curvature bulge (k=4/3 standard atmosphere)."""
    d_km = max(0.01, float(distance_km))
    f_ghz = max(0.05, float(freq_mhz) / 1000.0)
    d1 = d_km / 2.0 if obstacle_pos_km is None else max(0.001, min(d_km - 0.001, float(obstacle_pos_km)))
    d2 = d_km - d1
    r1_m = 17.32 * math.sqrt((d1 * d2) / (f_ghz * d_km))
    earth_radius_km = 6371.0 * k_factor
    bulge_m = ((d1 * d2) / (2.0 * earth_radius_km)) * 1000.0
    required_60pct_m = 0.6 * r1_m + bulge_m
    clear = None if obstacle_clearance_m is None else (obstacle_clearance_m >= required_60pct_m)
    return {
        "distance_km": round(d_km, 3),
        "freq_ghz": round(f_ghz, 4),
        "fresnel_r1_radius_m": round(r1_m, 3),
        "min_60pct_clearance_m": round(0.6 * r1_m, 3),
        "earth_bulge_m": round(bulge_m, 3),
        "total_clearance_needed_m": round(required_60pct_m, 3),
        "clearance_ok": clear,
    }


def analyze_pci_plan(cells: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect PCI collisions, Mod-3 (PSS/CRS), Mod-6, and Mod-30 (UL DMRS) interference among observed cells."""
    by_arfcn: dict[int | str, list[dict[str, Any]]] = {}
    for c in cells:
        if c.get("pci") is None:
            continue
        key = c.get("arfcn") if c.get("arfcn") is not None else "unknown"
        by_arfcn.setdefault(key, []).append(c)

    collisions: list[dict[str, Any]] = []
    mod3_conflicts: list[dict[str, Any]] = []
    mod30_conflicts: list[dict[str, Any]] = []

    for arfcn, group in by_arfcn.items():
        n = len(group)
        for i in range(n):
            for j in range(i + 1, n):
                a, b = group[i], group[j]
                pa, pb = int(a["pci"]), int(b["pci"])
                if pa == pb and a.get("ci") != b.get("ci"):
                    collisions.append({"arfcn": arfcn, "pci": pa, "ci_a": a.get("ci"), "ci_b": b.get("ci")})
                elif (pa % 3) == (pb % 3):
                    mod3_conflicts.append({"arfcn": arfcn, "pci_a": pa, "pci_b": pb, "mod3": pa % 3})
                if (pa % 30) == (pb % 30):
                    mod30_conflicts.append({"arfcn": arfcn, "pci_a": pa, "pci_b": pb, "mod30": pa % 30})

    return {
        "pci_collisions": collisions,
        "mod3_conflicts": mod3_conflicts,
        "mod30_conflicts": mod30_conflicts,
        "collision_count": len(collisions),
        "mod3_count": len(mod3_conflicts),
        "healthy": len(collisions) == 0,
    }


def rf_exposure_icnirp(eirp_dbm: float, distance_m: float, freq_mhz: float) -> dict[str, Any]:
    """Far-field power density S = EIRP / (4 * pi * r^2) vs ICNIRP 2020 general public limit."""
    eirp_w = 10.0 ** ((eirp_dbm - 30.0) / 10.0)
    r = max(0.5, float(distance_m))
    s_w_m2 = eirp_w / (4.0 * math.pi * (r**2))
    # ICNIRP 2020 public limit: 2 W/m^2 (<400 MHz), f/200 (400-2000 MHz), 10 W/m^2 (>=2000 MHz)
    if freq_mhz < 400.0:
        limit = 2.0
    elif freq_mhz < 2000.0:
        limit = freq_mhz / 200.0
    else:
        limit = 10.0
    pct = (s_w_m2 / limit) * 100.0
    return {
        "eirp_watts": round(eirp_w, 3),
        "distance_m": r,
        "power_density_w_m2": round(s_w_m2, 6),
        "icnirp_public_limit_w_m2": round(limit, 3),
        "utilization_pct": round(pct, 4),
        "compliant": s_w_m2 <= limit,
    }


def convert_rf_units(dbm: float) -> dict[str, float]:
    """Convert dBm to mW, Watts, dBW, V_rms (50 ohm), and dBuV (50 ohm)."""
    mw = 10.0 ** (dbm / 10.0)
    w = mw / 1000.0
    v_rms = math.sqrt(max(0.0, w * 50.0))
    dbuv = dbm + 107.0  # exact 50-ohm dBm -> dBuV
    return {
        "dbm": round(dbm, 4),
        "dbw": round(dbm - 30.0, 4),
        "mw": float(f"{mw:.6g}"),
        "watts": float(f"{w:.6g}"),
        "v_rms_50ohm": float(f"{v_rms:.6g}"),
        "dbuv_50ohm": round(dbuv, 4),
    }
