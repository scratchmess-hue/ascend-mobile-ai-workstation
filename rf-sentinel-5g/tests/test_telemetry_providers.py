import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from rf_sentinel.telemetry.adb_dumpsys import parse_dumpsys_cellinfo, parse_dumpsys_location
from rf_sentinel.telemetry.android_bridge import AndroidBridgeProvider
from rf_sentinel.telemetry.manager import TelemetryManager
from rf_sentinel.telemetry.replay import load_drive_log
from rf_sentinel.telemetry.sandbox_probe import SandboxHardwareProbe


def test_sandbox_hardware_probe_live_on_device():
    probe = SandboxHardwareProbe()
    frame = probe.fetch()
    assert frame.source == "vscodroid_sandbox_probe"
    assert frame.hardware_verified is True
    assert frame.timestamp_ms > 0
    # Verify real properties parsed cleanly without crashing
    assert isinstance(frame.network_metrics, dict)


def test_android_bridge_provider_parses_nr_and_lte_payload():
    sample_payload = {
        "ok": True,
        "source": "android_bridge",
        "seq": 7,
        "timestamp_ms": 1760000007000,
        "device": {"manufacturer": "Motorola", "model": "XT2429-2", "sdk": 35},
        "permissions": {"fine_location": True, "coarse_location": True, "read_phone_state": True},
        "telephony": {
            "operator_name": "Namaste",
            "operator_numeric": "42901",
            "data_network_label": "5G_NSA",
            "override_network_label": "5G_NSA",
            "is_ntn": False,
            "roaming": False,
        },
        "location": {
            "available": True,
            "lat": 27.7108,
            "lon": 85.3251,
            "altitude_m": 1320.0,
            "accuracy_m": 4.2,
            "speed_mps": 6.5,
            "bearing_deg": 45.0,
            "provider": "gps",
            "fix_time_ms": 1760000007000,
        },
        "gnss": {
            "total": 2,
            "used_in_fix": 2,
            "satellites": [
                {"svid": 12, "constellation": "GPS", "cn0_dbhz": 39.5, "elevation_deg": 55.0, "azimuth_deg": 120.0, "used_in_fix": True},
                {"svid": 24, "constellation": "GALILEO", "cn0_dbhz": 36.2, "elevation_deg": 48.0, "azimuth_deg": 240.0, "used_in_fix": True},
            ],
        },
        "cells": [
            {
                "registered": True,
                "connection_status": "PRIMARY_SERVING",
                "rat": "NR",
                "mcc": "429",
                "mnc": "01",
                "ci": 167940097,
                "pci": 101,
                "tac": 30101,
                "arfcn": 633334,
                "rsrp": -79,
                "rsrq": -8,
                "sinr": 21,
                "timing_advance_us": 2.4,
            },
            {
                "registered": False,
                "connection_status": "NEIGHBOR",
                "rat": "LTE",
                "mcc": "429",
                "mnc": "01",
                "ci": 3276801,
                "pci": 204,
                "tac": 30101,
                "arfcn": 1300,
                "rsrp": -91,
                "rsrq": -11,
                "sinr": 12,
                "timing_advance": 4,
            },
        ],
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"ok": True} if self.path == "/health" else sample_payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        provider = AndroidBridgeProvider(base_url=f"http://127.0.0.1:{port}")
        assert provider.is_available() is True
        frame = provider.fetch()
        assert frame is not None
        assert frame.hardware_verified is True
        assert frame.serving_cell is not None
        assert frame.serving_cell.band == "n78"
        assert frame.serving_cell.gnb_id == (167940097 >> 12)
        assert frame.cells[1].band == "B3"
        assert frame.cells[1].ta_distance_m == 4 * 78.12
        assert frame.location.lat == 27.7108
        assert len(frame.gnss_satellites) == 2
    finally:
        srv.shutdown()
        srv.server_close()


def test_adb_dumpsys_and_csv_log_parsers():
    dump = """
    CellInfoLte:{mRegistered=YES mCellConnectionStatus=1 CellIdentityLte:{ mCi=3276801 mPci=204 mTac=30101 mEarfcn=1300 mBandwidth=20000 mMcc=429 mMnc=01} CellSignalStrengthLte:{ rssi=-65 rsrp=-84 rsrq=-9 rssnr=16 cqi=12 timingAdvance=5 }}
    """
    cells = parse_dumpsys_cellinfo(dump)
    assert len(cells) == 1
    assert cells[0]["pci"] == "204"
    assert cells[0]["rsrp"] == "-84"

    loc = parse_dumpsys_location("Location[gps 27.710800,85.325100 hAcc=4.5 alt=1325.0 vel=2.1]")
    assert loc.available is True
    assert loc.lat == 27.7108

    csv_txt = "timestamp_ms,rat,mcc,mnc,ci,pci,arfcn,rsrp,rsrq,sinr,ta,lat,lon\n1760000001000,NR,429,01,167940097,101,633334,-79,-8,19,10,27.7108,85.3251\n"
    frames = load_drive_log(csv_txt)
    assert len(frames) == 1
    assert frames[0].cells[0].band == "n78"


def test_telemetry_manager_simulation_cascade():
    mgr = TelemetryManager(mode="simulation")
    f = mgr.sample()
    assert f.source == "simulation_3gpp_drivetest"
    assert len(f.cells) == 5
    assert f.location.available is True
