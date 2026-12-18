"""Integration tests for Workstation Bridge, Ubuntu GUI, Phone-CTL, RF token sync, CLI wrappers & Mobile Compute."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
TOOLS_DIR = WORKSPACE / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))


def test_workstation_bridge_routes_auth_and_stations(tmp_path: Path, monkeypatch) -> None:
    import workstation_bridge as wb  # type: ignore
    from aiohttp import web

    vscodroid_dir = tmp_path / ".vscodroid"
    monkeypatch.setattr(wb, "VSCODROID_DIR", vscodroid_dir)
    monkeypatch.setattr(wb, "TOKEN_FILE", vscodroid_dir / "workstation_bridge_token")
    monkeypatch.setattr(wb, "STATIONS_FILE", vscodroid_dir / "stations.json")
    monkeypatch.setattr(wb, "PID_FILE", vscodroid_dir / "ws.pid")

    tok = wb.get_or_create_token()
    assert tok.startswith("ws_") and len(tok) >= 16

    async def _run() -> None:
        app = web.Application()
        app.router.add_get("/health", wb.handle_health)
        app.router.add_get("/api/status", wb.handle_status)
        app.router.add_route("*", "/api/stations", wb.handle_stations)
        app.router.add_get("/api/rf/pcap", wb.handle_rf_pcap)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        base = f"http://127.0.0.1:{port}"
        try:
            def _fetch(path: str, headers: dict[str, str] | None = None, body: bytes | None = None) -> tuple[int, dict]:
                req = urllib.request.Request(base + path, data=body, headers=headers or {}, method="POST" if body else "GET")
                try:
                    with urllib.request.urlopen(req, timeout=3) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode("utf-8"))

            code, health = await asyncio.to_thread(_fetch, "/health")
            assert code == 200 and health["status"] == "ok"

            code, unauth = await asyncio.to_thread(_fetch, "/api/status")
            assert code == 401 and "Unauthorized" in unauth["error"]

            auth_h = {"Authorization": f"Bearer {tok}"}
            code, st = await asyncio.to_thread(_fetch, "/api/status", auth_h)
            assert code == 200 and st["ok"] is True
            assert {"phone-ctl", "ubuntu-sh", "kali-sh", "rf-analyze"}.issubset(set(st["toolsAvailable"]))

            payload = json.dumps({"id": "custom-lab", "name": "Custom Lab", "kind": "lab", "url": "http://127.0.0.1:8798/"}).encode("utf-8")
            code, post_st = await asyncio.to_thread(_fetch, "/api/stations", {**auth_h, "Content-Type": "application/json"}, payload)
            assert code == 200 and any(s["id"] == "custom-lab" for s in post_st["stations"])

            code, pcap_err = await asyncio.to_thread(_fetch, "/api/rf/pcap", auth_h)
            assert code == 404 and pcap_err["ok"] is False
        finally:
            await runner.cleanup()

    asyncio.run(_run())


def test_workstation_bridge_rejects_foreign_health_on_port(tmp_path: Path, monkeypatch) -> None:
    import pytest
    import workstation_bridge as wb  # type: ignore
    from aiohttp import web

    monkeypatch.setattr(wb, "VSCODROID_DIR", tmp_path / ".vscodroid")
    monkeypatch.setattr(wb, "TOKEN_FILE", tmp_path / ".vscodroid" / "workstation_bridge_token")

    async def _run() -> None:
        async def fake_health(_req):
            return wb.json_response(200, {"ok": True, "service": "rf-sentinel-bridge", "port": 8796})

        app = web.Application()
        app.router.add_get("/health", fake_health)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        try:
            raw = await asyncio.to_thread(wb.probe_health_raw, port)
            assert raw is not None and raw["service"] == "rf-sentinel-bridge"
            live = await asyncio.to_thread(wb.is_online, port)
            assert live is None
            with pytest.raises(RuntimeError, match="rf-sentinel-bridge"):
                await asyncio.to_thread(wb.cmd_start, port)
        finally:
            await runner.cleanup()

    asyncio.run(_run())


def test_ubuntu_gui_offline_assets_and_traversal_guard() -> None:
    import ubuntu_gui as ug  # type: ignore
    from websockets.datastructures import Headers

    async def _run() -> None:
        r_health = await ug.process_http_request(None, SimpleNamespace(path="/health", headers=Headers()))
        assert r_health is not None and r_health.status_code == 200
        h_json = json.loads(r_health.body.decode("utf-8"))
        assert h_json["service"] == "ubuntu-gui-vnc"

        r_idx = await ug.process_http_request(None, SimpleNamespace(path="/", headers=Headers()))
        assert r_idx is not None and r_idx.status_code == 200
        html = r_idx.body.decode("utf-8")
        assert "/novnc/core/rfb.js" in html
        assert "http://" not in html and "https://" not in html

        r_rfb = await ug.process_http_request(None, SimpleNamespace(path="/novnc/core/rfb.js", headers=Headers()))
        assert r_rfb is not None and r_rfb.status_code == 200 and len(r_rfb.body) > 100

        r_trav = await ug.process_http_request(None, SimpleNamespace(path="/novnc/../../package.json", headers=Headers()))
        assert r_trav is not None and r_trav.status_code == 404

    asyncio.run(_run())


def test_android_ctl_and_rf_analyzer_unified_hub_db(tmp_path: Path, monkeypatch) -> None:
    import android_ctl  # type: ignore
    import rf_analyzer  # type: ignore

    db_path = tmp_path / "mobile_hub.db"
    # Initialize real schema via MobileHubStore
    init_js = (
        f"import {{ MobileHubStore }} from '{TOOLS_DIR / 'antigravity-mcp' / 'store.mjs'}'; "
        f"const s = new MobileHubStore('{db_path}'); s.close();"
    )
    subprocess.run(["node", "--input-type=module", "-e", init_js], check=True, timeout=15)

    vscodroid_dir = tmp_path / ".vscodroid"
    tok_file = vscodroid_dir / "phone_mcp_token"

    monkeypatch.delenv("PHONE_MCP_TOKEN", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_PHONE_MCP_TOKEN", raising=False)
    monkeypatch.setattr(android_ctl, "VSCODROID_DIR", vscodroid_dir)
    monkeypatch.setattr(android_ctl, "TOKEN_FILE", tok_file)
    monkeypatch.setattr(android_ctl, "HUB_DB", db_path)

    android_ctl.save_token("omni_test_tok_123")
    assert tok_file.read_text(encoding="utf-8").strip() == "omni_test_tok_123"
    assert android_ctl.load_token() == "omni_test_tok_123"

    # Remove flat token file so rf_analyzer must resolve directly from bridge_kv in mobile_hub.db
    tok_file.unlink()
    assert android_ctl.load_token() == "omni_test_tok_123"

    monkeypatch.setattr(rf_analyzer, "HOME_DIR", tmp_path)
    monkeypatch.setattr(rf_analyzer, "VSCODROID_DIR", vscodroid_dir)
    monkeypatch.setattr(rf_analyzer, "MOBILE_HUB_DB", db_path)
    assert rf_analyzer.load_phone_mcp_token() == "omni_test_tok_123"

    # Verify cmd_status points to latest built APK
    st = android_ctl.cmd_status(SimpleNamespace())
    assert st["omniApkBuilt"] is True
    assert st["omniApkPath"].endswith("Android-Antigravity-Omni-v1.6.0.apk")

    sample_tree = (
        'DISPLAY=0 PKG=com.rfsentinel.bridge SIZE=1080x2306\n'
        '[6] Button text="Grant Permissions" click @(36,437,362,570)\n'
        '[7] Button text="Stop Bridge" click @(376,437,703,570)\n'
    )
    hit = android_ctl.find_mcp_ui_element(sample_tree, "stop bridge")
    assert hit is not None and hit["id"] == 7 and hit["center"] == (539, 503)
    assert android_ctl.find_mcp_ui_element(sample_tree, "nonexistent") is None


def test_cli_wrappers_and_mobile_compute_available() -> None:
    for cmd in ("phone-ctl", "ws-bridge", "ubuntu-gui-ctl", "rf-analyze", "rf-sentinel", "dfir-studio"):
        assert shutil.which(cmd), f"Missing CLI wrapper on PATH: {cmd}"
        res = subprocess.run([cmd, "--help"], capture_output=True, text=True, timeout=15)
        assert res.returncode == 0, f"{cmd} --help failed: {res.stderr}"

    mc = subprocess.run(
        [sys.executable, str(TOOLS_DIR / "mobile_compute.py"), "--bench"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert mc.returncode == 0, mc.stderr
    assert "Adreno (TM) 710" in mc.stdout
    assert "PASS" in mc.stdout
