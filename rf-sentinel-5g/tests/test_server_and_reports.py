import json

from fastapi.testclient import TestClient

from rf_sentinel.server import create_app


def test_fastapi_endpoints_and_exports(tmp_path):
    app = create_app(db_path=tmp_path / "test_rf.db", initial_mode="simulation")
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["ok"] is True

        # Switch to simulation and collect samples
        client.post("/api/mode", json={"mode": "simulation"})
        for _ in range(5):
            r = client.get("/api/sample?refresh=1")
            assert r.status_code == 200

        st = client.get("/api/state")
        assert st.status_code == 200
        body = st.json()
        assert len(body["timeline"]) >= 5
        assert len(body["towers"]) >= 1

        # Exports
        gj = client.get("/api/export/geojson")
        assert gj.status_code == 200
        assert gj.json()["type"] == "FeatureCollection"

        csv_r = client.get("/api/export/csv")
        assert csv_r.status_code == 200
        assert "rsrp_kalman" in csv_r.text

        kml_r = client.get("/api/export/kml")
        assert kml_r.status_code == 200
        assert "<kml" in kml_r.text

        svg_r = client.get("/api/export/svg")
        assert svg_r.status_code == 200
        assert "<svg" in svg_r.text

        html_r = client.get("/api/export/html")
        assert html_r.status_code == 200
        assert "RF Sentinel 5G" in html_r.text

        apk_r = client.get("/api/bridge/apk")
        assert apk_r.status_code == 200
        assert apk_r.content[:2] == b"PK"

        # RF calculators
        lb = client.post("/api/rf/link-budget", json={"freq_mhz": 3500, "bandwidth_mhz": 100})
        assert lb.status_code == 200
        assert lb.json()["eirp_dbm"] > 0

        nr = client.post("/api/rf/nr-throughput", json={"bandwidth_mhz": 100, "scs_khz": 30, "mimo_layers": 4, "modulation_order_qm": 8})
        assert nr.status_code == 200
        assert nr.json()["peak_dl_mbps"] > 1000

        bl = client.post("/api/rf/band-lookup", json={"rat": "NR", "arfcn": 633334, "ci": 167940097})
        assert bl.status_code == 200
        assert bl.json()["band"] == "n78"

        # CSV import
        csv_log = (
            "timestamp_ms,rat,mcc,mnc,ci,pci,arfcn,rsrp,rsrq,sinr,ta,lat,lon\n"
            "1760000001000,NR,429,01,167940097,101,633334,-78,-7,20,8,27.7108,85.3251\n"
            "1760000002000,NR,429,01,167940097,101,633334,-82,-8,18,10,27.7115,85.3258\n"
        )
        imp = client.post("/api/import", json={"content": csv_log, "reset_before": True})
        assert imp.status_code == 200
        assert imp.json()["imported_frames"] == 2
        assert json.loads(client.get("/api/export/geojson").text)["type"] == "FeatureCollection"

        # Live WebSocket telemetry stream check
        with client.websocket_connect("/ws/live") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "init"
            assert len(init_msg["timeline"]) >= 2
            ws.send_text("ping")
            assert ws.receive_text() == "pong"

        # Calculator edge endpoints
        pl = client.post("/api/rf/pathloss", json={"freq_mhz": 3500, "scenario": "UMi", "max_distance_m": 1500})
        assert pl.status_code == 200
        assert len(pl.json()["distances_m"]) == 25

        fr = client.post("/api/rf/fresnel", json={"distance_km": 4.0, "freq_mhz": 3500})
        assert fr.status_code == 200
        assert fr.json()["fresnel_r1_radius_m"] > 0

        ex = client.post("/api/rf/exposure", json={"eirp_dbm": 62, "distance_m": 20, "freq_mhz": 3500, "unit_dbm": -75})
        assert ex.status_code == 200
        assert ex.json()["compliant"] is True

        # Static HTML UI served cleanly
        ui = client.get("/")
        assert ui.status_code == 200
        assert "RF SENTINEL 5G" in ui.text
        assert "geoCanvas" in ui.text
