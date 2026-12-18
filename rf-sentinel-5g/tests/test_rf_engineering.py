import math

from rf_sentinel.rf_engineering import (
    analyze_pci_plan,
    compute_link_budget,
    convert_rf_units,
    fresnel_zone_analysis,
    fspl_db,
    invert_pathloss_distance_m,
    nr_peak_throughput_mbps,
    pathloss_3gpp_38901,
    rf_exposure_icnirp,
    shannon_capacity_mbps,
    timing_advance_distance_m,
)


def test_link_budget_and_pathloss():
    lb = compute_link_budget(freq_mhz=3500.0, bandwidth_mhz=100.0, tx_power_dbm=46.0, tx_antenna_gain_dbi=18.0, distance_m=500.0)
    assert lb["eirp_dbm"] == 62.5
    assert lb["path_loss_at_distance_db"] > lb["fspl_at_distance_db"]
    assert lb["estimated_cell_radius_m"] > 100.0

    pl_los = pathloss_3gpp_38901(500.0, 3500.0, "UMa", los=True)
    pl_nlos = pathloss_3gpp_38901(500.0, 3500.0, "UMa", los=False)
    assert pl_nlos > pl_los > fspl_db(500.0, 3500.0) - 5.0

    inv = invert_pathloss_distance_m(pl_nlos, 3500.0, "UMa", los=False)
    assert math.isclose(inv, 500.0, rel_tol=0.03)


def test_nr_throughput_ta_fresnel_pci_and_exposure():
    # 100 MHz, 30 kHz SCS (273 PRBs), 4 layers, 256QAM -> ~1.6 Gbps TDD DL
    nr = nr_peak_throughput_mbps(bandwidth_mhz=100.0, scs_khz=30, mimo_layers=4, modulation_order_qm=8, tdd_dl_ratio=0.75)
    assert nr["n_prb"] == 273
    assert 1400.0 <= nr["peak_dl_mbps"] <= 1900.0
    assert shannon_capacity_mbps(100.0, 20.0, mimo_layers=4) > 1000.0

    assert math.isclose(timing_advance_distance_m("LTE", ta=10), 781.2, abs_tol=0.1)
    assert math.isclose(timing_advance_distance_m("NR", ta=10, scs_khz=30), 195.3, abs_tol=0.1)
    assert math.isclose(timing_advance_distance_m("NR", ta_micros=2.0), 299.79, abs_tol=0.5)

    fr = fresnel_zone_analysis(distance_km=4.0, freq_mhz=3500.0, obstacle_clearance_m=20.0)
    assert fr["fresnel_r1_radius_m"] > 8.0
    assert fr["clearance_ok"] is True

    pci = analyze_pci_plan([
        {"arfcn": 633334, "pci": 101, "ci": 1},
        {"arfcn": 633334, "pci": 104, "ci": 2},  # Mod-3 conflict (101 % 3 == 104 % 3 == 2)
        {"arfcn": 633334, "pci": 101, "ci": 3},  # Exact PCI collision!
    ])
    assert pci["collision_count"] == 1
    assert pci["mod3_count"] >= 1
    assert pci["healthy"] is False

    exp = rf_exposure_icnirp(eirp_dbm=62.0, distance_m=20.0, freq_mhz=3500.0)
    assert exp["compliant"] is True
    units = convert_rf_units(30.0)
    assert math.isclose(units["watts"], 1.0, rel_tol=1e-6)
    assert units["dbuv_50ohm"] == 137.0
