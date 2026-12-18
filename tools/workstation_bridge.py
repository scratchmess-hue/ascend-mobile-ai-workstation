#!/usr/bin/env python3
"""Persistent Antigravity Workstation Bridge (`ws-bridge`).

Exposes on 127.0.0.1:8796:
  - GET  /health                     -> Live bridge + Desktop (:8792) + tmux status
  - GET  /api/status                 -> Authenticated workstation inventory & sessions
  - POST /api/desktop/start          -> Start Xvnc + Openbox + noVNC + Desktop Chromium (:8792)
  - POST /api/desktop/stop           -> Stop Desktop (:8792)
  - WS   /ws/pty?session=main&token= -> Persistent interactive tmux PTY (linux-sh / bash)
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import hmac
import json
import os
import pty
import re
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import termios
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

HOME = Path(os.environ.get("HOME", "/data/user/0/com.vscodroid/files/home"))
TMP_DIR = Path(os.environ.get("TMPDIR", "/data/user/0/com.vscodroid/cache/tmp"))
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
VSCODROID_DIR = HOME / ".vscodroid"
TOKEN_FILE = VSCODROID_DIR / "workstation_bridge_token"
STATIONS_FILE = VSCODROID_DIR / "stations.json"
PID_FILE = VSCODROID_DIR / "workstation-bridge.pid"
LOG_FILE = VSCODROID_DIR / "workstation-bridge.log"
TMUX_BIN = "/data/user/0/com.vscodroid/files/usr/bin/tmux"
BASH_BIN = "/data/user/0/com.vscodroid/files/usr/bin/bash"
LINUX_SH_BIN = "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/linux-sh"
UBUNTU_SH_BIN = "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/ubuntu-sh"
KALI_SH_BIN = "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/kali-sh"
UBUNTU_GUI_CTL = str(WORKSPACE / "tools" / "ubuntu_gui.py")
PC_BROWSER_CTL = str(WORKSPACE / "tools" / "pc-browser" / "pc_browser_ctl.py")
VENV_PYTHON = str(WORKSPACE / ".venv" / "bin" / "python")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("WORKSTATION_BRIDGE_PORT", "8796"))
DESKTOP_PORT = int(os.environ.get("PC_BROWSER_PORT", "8792"))
UBUNTU_GUI_PORT = int(os.environ.get("UBUNTU_GUI_PORT", "8797"))

SEC_TOOLS = [
    "r2", "rizin", "gdb", "lldb", "jadx", "apktool", "yara", "binwalk",
    "qemu-x86_64", "qemu-aarch64", "clang", "rustc", "go", "zig",
    "python3", "node", "proot", "adb", "phone-ctl", "re-studio", "ubuntu-sh", "kali-sh", "rf-analyze",
]

DEFAULT_STATIONS = [
    {"id": "local-term", "name": "Local Terminal", "kind": "terminal", "url": "ws://127.0.0.1:8796/ws/pty?session=main&shell=linux", "session": "main"},
    {"id": "local-desk", "name": "Local Desktop", "kind": "desktop", "url": "http://127.0.0.1:8792/"},
    {"id": "ubuntu-tty", "name": "Ubuntu 24.04 TTY", "kind": "terminal", "url": "ws://127.0.0.1:8796/ws/pty?session=ubuntu&shell=ubuntu-sh", "session": "ubuntu"},
    {"id": "ubuntu-gui", "name": "Ubuntu 24.04 GUI", "kind": "desktop", "url": "http://127.0.0.1:8797/"},
    {"id": "kali-tty", "name": "Kali Pentest", "kind": "terminal", "url": "ws://127.0.0.1:8796/ws/pty?session=kali&shell=kali-sh", "session": "kali"},
    {"id": "rf-sentinel", "name": "RF Sentinel 5G", "kind": "lab", "url": "http://127.0.0.1:8798/"},
    {"id": "101labs", "name": "101Labs Portal", "kind": "portal", "url": "https://www.101labs.net/"},
]


def load_stations() -> list[dict[str, Any]]:
    VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
    if STATIONS_FILE.exists():
        try:
            data = json.loads(STATIONS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                defaults_by_id = {d["id"]: d for d in DEFAULT_STATIONS}
                migrated = False
                out: list[dict[str, Any]] = []
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    sid = item.get("id")
                    url = str(item.get("url", ""))
                    if sid in ("ubuntu-tty", "ubuntu-gui", "kali-tty") and "membersvm.com" in url:
                        out.append(dict(defaults_by_id[sid]))
                        migrated = True
                    else:
                        out.append(item)
                if migrated:
                    STATIONS_FILE.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
                return out
        except Exception:
            pass
    STATIONS_FILE.write_text(json.dumps(DEFAULT_STATIONS, indent=2) + "\n", encoding="utf-8")
    return list(DEFAULT_STATIONS)


def save_stations(stations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
    cleaned: list[dict[str, Any]] = []
    for item in stations:
        if not isinstance(item, dict):
            continue
        sid = sanitize_session(str(item.get("id", "")))
        name = str(item.get("name", sid)).strip()[:40]
        kind = str(item.get("kind", "lab")).strip()[:16]
        url = str(item.get("url", "")).strip()
        if not url:
            continue
        entry = {"id": sid, "name": name, "kind": kind, "url": url}
        if item.get("session"):
            entry["session"] = sanitize_session(str(item["session"]))
        cleaned.append(entry)
    if not cleaned:
        cleaned = list(DEFAULT_STATIONS)
    STATIONS_FILE.write_text(json.dumps(cleaned, indent=2) + "\n", encoding="utf-8")
    return cleaned


def get_or_create_token() -> str:
    VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
    if TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(tok) >= 16:
            return tok
    tok = "ws_" + secrets.token_hex(18)
    TOKEN_FILE.write_text(tok + "\n", encoding="utf-8")
    os.chmod(TOKEN_FILE, 0o600)
    return tok


def check_token(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def probe_desktop() -> dict[str, Any]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{DESKTOP_PORT}/api/health", timeout=1.2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {"online": True, "url": f"http://127.0.0.1:{DESKTOP_PORT}/", **data}
    except Exception:
        return {"online": False, "url": f"http://127.0.0.1:{DESKTOP_PORT}/"}


def probe_ubuntu_gui() -> dict[str, Any]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{UBUNTU_GUI_PORT}/health", timeout=1.2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {"online": True, "url": f"http://127.0.0.1:{UBUNTU_GUI_PORT}/", **data}
    except Exception:
        return {"online": False, "url": f"http://127.0.0.1:{UBUNTU_GUI_PORT}/"}


def list_tmux_sessions() -> list[str]:
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    res = subprocess.run(
        [TMUX_BIN, "list-sessions", "-F", "#{session_name}"],
        capture_output=True, text=True, env=env, timeout=3,
    )
    if res.returncode != 0:
        return []
    return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]


def sanitize_session(raw: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "-", (raw or "main")).strip("-")[:24]
    return clean or "main"


def set_winsize(fd: int, rows: int, cols: int) -> None:
    rows = max(8, min(200, int(rows)))
    cols = max(20, min(400, int(cols)))
    winsize = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    }


def json_response(status: int, payload: Any) -> web.Response:
    return web.Response(
        status=status,
        text=json.dumps(payload, indent=2),
        content_type="application/json",
        headers=cors_headers(),
    )


def extract_token_req(request: web.Request) -> str:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.query.get("token") or "").strip()


async def start_desktop_async() -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        res = subprocess.run(
            [VENV_PYTHON, PC_BROWSER_CTL, "start", "--mode", "gui"],
            capture_output=True, text=True, timeout=30,
        )
        out = res.stdout.strip() or res.stderr.strip()
        try:
            return json.loads(out)
        except Exception:
            return {"ok": res.returncode == 0, "output": out, "desktop": probe_desktop()}

    return await asyncio.to_thread(_run)


async def stop_desktop_async() -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        res = subprocess.run(
            [VENV_PYTHON, PC_BROWSER_CTL, "stop"],
            capture_output=True, text=True, timeout=15,
        )
        return {"ok": res.returncode == 0, "output": res.stdout.strip()}

    return await asyncio.to_thread(_run)


async def start_ubuntu_gui_async() -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        res = subprocess.run(
            [VENV_PYTHON, UBUNTU_GUI_CTL, "start"],
            capture_output=True, text=True, timeout=30,
        )
        out = res.stdout.strip() or res.stderr.strip()
        try:
            return json.loads(out)
        except Exception:
            return {"ok": res.returncode == 0, "output": out, "ubuntuGui": probe_ubuntu_gui()}

    return await asyncio.to_thread(_run)


async def stop_ubuntu_gui_async() -> dict[str, Any]:
    def _run() -> dict[str, Any]:
        res = subprocess.run(
            [VENV_PYTHON, UBUNTU_GUI_CTL, "stop"],
            capture_output=True, text=True, timeout=15,
        )
        return {"ok": res.returncode == 0, "output": res.stdout.strip()}

    return await asyncio.to_thread(_run)


async def handle_options(_request: web.Request) -> web.Response:
    return web.Response(status=204, headers=cors_headers())


async def handle_health(_request: web.Request) -> web.Response:
    return json_response(200, {
        "status": "ok",
        "service": "antigravity-workstation-bridge",
        "port": DEFAULT_PORT,
        "desktop": probe_desktop(),
        "ubuntuGui": probe_ubuntu_gui(),
        "tmuxSessions": list_tmux_sessions(),
    })


def require_auth(request: web.Request) -> web.Response | None:
    if not check_token(extract_token_req(request), get_or_create_token()):
        return json_response(401, {"error": "Unauthorized workstation bridge token"})
    return None


async def handle_status(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    tools_ready = [t for t in SEC_TOOLS if shutil.which(t)]
    return json_response(200, {
        "ok": True,
        "workspace": str(WORKSPACE),
        "desktop": probe_desktop(),
        "ubuntuGui": probe_ubuntu_gui(),
        "tmuxSessions": list_tmux_sessions(),
        "stations": load_stations(),
        "toolsAvailable": tools_ready,
    })


async def handle_stations(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    if request.method == "POST":
        raw = await request.read()
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
                if isinstance(body, dict) and isinstance(body.get("stations"), list):
                    return json_response(200, {"ok": True, "stations": save_stations(body["stations"])})
                if isinstance(body, dict) and body.get("id") and body.get("url"):
                    cur = load_stations()
                    sid = sanitize_session(str(body["id"]))
                    updated = [s for s in cur if s.get("id") != sid]
                    updated.append({
                        "id": sid,
                        "name": str(body.get("name", sid))[:40],
                        "kind": str(body.get("kind", "lab"))[:16],
                        "url": str(body["url"]).strip(),
                    })
                    return json_response(200, {"ok": True, "stations": save_stations(updated)})
            except Exception as exc:
                return json_response(400, {"error": f"Invalid stations payload: {exc}"})
    return json_response(200, {"ok": True, "stations": load_stations()})


async def handle_rf_snapshot(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    scan = request.query.get("scan", "").lower() in ("1", "true", "yes")
    run_tshark = request.query.get("tshark", "true").lower() not in ("0", "false", "no")
    max_aps = int(request.query.get("max_aps", "100") or "100")

    def _run_rf() -> dict[str, Any]:
        sys.path.insert(0, str(WORKSPACE / "tools"))
        import rf_analyzer  # type: ignore

        snap = rf_analyzer.fetch_omni_rf_snapshot(trigger_scan=scan, max_aps=max_aps)
        return rf_analyzer.analyze_snapshot(snap, run_tshark=run_tshark)

    try:
        loop = asyncio.get_running_loop()
        report = await loop.run_in_executor(None, _run_rf)
        return json_response(200, report)
    except Exception as exc:
        return json_response(502, {"ok": False, "error": str(exc)})


async def handle_sensors(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    dur = request.query.get("duration_ms", "250")
    rate = request.query.get("rate", "game")

    def _run_sens() -> dict[str, Any]:
        sys.path.insert(0, str(WORKSPACE / "tools"))
        import rf_analyzer  # type: ignore

        return rf_analyzer._call_omni_tool("sensor_snapshot", {"duration_ms": str(dur), "rate": str(rate)})

    try:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, _run_sens)
        return json_response(200, {"ok": True, "sensors": res})
    except Exception as exc:
        return json_response(502, {"ok": False, "error": str(exc)})


async def handle_sensors_actuate(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    action = request.query.get("action", "vibrate")
    enable = request.query.get("enable", "true")
    dur = request.query.get("duration_ms", "180")

    def _act() -> dict[str, Any]:
        sys.path.insert(0, str(WORKSPACE / "tools"))
        import rf_analyzer  # type: ignore

        return {"ok": True, "result": rf_analyzer._call_omni_tool("hardware_sensor_actuate", {"action": action, "enable": enable, "duration_ms": dur})}

    try:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, _act)
        return json_response(200, res)
    except Exception as exc:
        return json_response(502, {"ok": False, "error": str(exc)})


async def handle_rf_rawcap(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    action = request.query.get("action", "status").lower()
    excl = request.query.get("exclude_vscodroid", "").lower() in ("1", "true", "yes")
    max_pkts = int(request.query.get("max_packets", "500") or "500")

    def _run_rc() -> dict[str, Any]:
        sys.path.insert(0, str(WORKSPACE / "tools"))
        import rf_analyzer  # type: ignore

        if action == "status":
            return {"ok": True, "rawCap": rf_analyzer._call_omni_tool("raw_packet_capture", {"action": "status"})}
        if action == "start":
            return rf_analyzer._call_omni_tool(
                "raw_packet_capture",
                {"action": "start", "exclude_vscodroid": "true" if excl else "false"},
            )
        if action == "stop":
            return rf_analyzer._call_omni_tool("raw_packet_capture", {"action": "stop"})
        if action == "analyze":
            pcap_file, pull_meta = rf_analyzer.pull_rawcap_pcap()
            rep = rf_analyzer.analyze_rawcap_pcap(pcap_file, max_packets=max_pkts)
            rep["pull"] = pull_meta
            return rep
        return {"ok": False, "error": f"Unknown rawcap action: {action}"}

    try:
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, _run_rc)
        return json_response(200 if res.get("ok", True) else 400, res)
    except Exception as exc:
        return json_response(502, {"ok": False, "error": str(exc)})


async def handle_rf_pcap(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    rf_dir = (VSCODROID_DIR / "rf_captures").resolve()
    req_name = request.query.get("file", "").strip()
    kind = request.query.get("kind", "wifi").lower()
    target: Path | None = None
    if req_name:
        cand = (rf_dir / Path(req_name).name).resolve()
        if cand.parent == rf_dir and cand.suffix == ".pcap" and cand.exists():
            target = cand
    elif kind == "rawcap":
        rc = rf_dir / "rawcap_latest.pcap"
        if rc.exists():
            target = rc
    else:
        pcaps = sorted(rf_dir.glob("wifi_rf_*.pcap"), key=lambda p: p.stat().st_mtime, reverse=True)
        if pcaps:
            target = pcaps[0]
    if target is None or not target.exists():
        return json_response(404, {"ok": False, "error": "No RF PCAP capture found yet; call /api/rf/snapshot first."})
    return web.FileResponse(
        path=target,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Content-Disposition": f'attachment; filename="{target.name}"',
            "Content-Type": "application/vnd.tcpdump.pcap",
        },
    )


async def handle_action(request: web.Request) -> web.Response:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    route = request.path
    if route == "/api/desktop/start":
        return json_response(200, await start_desktop_async())
    if route == "/api/desktop/stop":
        return json_response(200, await stop_desktop_async())
    if route == "/api/ubuntu-gui/start":
        return json_response(200, await start_ubuntu_gui_async())
    if route == "/api/ubuntu-gui/stop":
        return json_response(200, await stop_ubuntu_gui_async())
    return json_response(404, {"error": f"Unknown route: {route}"})


async def handle_pty_ws(request: web.Request) -> web.StreamResponse:
    unauth = require_auth(request)
    if unauth is not None:
        return unauth
    ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=2 * 1024 * 1024)
    await ws.prepare(request)

    sess_name = "ws_" + sanitize_session(request.query.get("session", "main"))
    shell_mode = request.query.get("shell", "linux").lower()
    cols = int(request.query.get("cols", "100"))
    rows = int(request.query.get("rows", "32"))

    # Build interactive shell inside persistent tmux session (disable mouse tracking so xterm never emits NaN SGR)
    env_tmux = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    if shell_mode in ("kali", "kali-sh") and Path(KALI_SH_BIN).exists():
        inner_cmd = KALI_SH_BIN
    elif shell_mode in ("ubuntu", "ubuntu-sh") and Path(UBUNTU_SH_BIN).exists():
        inner_cmd = UBUNTU_SH_BIN
    elif shell_mode == "linux" and Path(LINUX_SH_BIN).exists():
        inner_cmd = LINUX_SH_BIN
    else:
        inner_cmd = BASH_BIN
    subprocess.run(
        [TMUX_BIN, "new-session", "-d", "-s", sess_name, "-c", str(WORKSPACE), inner_cmd],
        env=env_tmux,
        capture_output=True,
    )
    subprocess.run([TMUX_BIN, "set-option", "-t", sess_name, "mouse", "off"], env=env_tmux, capture_output=True)
    subprocess.run([TMUX_BIN, "set-option", "-t", sess_name, "history-limit", "10000"], env=env_tmux, capture_output=True)
    tmux_cmd = [TMUX_BIN, "attach-session", "-t", sess_name]

    pid, master_fd = pty.fork()
    if pid == 0:
        os.environ["HOME"] = str(HOME)
        os.environ["TMPDIR"] = str(TMP_DIR)
        os.environ["TMUX_TMPDIR"] = str(TMP_DIR)
        os.environ["TERM"] = "xterm-256color"
        os.environ["COLORTERM"] = "truecolor"
        os.environ["WORKSPACE"] = str(WORKSPACE)
        try:
            os.chdir(str(WORKSPACE))
        except OSError:
            pass
        os.execvp(TMUX_BIN, tmux_cmd)
        os._exit(127)

    set_winsize(master_fd, rows, cols)
    os.set_blocking(master_fd, False)
    loop = asyncio.get_running_loop()
    out_queue: asyncio.Queue[bytes | None] = asyncio.Queue()

    def on_pty_readable() -> None:
        try:
            data = os.read(master_fd, 16384)
            if not data:
                out_queue.put_nowait(None)
                loop.remove_reader(master_fd)
            else:
                out_queue.put_nowait(data)
        except BlockingIOError:
            pass
        except OSError:
            out_queue.put_nowait(None)
            try:
                loop.remove_reader(master_fd)
            except Exception:
                pass

    loop.add_reader(master_fd, on_pty_readable)

    async def pump_pty_to_ws() -> None:
        while True:
            chunk = await out_queue.get()
            if chunk is None:
                break
            await ws.send_str(chunk.decode("utf-8", errors="replace"))

    async def pump_ws_to_pty() -> None:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                os.write(master_fd, msg.data)
            elif msg.type == WSMsgType.TEXT:
                data = msg.data
                if data.startswith("{") and '"type"' in data:
                    try:
                        ctrl = json.loads(data)
                        if ctrl.get("type") == "resize":
                            set_winsize(master_fd, ctrl.get("rows", 32), ctrl.get("cols", 100))
                            continue
                        if ctrl.get("type") == "ping":
                            await ws.send_str(json.dumps({"type": "pong"}))
                            continue
                    except Exception:
                        pass
                os.write(master_fd, data.encode("utf-8"))
            elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                break

    t_out = asyncio.create_task(pump_pty_to_ws())
    t_in = asyncio.create_task(pump_ws_to_pty())
    try:
        _, pending = await asyncio.wait({t_out, t_in}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
    finally:
        try:
            loop.remove_reader(master_fd)
        except Exception:
            pass
        try:
            os.close(master_fd)
        except OSError:
            pass
        try:
            os.kill(pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
    return ws


async def serve_forever(host: str, port: int) -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    get_or_create_token()

    app = web.Application()
    app.router.add_route("OPTIONS", "/{tail:.*}", handle_options)
    app.router.add_get("/health", handle_health)
    app.router.add_get("/api/status", handle_status)
    app.router.add_route("*", "/api/stations", handle_stations)
    app.router.add_route("*", "/api/desktop/start", handle_action)
    app.router.add_route("*", "/api/desktop/stop", handle_action)
    app.router.add_route("*", "/api/ubuntu-gui/start", handle_action)
    app.router.add_route("*", "/api/ubuntu-gui/stop", handle_action)
    app.router.add_route("*", "/api/rf/snapshot", handle_rf_snapshot)
    app.router.add_route("*", "/api/rf/rawcap", handle_rf_rawcap)
    app.router.add_get("/api/rf/pcap", handle_rf_pcap)
    app.router.add_get("/api/sensors", handle_sensors)
    app.router.add_route("*", "/api/sensors/actuate", handle_sensors_actuate)
    app.router.add_get("/ws/pty", handle_pty_ws)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    await asyncio.Future()


def probe_health_raw(port: int = DEFAULT_PORT) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.2) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def is_online(port: int = DEFAULT_PORT) -> dict[str, Any] | None:
    data = probe_health_raw(port)
    if (
        isinstance(data, dict)
        and data.get("status") == "ok"
        and data.get("service") == "antigravity-workstation-bridge"
    ):
        return data
    return None


def cmd_start(port: int = DEFAULT_PORT) -> dict[str, Any]:
    tok = get_or_create_token()
    live = is_online(port)
    if live:
        return {"ok": True, "alreadyRunning": True, "url": f"http://127.0.0.1:{port}", "token": tok, **live}

    other = probe_health_raw(port)
    if isinstance(other, dict):
        other_svc = other.get("service") or "unknown"
        raise RuntimeError(
            f"Port {port} is already occupied by '{other_svc}' (not antigravity-workstation-bridge). "
            f"Stop '{other_svc}' or free port {port} first."
        )

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    subprocess.run([TMUX_BIN, "kill-session", "-t", "ag_ws_bridge"], env=env, capture_output=True)
    cmd = f"exec {VENV_PYTHON} {__file__} serve --port {port} > {LOG_FILE} 2>&1"
    subprocess.run([TMUX_BIN, "new-session", "-d", "-s", "ag_ws_bridge", cmd], env=env, check=True)
    for _ in range(30):
        live = is_online(port)
        if live:
            return {"ok": True, "started": True, "url": f"http://127.0.0.1:{port}", "token": tok, **live}
        import time
        time.sleep(0.15)
    raise RuntimeError(f"Workstation bridge failed to start (check {LOG_FILE})")


def cmd_stop() -> dict[str, Any]:
    env = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    res = subprocess.run([TMUX_BIN, "kill-session", "-t", "ag_ws_bridge"], env=env, capture_output=True, text=True)
    return {"ok": True, "stopped": res.returncode == 0}


def main() -> None:
    parser = argparse.ArgumentParser(prog="ws-bridge", description="Persistent Workstation PTY + Desktop Bridge")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_srv = sub.add_parser("serve", help="Run foreground WebSocket/HTTP server")
    p_srv.add_argument("--host", default=DEFAULT_HOST)
    p_srv.add_argument("--port", type=int, default=DEFAULT_PORT)

    p_st = sub.add_parser("start", help="Start persistent bridge in detached tmux session")
    p_st.add_argument("--port", type=int, default=DEFAULT_PORT)
    sub.add_parser("stop", help="Stop persistent bridge")
    sub.add_parser("status", help="Show bridge + desktop status")
    sub.add_parser("token", help="Print or create workstation bridge token")

    args = parser.parse_args()
    if args.cmd == "serve":
        asyncio.run(serve_forever(args.host, args.port))
    elif args.cmd == "start":
        print(json.dumps(cmd_start(args.port), indent=2))
    elif args.cmd == "stop":
        print(json.dumps(cmd_stop(), indent=2))
    elif args.cmd == "status":
        live = is_online()
        other = None if live else probe_health_raw()
        payload = {
            "online": bool(live),
            "url": f"http://127.0.0.1:{DEFAULT_PORT}",
            "info": live,
            "tokenConfigured": TOKEN_FILE.exists(),
        }
        if isinstance(other, dict):
            payload["portOccupiedBy"] = other.get("service") or "unknown"
            payload["occupantInfo"] = other
        print(json.dumps(payload, indent=2))
    elif args.cmd == "token":
        print(get_or_create_token())


if __name__ == "__main__":
    main()
