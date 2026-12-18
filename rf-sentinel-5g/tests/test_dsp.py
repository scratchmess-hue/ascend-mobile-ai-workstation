import math

from rf_sentinel.dsp import (
    AdaptiveKalman1D,
    HandoverAnalyzer,
    decompose_fading,
    doppler_metrics,
    hampel_filter,
    is_tower_active,
    rf_quality_score,
    savitzky_golay,
)


def test_dbm_active_threshold_logic():
    # Original user bug: -75 < -70 was marked active; -65 is STRONGER than -70!
    assert is_tower_active(-65.0, -70.0) is True
    assert is_tower_active(-70.0, -70.0) is True
    assert is_tower_active(-75.0, -70.0) is False
    assert is_tower_active(None, -105.0) is False


def test_kalman_hampel_savgol_and_fading():
    raw = [-80.0, -81.0, -79.5, -118.0, -80.2, -81.1, -80.4, -82.0, -81.5]
    cleaned, outliers = hampel_filter(raw, window_half=2, n_sigma=3.0)
    assert 3 in outliers  # -118 dBm multipath spike rejected
    assert cleaned[3] > -85.0

    sg = savitzky_golay(cleaned, window=5, poly_order=2)
    assert len(sg) == len(raw)

    kf = AdaptiveKalman1D()
    steps = [kf.update(val, 1000 + i * 1000) for i, val in enumerate(raw)]
    assert steps[3].is_anomaly is True
    assert steps[3].filtered > -92.0  # Huber innovation gating resists outlier pull

    fading = decompose_fading(raw, slow_window=5)
    assert len(fading["shadowing"]) == len(raw)
    assert fading["fast_fading_std_db"] > 0.0


def test_doppler_quality_and_handover_pingpong():
    dop = doppler_metrics(speed_mps=30.0, freq_mhz=3500.0)
    assert math.isclose(dop["max_doppler_hz"], 350.24, rel_tol=0.01)

    q_good = rf_quality_score(-75.0, -6.0, 22.0)
    q_poor = rf_quality_score(-118.0, -18.0, -2.0)
    assert q_good > 80.0 > q_poor

    ho = HandoverAnalyzer(a3_offset_db=3.0, ttt_ms=200, pingpong_window_ms=10000)
    # T0: serving cell A
    ho.process(1000, "A", 101, "NR", -90.0, [{"cell_key": "B", "pci": 102, "rat": "NR", "rsrp_dbm": -85.0}])
    # T1 (300ms later): neighbor B satisfies A3 for >200ms -> A3_TRIGGER
    evs = ho.process(1300, "A", 101, "NR", -90.0, [{"cell_key": "B", "pci": 102, "rat": "NR", "rsrp_dbm": -85.0}])
    assert any(e.event_type == "A3_TRIGGER" for e in evs)
    # T2: switched to B, then T3: rapidly switched back to A -> PING_PONG
    evs2 = ho.process(2000, "B", 102, "NR", -84.0, [])
    assert any(e.event_type == "HANDOVER" for e in evs2)
    evs3 = ho.process(5000, "A", 101, "NR", -82.0, [])
    assert any(e.event_type == "PING_PONG" for e in evs3)
