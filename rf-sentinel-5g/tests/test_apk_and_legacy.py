import zipfile
from datetime import datetime, timezone
from pathlib import Path

from legacy_cell_tracer_fixed import Antenna, SignalData, generate_report, trace_cell_tower


def test_legacy_fixed_tracer_and_apk_artifact(tmp_path):
    # Verify Android Bridge APK artifact exists & has valid ZIP + AndroidManifest + classes.dex
    apk = Path(__file__).resolve().parent.parent / "android_bridge" / "dist" / "RF-Sentinel-Bridge-v1.0.0.apk"
    assert apk.exists()
    with zipfile.ZipFile(apk) as z:
        names = set(z.namelist())
        assert "AndroidManifest.xml" in names
        assert "classes.dex" in names
        assert "resources.arsc" in names

    # Verify fixed legacy API semantics (-65 >= -70 is active; -75 is NOT active!)
    towers = [
        Antenna(1, "Tower A", "lte", 27.7108, 85.3251),
        Antenna(2, "Tower B", "5g", 27.7130, 85.3280),
    ]
    now = datetime.now(timezone.utc)
    sigs = [
        SignalData(now, -75.0, 1, 27.7108, 85.3251, "LTE"),
        SignalData(now, -65.0, 2, 27.7130, 85.3280, "NR"),
    ]
    rep = generate_report(towers, sigs, active_threshold_dbm=-70.0)
    assert len(rep["Active Towers"]) == 1
    assert rep["Active Towers"][0]["Tower ID"] == 2
    assert len(rep["Inactive Towers"]) == 1
    assert rep["Inactive Towers"][0]["Tower ID"] == 1

    # End-to-end headless trace run in both sandbox (real hardware) and simulation modes
    res_sim = trace_cell_tower(mode="simulation", samples=6, out_dir=tmp_path / "sim_reports")
    assert res_sim["towers_count"] >= 3
    assert Path(res_sim["html_report"]).exists()
    assert Path(res_sim["geojson"]).exists()

    res_auto = trace_cell_tower(mode="auto", samples=2, out_dir=tmp_path / "auto_reports")
    assert res_auto["source"] in ("android_bridge", "adb_dumpsys", "vscodroid_sandbox_probe")
    assert Path(res_auto["html_report"]).exists()


def test_crash_proof_boundary_and_sentinel_cleaning():
    from rf_sentinel.models import clean_int, clean_num
    from rf_sentinel.rf_engineering import convert_rf_units, pathloss_3gpp_38901
    from rf_sentinel.telemetry.common import enrich_cell

    # Android UNAVAILABLE sentinels (2147483647) & NaN must never leak
    assert clean_num(2147483647) is None
    assert clean_num(float("nan")) is None
    assert clean_int(2147483647) is None
    cell = enrich_cell({"rat": "NR", "pci": 2147483647, "rsrp": 2147483647, "arfcn": -1})
    assert cell.pci is None
    assert cell.rsrp_dbm is None
    assert cell.active is False

    # Extreme distances / frequencies never raise ZeroDivisionError or ValueError
    assert pathloss_3gpp_38901(0.0, 0.0, "RMa", los=False) > 0
    assert pathloss_3gpp_38901(1000.0, 28000.0, "UMi", los=True) > 0
    assert convert_rf_units(-174.0)["mw"] > 0
