"""WGS84 Geodesy, Trajectory 2D Kalman Smoothing & Levenberg-Marquardt Cell Tower Multilateration."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

import numpy as np

EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def destination_point(lat: float, lon: float, bearing_deg: float, distance_m: float) -> tuple[float, float]:
    """Project forward along WGS84 sphere from (lat, lon) by distance_m at bearing_deg."""
    ang = distance_m / EARTH_RADIUS_M
    br = math.radians(bearing_deg)
    p1 = math.radians(lat)
    l1 = math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(ang) + math.cos(p1) * math.sin(ang) * math.cos(br))
    l2 = l1 + math.atan2(math.sin(br) * math.sin(ang) * math.cos(p1), math.cos(ang) - math.sin(p1) * math.sin(p2))
    return round(math.degrees(p2), 7), round(((math.degrees(l2) + 540.0) % 360.0) - 180.0, 7)


def latlon_to_local_xy(lat: float, lon: float, ref_lat: float, ref_lon: float) -> tuple[float, float]:
    """Equirectangular local tangent plane (East X, North Y in meters)."""
    cos_lat = math.cos(math.radians(ref_lat))
    x = math.radians(lon - ref_lon) * EARTH_RADIUS_M * cos_lat
    y = math.radians(lat - ref_lat) * EARTH_RADIUS_M
    return x, y


def local_xy_to_latlon(x: float, y: float, ref_lat: float, ref_lon: float) -> tuple[float, float]:
    cos_lat = max(1e-6, math.cos(math.radians(ref_lat)))
    lat = ref_lat + math.degrees(y / EARTH_RADIUS_M)
    lon = ref_lon + math.degrees(x / (EARTH_RADIUS_M * cos_lat))
    return round(lat, 7), round(lon, 7)


@dataclass
class TowerObservation:
    lat: float
    lon: float
    rsrp_dbm: float
    ta_distance_m: float | None = None
    timestamp_ms: int = 0


def estimate_tower_location(
    observations: Iterable[TowerObservation],
    path_loss_exp: float = 3.2,
    p0_1m_dbm: float = -35.0,
) -> dict[str, object]:
    """Localize cell tower from moving UE observations via Levenberg-Marquardt RSRP+TA multilateration.

    Falls back cleanly to RSRP-weighted centroid when observations are sparse or spatially clustered.
    """
    obs = [o for o in observations if -150.0 <= o.rsrp_dbm <= -20.0]
    if not obs:
        return {"lat": None, "lon": None, "uncertainty_m": 9999.0, "method": "none"}

    # RSRP-weighted centroid initialization (stronger signals carry higher weight)
    weights = np.array([10.0 ** ((o.rsrp_dbm + 120.0) / 15.0) for o in obs], dtype=float)
    weights /= max(float(np.sum(weights)), 1e-12)
    ref_lat = float(np.sum(weights * np.array([o.lat for o in obs])))
    ref_lon = float(np.sum(weights * np.array([o.lon for o in obs])))

    if len(obs) < 4:
        return {
            "lat": round(ref_lat, 7),
            "lon": round(ref_lon, 7),
            "uncertainty_m": 350.0 if len(obs) > 1 else 650.0,
            "method": "rsrp_weighted_centroid",
        }

    pts = np.array([latlon_to_local_xy(o.lat, o.lon, ref_lat, ref_lon) for o in obs], dtype=float)
    span_m = float(np.max(np.linalg.norm(pts, axis=1)))
    if span_m < 35.0:
        # Stationary UE -> cannot triangulate geometry, return weighted centroid with honest uncertainty
        ta_vals = [o.ta_distance_m for o in obs if o.ta_distance_m is not None and o.ta_distance_m > 0]
        unc = float(np.mean(ta_vals)) if ta_vals else 500.0
        return {
            "lat": round(ref_lat, 7),
            "lon": round(ref_lon, 7),
            "uncertainty_m": round(max(120.0, unc), 1),
            "method": "stationary_centroid",
        }

    # Check spatial rank (avoid collinearity degeneration)
    cov = np.cov(pts.T)
    eigvals = np.linalg.eigvalsh(cov)
    if float(np.min(eigvals)) < 25.0:
        # Nearly 1D line drive -> regularized centroid + slight offset along strongest gradient
        return {
            "lat": round(ref_lat, 7),
            "lon": round(ref_lon, 7),
            "uncertainty_m": round(max(120.0, span_m * 0.45), 1),
            "method": "collinear_centroid",
        }

    # Estimate range from RSRP and/or Timing Advance
    ranges = []
    sig_w = []
    for o in obs:
        d_rsrp = max(15.0, min(15000.0, 10.0 ** ((p0_1m_dbm - o.rsrp_dbm) / (10.0 * path_loss_exp))))
        if o.ta_distance_m is not None and o.ta_distance_m > 0:
            # Fuse TA distance (precise ring) with RSRP range
            d_est = 0.7 * o.ta_distance_m + 0.3 * d_rsrp
            w = 2.0
        else:
            d_est = d_rsrp
            w = 1.0
        ranges.append(d_est)
        sig_w.append(w)

    r_arr = np.asarray(ranges, dtype=float)
    w_arr = np.asarray(sig_w, dtype=float)

    # Optimize [tx, ty, scale_bias] via damped Gauss-Newton (Levenberg-Marquardt)
    state = np.array([0.0, 0.0, 1.0], dtype=float)
    lam = 1e-2
    for _ in range(30):
        tx, ty, s = state
        dx = tx - pts[:, 0]
        dy = ty - pts[:, 1]
        dist = np.sqrt(dx * dx + dy * dy + 25.0)
        res = w_arr * (dist - s * r_arr)
        J = np.column_stack([w_arr * dx / dist, w_arr * dy / dist, -w_arr * r_arr])
        H = J.T @ J + lam * np.diag([1.0, 1.0, 50.0])
        g = J.T @ res
        try:
            step = -np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            break
        state_new = state + step
        state_new[2] = max(0.35, min(2.5, state_new[2]))
        # Guard wild divergence (>15 km away from drive centroid)
        if math.hypot(state_new[0], state_new[1]) > 15000.0:
            lam *= 5.0
            continue
        state = state_new
        if np.linalg.norm(step[:2]) < 0.25:
            break

    est_lat, est_lon = local_xy_to_latlon(float(state[0]), float(state[1]), ref_lat, ref_lon)
    final_dist = np.sqrt((state[0] - pts[:, 0]) ** 2 + (state[1] - pts[:, 1]) ** 2)
    rmse = float(np.sqrt(np.mean((final_dist - state[2] * r_arr) ** 2)))
    return {
        "lat": est_lat,
        "lon": est_lon,
        "uncertainty_m": round(max(18.0, min(2500.0, rmse)), 1),
        "method": "lm_multilateration",
    }


class TrajectoryKalman2D:
    """2D constant-velocity Kalman tracker for UE geographic movement [x, y, vx, vy] in local meters."""

    def __init__(self, ref_lat: float, ref_lon: float) -> None:
        self.ref_lat = ref_lat
        self.ref_lon = ref_lon
        self.state: np.ndarray | None = None
        self.P = np.eye(4, dtype=float) * 25.0
        self.last_t_ms: int | None = None
        self.total_distance_m: float = 0.0
        self._prev_latlon: tuple[float, float] | None = None

    def update(self, lat: float, lon: float, accuracy_m: float | None, timestamp_ms: int) -> dict[str, float]:
        x, y = latlon_to_local_xy(lat, lon, self.ref_lat, self.ref_lon)
        r_var = max(9.0, float(accuracy_m or 15.0) ** 2)
        if self.state is None:
            self.state = np.array([x, y, 0.0, 0.0], dtype=float)
            self.last_t_ms = timestamp_ms
            self._prev_latlon = (lat, lon)
            return {
                "smooth_lat": lat,
                "smooth_lon": lon,
                "speed_mps": 0.0,
                "heading_deg": 0.0,
                "total_distance_m": 0.0,
            }

        dt = max(0.1, min(60.0, (timestamp_ms - (self.last_t_ms or timestamp_ms)) / 1000.0))
        self.last_t_ms = timestamp_ms
        F = np.array(
            [
                [1.0, 0.0, dt, 0.0],
                [0.0, 1.0, 0.0, dt],
                [0.0, 0.0, 0.9, 0.0],
                [0.0, 0.0, 0.0, 0.9],
            ],
            dtype=float,
        )
        Q = np.diag([0.5 * dt, 0.5 * dt, 1.5 * dt, 1.5 * dt])
        x_pred = F @ self.state
        P_pred = F @ self.P @ F.T + Q
        H = np.array([[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]], dtype=float)
        R = np.diag([r_var, r_var])
        S = H @ P_pred @ H.T + R
        K = P_pred @ H.T @ np.linalg.inv(S)
        z = np.array([x, y], dtype=float)
        self.state = x_pred + K @ (z - H @ x_pred)
        self.P = (np.eye(4) - K @ H) @ P_pred

        slat, slon = local_xy_to_latlon(float(self.state[0]), float(self.state[1]), self.ref_lat, self.ref_lon)
        if self._prev_latlon is not None:
            step_d = haversine_m(self._prev_latlon[0], self._prev_latlon[1], slat, slon)
            if step_d >= 0.5:
                self.total_distance_m += step_d
        self._prev_latlon = (slat, slon)

        vx, vy = float(self.state[2]), float(self.state[3])
        speed = math.hypot(vx, vy)
        heading = (math.degrees(math.atan2(vx, vy)) + 360.0) % 360.0 if speed > 0.2 else 0.0
        return {
            "smooth_lat": slat,
            "smooth_lon": slon,
            "speed_mps": round(speed, 2),
            "heading_deg": round(heading, 1),
            "total_distance_m": round(self.total_distance_m, 2),
        }
