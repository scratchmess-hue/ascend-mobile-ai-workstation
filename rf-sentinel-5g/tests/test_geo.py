import math

from rf_sentinel.geo import (
    TowerObservation,
    TrajectoryKalman2D,
    destination_point,
    estimate_tower_location,
    haversine_m,
    initial_bearing_deg,
)


def test_wgs84_geodesy_roundtrip():
    lat0, lon0 = 27.7108, 85.3251
    lat1, lon1 = destination_point(lat0, lon0, 60.0, 500.0)
    d = haversine_m(lat0, lon0, lat1, lon1)
    brg = initial_bearing_deg(lat0, lon0, lat1, lon1)
    assert math.isclose(d, 500.0, abs_tol=1.0)
    assert math.isclose(brg, 60.0, abs_tol=0.2)


def test_lm_tower_multilateration_recovery():
    true_lat, true_lon = 27.7150, 85.3300
    obs = []
    # Moving UE drives an arc around the tower with RSRP + Timing Advance measurements
    for idx, az in enumerate(range(0, 330, 30)):
        dist_m = 250.0 + (idx % 3) * 120.0
        ulat, ulon = destination_point(true_lat, true_lon, float(az), dist_m)
        rsrp = -35.0 - 32.0 * math.log10(dist_m)
        obs.append(TowerObservation(lat=ulat, lon=ulon, rsrp_dbm=rsrp, ta_distance_m=dist_m, timestamp_ms=idx * 1000))

    est = estimate_tower_location(obs)
    assert est["method"] == "lm_multilateration"
    err_m = haversine_m(true_lat, true_lon, est["lat"], est["lon"])
    assert err_m < 35.0  # Sub-35m true tower localization accuracy!


def test_trajectory_kalman_2d():
    tk = TrajectoryKalman2D(27.7108, 85.3251)
    p = (27.7108, 85.3251)
    res = None
    for i in range(6):
        lat, lon = destination_point(27.7108, 85.3251, 90.0, i * 15.0)
        res = tk.update(lat, lon, 5.0, i * 1000)
    assert res is not None
    assert res["total_distance_m"] > 50.0
    assert res["speed_mps"] > 5.0
