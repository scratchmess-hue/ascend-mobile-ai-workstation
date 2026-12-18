"""Advanced RF Signal Processing, Adaptive Kalman Filtering, Fading Decomposition & 3GPP Event A3 Handover Engine."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .models import HandoverEvent

SPEED_OF_LIGHT_MPS = 299_792_458.0


@dataclass
class KalmanStep:
    raw: float
    filtered: float
    slope_per_sec: float
    innovation: float
    std_est: float
    is_anomaly: bool


class AdaptiveKalman1D:
    """Constant-velocity 1D Kalman Filter for RSRP / SINR / RSSI time-series with innovation gating."""

    def __init__(self, process_var: float = 0.35, meas_var: float = 4.0) -> None:
        self.q = float(process_var)
        self.r = float(meas_var)
        self.x: np.ndarray | None = None  # [level, velocity]
        self.P: np.ndarray = np.eye(2, dtype=float) * 10.0
        self.last_t_ms: int | None = None

    def update(self, measurement: float, timestamp_ms: int) -> KalmanStep:
        if self.x is None:
            self.x = np.array([float(measurement), 0.0], dtype=float)
            self.P = np.diag([self.r, 1.0])
            self.last_t_ms = timestamp_ms
            return KalmanStep(
                raw=measurement,
                filtered=measurement,
                slope_per_sec=0.0,
                innovation=0.0,
                std_est=math.sqrt(self.r),
                is_anomaly=False,
            )

        dt = max(0.05, min(60.0, (timestamp_ms - (self.last_t_ms or timestamp_ms)) / 1000.0))
        self.last_t_ms = timestamp_ms

        F = np.array([[1.0, dt], [0.0, 0.92]], dtype=float)
        Q = np.array(
            [
                [0.25 * (dt**4), 0.5 * (dt**3)],
                [0.5 * (dt**3), dt**2],
            ],
            dtype=float,
        ) * self.q

        x_pred = F @ self.x
        P_pred = F @ self.P @ F.T + Q

        H = np.array([[1.0, 0.0]], dtype=float)
        innov = float(measurement - x_pred[0])
        S = float((H @ P_pred @ H.T)[0, 0] + self.r)
        nis = (innov * innov) / max(S, 1e-6)
        is_anomaly = nis > 9.0  # >3-sigma jump (sudden multipath fade or blockage)

        # Robust Huber-like measurement variance scaling for outlier spikes
        r_eff = self.r * (4.0 if is_anomaly else 1.0)
        S_eff = float((H @ P_pred @ H.T)[0, 0] + r_eff)
        K = (P_pred @ H.T) / max(S_eff, 1e-6)
        self.x = x_pred + K.flatten() * innov
        self.P = (np.eye(2) - K @ H) @ P_pred

        return KalmanStep(
            raw=round(float(measurement), 3),
            filtered=round(float(self.x[0]), 3),
            slope_per_sec=round(float(self.x[1]), 4),
            innovation=round(innov, 3),
            std_est=round(math.sqrt(max(self.P[0, 0], 0.0)), 3),
            is_anomaly=is_anomaly,
        )


def hampel_filter(values: Iterable[float], window_half: int = 3, n_sigma: float = 3.0) -> tuple[list[float], list[int]]:
    """Robust Hampel MAD outlier filter rejecting sudden multipath notches or telemetry spikes."""
    arr = np.asarray(list(values), dtype=float)
    n = len(arr)
    if n == 0:
        return [], []
    out = arr.copy()
    outlier_indices: list[int] = []
    k = 1.4826  # Gaussian scale factor for MAD
    for i in range(n):
        lo = max(0, i - window_half)
        hi = min(n, i + window_half + 1)
        win = arr[lo:hi]
        med = float(np.median(win))
        mad = float(np.median(np.abs(win - med))) * k
        thresh = max(n_sigma * mad, 1.5)
        if abs(arr[i] - med) > thresh:
            out[i] = med
            outlier_indices.append(i)
    return [round(float(v), 3) for v in out], outlier_indices


def savitzky_golay(values: Iterable[float], window: int = 7, poly_order: int = 2) -> list[float]:
    """Pure-NumPy Savitzky-Golay polynomial smoothing filter (zero SciPy dependency)."""
    y = np.asarray(list(values), dtype=float)
    n = len(y)
    if n == 0:
        return []
    w = min(window if window % 2 == 1 else window + 1, n if n % 2 == 1 else n - 1)
    if w < 3 or w <= poly_order:
        return [round(float(v), 3) for v in y]

    half = (w - 1) // 2
    x = np.arange(-half, half + 1, dtype=float)
    A = np.vander(x, poly_order + 1, increasing=True)
    # Solve (A^T A)^{-1} A^T row 0 for smoothing weights
    pinv = np.linalg.pinv(A)
    coeffs = pinv[0]

    # Mirror-pad ends to avoid boundary artifacts
    padded = np.pad(y, (half, half), mode="edge")
    smoothed = np.convolve(padded, coeffs[::-1], mode="valid")
    return [round(float(v), 3) for v in smoothed]


def ewma_smooth(values: Iterable[float], alpha: float = 0.3) -> list[float]:
    vals = list(values)
    if not vals:
        return []
    a = max(0.01, min(1.0, alpha))
    out = [float(vals[0])]
    for v in vals[1:]:
        out.append(a * float(v) + (1.0 - a) * out[-1])
    return [round(v, 3) for v in out]


def decompose_fading(values: Iterable[float], slow_window: int = 9) -> dict[str, object]:
    """Separate log-normal shadowing (local mean) from fast Rayleigh/Rician multipath fading."""
    raw = np.asarray(list(values), dtype=float)
    if len(raw) == 0:
        return {"raw": [], "shadowing": [], "fast_fading": [], "shadowing_std_db": 0.0, "fast_fading_std_db": 0.0}
    shadowing = np.asarray(savitzky_golay(raw, window=slow_window, poly_order=2), dtype=float)
    fast = raw - shadowing
    return {
        "raw": [round(float(v), 3) for v in raw],
        "shadowing": [round(float(v), 3) for v in shadowing],
        "fast_fading": [round(float(v), 3) for v in fast],
        "shadowing_std_db": round(float(np.std(shadowing)), 3),
        "fast_fading_std_db": round(float(np.std(fast)), 3),
    }


def doppler_metrics(speed_mps: float, freq_mhz: float) -> dict[str, float]:
    """Compute maximum Doppler shift f_d = v * f_c / c and Clarke coherence time."""
    v = max(0.0, float(speed_mps))
    fc_hz = max(1e6, float(freq_mhz) * 1e6)
    fd = (v * fc_hz) / SPEED_OF_LIGHT_MPS
    tc_ms = (0.423 / fd * 1000.0) if fd > 1e-6 else float("inf")
    wavelength_m = SPEED_OF_LIGHT_MPS / fc_hz
    return {
        "speed_mps": round(v, 3),
        "freq_mhz": round(freq_mhz, 2),
        "wavelength_m": round(wavelength_m, 4),
        "max_doppler_hz": round(fd, 2),
        "coherence_time_ms": round(tc_ms, 2) if math.isfinite(tc_ms) else 999999.0,
    }


def rf_quality_score(
    rsrp_dbm: float | None,
    rsrq_db: float | None = None,
    sinr_db: float | None = None,
) -> float:
    """Compute 0..100 standardized cellular RF link quality index (RSRP + RSRQ + SINR)."""
    if rsrp_dbm is None:
        return 0.0
    # RSRP [-125 .. -65] -> 0..55 pts
    rsrp_pts = max(0.0, min(1.0, (rsrp_dbm + 125.0) / 60.0)) * 55.0
    if sinr_db is not None:
        # SINR [-5 .. 25] -> 0..30 pts
        sinr_pts = max(0.0, min(1.0, (sinr_db + 5.0) / 30.0)) * 30.0
    else:
        sinr_pts = 15.0
    if rsrq_db is not None:
        # RSRQ [-20 .. -3] -> 0..15 pts
        rsrq_pts = max(0.0, min(1.0, (rsrq_db + 20.0) / 17.0)) * 15.0
    else:
        rsrq_pts = 7.5
    return round(rsrp_pts + sinr_pts + rsrq_pts, 1)


def is_tower_active(rsrp_dbm: float | None, threshold_dbm: float = -105.0) -> bool:
    """Correct dBm comparison: stronger signal has HIGHER (less negative) dBm value (>= threshold)."""
    if rsrp_dbm is None:
        return False
    return float(rsrp_dbm) >= float(threshold_dbm)


class HandoverAnalyzer:
    """Detects 3GPP Event A3 candidates, actual serving cell handovers, ping-pong loops & RAT transitions."""

    def __init__(self, a3_offset_db: float = 3.0, ttt_ms: int = 320, pingpong_window_ms: int = 15000) -> None:
        self.a3_offset_db = a3_offset_db
        self.ttt_ms = ttt_ms
        self.pingpong_window_ms = pingpong_window_ms
        self.current_key: str | None = None
        self.current_pci: int | None = None
        self.current_rat: str = "UNKNOWN"
        self.current_rsrp: float | None = None
        self.last_switch_ms: int = 0
        self.prev_key: str | None = None
        self.events: list[HandoverEvent] = []
        self._a3_candidate_start: dict[str, int] = {}

    def process(
        self,
        timestamp_ms: int,
        serving_key: str | None,
        serving_pci: int | None,
        serving_rat: str,
        serving_rsrp: float | None,
        neighbors: list[dict],
        lat: float | None = None,
        lon: float | None = None,
    ) -> list[HandoverEvent]:
        emitted: list[HandoverEvent] = []
        if serving_key and self.current_key and serving_key != self.current_key:
            dt = timestamp_ms - self.last_switch_ms
            if self.prev_key == serving_key and dt <= self.pingpong_window_ms:
                etype = "PING_PONG"
                detail = f"Reverted to {serving_key} within {dt / 1000.0:.1f}s"
            elif self.current_rat != serving_rat:
                rank = {"GSM": 1, "WCDMA": 2, "LTE": 3, "LTE_CA": 4, "NR": 5, "5G_NSA": 5, "5G_NR_SA": 6}
                r_old = rank.get(self.current_rat, 0)
                r_new = rank.get(serving_rat, 0)
                etype = "RAT_UPGRADE" if r_new > r_old else "RAT_FALLBACK"
                detail = f"{self.current_rat} -> {serving_rat}"
            else:
                etype = "HANDOVER"
                detail = f"PCI {self.current_pci} -> {serving_pci}"

            ev = HandoverEvent(
                timestamp_ms=timestamp_ms,
                event_type=etype,
                from_key=self.current_key,
                to_key=serving_key,
                from_pci=self.current_pci,
                to_pci=serving_pci,
                from_rat=self.current_rat,
                to_rat=serving_rat,
                from_rsrp_dbm=self.current_rsrp,
                to_rsrp_dbm=serving_rsrp,
                lat=lat,
                lon=lon,
                details=detail,
            )
            self.events.append(ev)
            emitted.append(ev)
            self.prev_key = self.current_key
            self.last_switch_ms = timestamp_ms

        if serving_key:
            self.current_key = serving_key
            self.current_pci = serving_pci
            self.current_rat = serving_rat
            self.current_rsrp = serving_rsrp

        # Check 3GPP A3 condition against neighbors
        if serving_rsrp is not None:
            active_candidates = set()
            for nb in neighbors:
                n_rsrp = nb.get("rsrp_dbm")
                n_key = nb.get("cell_key") or f"pci:{nb.get('pci')}"
                if n_rsrp is not None and n_rsrp >= serving_rsrp + self.a3_offset_db:
                    active_candidates.add(n_key)
                    if n_key not in self._a3_candidate_start:
                        self._a3_candidate_start[n_key] = timestamp_ms
                    elif timestamp_ms - self._a3_candidate_start[n_key] >= self.ttt_ms:
                        # Emit A3 trigger once per candidate dwell
                        self._a3_candidate_start[n_key] = timestamp_ms + 30000
                        ev = HandoverEvent(
                            timestamp_ms=timestamp_ms,
                            event_type="A3_TRIGGER",
                            from_key=serving_key or "unknown",
                            to_key=n_key,
                            from_pci=serving_pci,
                            to_pci=nb.get("pci"),
                            from_rat=serving_rat,
                            to_rat=str(nb.get("rat", serving_rat)),
                            from_rsrp_dbm=serving_rsrp,
                            to_rsrp_dbm=n_rsrp,
                            lat=lat,
                            lon=lon,
                            details=f"Neighbor +{n_rsrp - serving_rsrp:.1f} dB >= A3 offset {self.a3_offset_db} dB",
                        )
                        self.events.append(ev)
                        emitted.append(ev)
            for k in list(self._a3_candidate_start.keys()):
                if k not in active_candidates:
                    del self._a3_candidate_start[k]

        return emitted
