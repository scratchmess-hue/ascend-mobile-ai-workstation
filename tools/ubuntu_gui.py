#!/usr/bin/env python3
"""Persistent Ubuntu 24.04 XFCE4 GUI Desktop via host TigerVNC Xvnc (:2) + noVNC (:8797).

Exposes on 127.0.0.1:8797:
  - GET  /health           -> JSON readiness (http:8797 + VNC:5902 + tmux ag_ubuntu_gui)
  - GET  /                 -> Interactive noVNC Desktop UI (offline, reuses @novnc/novnc)
  - GET  /novnc/*          -> Static noVNC ES module assets
  - WS   /websockify       -> Binary RFB TCP proxy to 127.0.0.1:5902
"""

from __future__ import annotations

import argparse
import asyncio
import json
import mimetypes
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import websockets
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Response

sys.path.insert(0, str(Path(__file__).resolve().parent / "ida-workbench"))
import proot_linux  # noqa: E402

HOME = Path(os.environ.get("HOME", "/data/user/0/com.vscodroid/files/home"))
TMP_DIR = Path(os.environ.get("TMPDIR", "/data/user/0/com.vscodroid/cache/tmp"))
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
VSCODROID_DIR = HOME / ".vscodroid"
NOVNC_DIR = WORKSPACE / "tools" / "pc-browser" / "node_modules" / "@novnc" / "novnc"
TMUX_BIN = "/data/user/0/com.vscodroid/files/usr/bin/tmux"
PC_USR = Path("/data/data/com.vscodroid/pc/usr")
PC_BIN = PC_USR / "bin"
PC_LIB = PC_USR / "lib"
PC_TMP = PC_USR / "tmp"
VSCODROID_LIB = "/data/user/0/com.vscodroid/files/usr/lib"
VENV_PYTHON = str(WORKSPACE / ".venv" / "bin" / "python")
LOG_FILE = VSCODROID_DIR / "ubuntu-gui.log"

HTTP_PORT = int(os.environ.get("UBUNTU_GUI_PORT", "8797"))
VNC_DISPLAY = ":2"
VNC_PORT = 5902

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
  <title>Ubuntu 24.04 XFCE4 Desktop</title>
  <style>
    :root { --bg: #090B10; --bar: #121622; --border: #252E42; --text: #EDF2FA; --cyan: #00E5FF; --ok: #00E676; --err: #FF5252; }
    * { box-sizing: border-box; }
    html, body { margin: 0; padding: 0; width: 100%; height: 100%; background: var(--bg); color: var(--text); font-family: system-ui, -apple-system, sans-serif; overflow: hidden; display: flex; flex-direction: column; }
    .bar { display: flex; align-items: center; gap: 6px; padding: 5px 8px; background: var(--bar); border-bottom: 1px solid var(--border); overflow-x: auto; flex-shrink: 0; }
    .pill { font-size: 11px; font-weight: 600; padding: 4px 9px; border-radius: 999px; border: 1px solid var(--border); background: #1B2133; color: var(--text); cursor: pointer; white-space: nowrap; }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: #FFB300; display: inline-block; flex-shrink: 0; }
    .dot.ok { background: var(--ok); box-shadow: 0 0 8px var(--ok); }
    .dot.err { background: var(--err); }
    #screen { flex: 1; min-height: 0; width: 100%; background: #07090E; overflow: hidden; }
  </style>
</head>
<body>
  <div class="bar">
    <span class="dot" id="dot"></span>
    <span id="state" style="font-size:11px;font-weight:700;margin-right:4px;">Connecting Ubuntu XFCE4...</span>
    <span class="pill" onclick="sendCtrlAltDel()">Ctrl+Alt+Del</span>
    <span class="pill" onclick="toggleScale()">Fit Screen</span>
    <span class="pill" onclick="reconnect()">Reconnect</span>
  </div>
  <div id="screen"></div>
  <script type="module">
    import RFB from '/novnc/core/rfb.js';
    let rfb = null;
    let scale = true;
    const dot = document.getElementById('dot');
    const state = document.getElementById('state');
    const screen = document.getElementById('screen');

    function setState(cls, msg) {
      dot.className = 'dot ' + cls;
      state.textContent = msg;
    }

    function connect() {
      if (rfb) { try { rfb.disconnect(); } catch (_) {} rfb = null; }
      setState('', 'Connecting...');
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const url = `${proto}//${location.host}/websockify`;
      rfb = new RFB(screen, url, { wsProtocols: ['binary'] });
      rfb.scaleViewport = scale;
      rfb.resizeSession = true;
      rfb.focusOnClick = true;
      rfb.addEventListener('connect', () => setState('ok', 'Ubuntu 24.04 XFCE4 (:2)'));
      rfb.addEventListener('disconnect', () => {
        setState('err', 'Reconnecting...');
        setTimeout(connect, 1800);
      });
    }

    window.reconnect = connect;
    window.toggleScale = () => { scale = !scale; if (rfb) rfb.scaleViewport = scale; };
    window.sendCtrlAltDel = () => { if (rfb) rfb.sendCtrlAltDel(); };
    connect();
  </script>
</body>
</html>
"""


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except OSError:
        return False


def is_online() -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{HTTP_PORT}/health", timeout=1.0) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def http_response(status: int, content_type: str, body: bytes) -> Response:
    reason = "OK" if status == 200 else "Not Found"
    headers = Headers({
        "Content-Type": content_type,
        "Content-Length": str(len(body)),
        "Cache-Control": "no-store",
        "Access-Control-Allow-Origin": "*",
    })
    return Response(status, reason, headers, body)


async def process_http_request(_conn: ServerConnection, request: Any) -> Response | None:
    parsed = urllib.parse.urlparse(request.path)
    route = parsed.path
    if route == "/websockify" and request.headers.get("Upgrade", "").lower() == "websocket":
        return None
    if route == "/health":
        payload = json.dumps({
            "status": "ok",
            "service": "ubuntu-gui-vnc",
            "port": HTTP_PORT,
            "vncPort": VNC_PORT,
            "vncOnline": port_open(VNC_PORT),
        }).encode("utf-8")
        return http_response(200, "application/json; charset=utf-8", payload)
    if route in ("/", "/index.html"):
        return http_response(200, "text/html; charset=utf-8", INDEX_HTML.encode("utf-8"))
    if route.startswith("/novnc/"):
        rel = route[len("/novnc/"):]
        target = (NOVNC_DIR / rel).resolve()
        if str(target).startswith(str(NOVNC_DIR.resolve())) and target.is_file():
            mime, _ = mimetypes.guess_type(str(target))
            return http_response(200, mime or "application/javascript; charset=utf-8", target.read_bytes())
    return http_response(404, "text/plain; charset=utf-8", b"Not found")


async def handle_websockify(ws: ServerConnection) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", VNC_PORT)

    async def tcp_to_ws() -> None:
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                await ws.send(data)
        except Exception:
            pass

    async def ws_to_tcp() -> None:
        try:
            async for msg in ws:
                if isinstance(msg, str):
                    writer.write(msg.encode("latin-1"))
                else:
                    writer.write(msg)
                await writer.drain()
        except Exception:
            pass

    t1 = asyncio.create_task(tcp_to_ws())
    t2 = asyncio.create_task(ws_to_tcp())
    try:
        _, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
    finally:
        try:
            writer.close()
        except Exception:
            pass


def start_xvnc_and_xfce() -> None:
    VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    PC_TMP.mkdir(parents=True, exist_ok=True)
    (PC_TMP / ".X11-unix").mkdir(parents=True, exist_ok=True)
    preloads = [
        p for p in (
            str(PC_LIB / "libvscodroid-procself.so"),
            f"{VSCODROID_LIB}/libtermux-exec.so",
        )
        if Path(p).exists()
    ]
    env_host = {
        **os.environ,
        "HOME": str(HOME),
        "TMPDIR": str(PC_TMP),
        "TEMP": str(PC_TMP),
        "TMP": str(PC_TMP),
        "PREFIX": str(PC_USR),
        "TERMUX__PREFIX": str(PC_USR),
        "TERMUX_APP__DATA_DIR": "/data/user/0/com.vscodroid",
        "TERMUX_APP__LEGACY_DATA_DIR": "/data/data/com.vscodroid",
        "LD_PRELOAD": ":".join(preloads),
        "LD_LIBRARY_PATH": f"{PC_LIB}:{VSCODROID_LIB}",
        "PATH": f"{PC_BIN}:/data/user/0/com.vscodroid/files/usr/bin:/system/bin",
        "TERMUX_EXEC__PROC_SELF_EXE": str(PC_BIN / "Xvnc"),
        "VSCODROID_PROC_SELF_EXE": str(PC_BIN / "Xvnc"),
    }

    if not port_open(VNC_PORT):
        for stale in (PC_TMP / ".X2-lock", PC_TMP / ".X11-unix" / "X2"):
            stale.unlink(missing_ok=True)
        xvnc_log = open(VSCODROID_DIR / "ubuntu-xvnc.log", "wb")
        subprocess.Popen(
            [
                "/system/bin/linker64",
                str(PC_BIN / "Xvnc"),
                VNC_DISPLAY,
                "-rfbport", str(VNC_PORT),
                "-SecurityTypes", "None",
                "-localhost",
                "-geometry", "1280x800",
                "-depth", "24",
                "-AlwaysShared",
            ],
            env=env_host,
            stdout=xvnc_log,
            stderr=xvnc_log,
            start_new_session=True,
        )
        for _ in range(40):
            if port_open(VNC_PORT):
                break
            time.sleep(0.15)

    # Launch persistent XFCE4 desktop session inside Ubuntu PRoot talking to DISPLAY=:2
    env_tmux = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    subprocess.run([TMUX_BIN, "kill-session", "-t", "ag_ubuntu_xfce"], env=env_tmux, capture_output=True)
    xfce_cmd = (
        f"exec {VENV_PYTHON} {WORKSPACE / 'tools' / 'ubuntu_gui.py'} xfce-session "
        f"> {VSCODROID_DIR / 'ubuntu-xfce.log'} 2>&1"
    )
    subprocess.run([TMUX_BIN, "new-session", "-d", "-s", "ag_ubuntu_xfce", xfce_cmd], env=env_tmux, check=True)


async def serve_forever() -> None:
    start_xvnc_and_xfce()
    async with serve(
        handle_websockify,
        "127.0.0.1",
        HTTP_PORT,
        process_request=process_http_request,
        subprotocols=["binary"],
        max_size=8 * 1024 * 1024,
    ):
        await asyncio.Future()


def cmd_start() -> dict[str, Any]:
    live = is_online()
    if live and live.get("vncOnline"):
        return {"ok": True, "alreadyRunning": True, "url": f"http://127.0.0.1:{HTTP_PORT}/", **live}

    VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    env_tmux = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    subprocess.run([TMUX_BIN, "kill-session", "-t", "ag_ubuntu_gui"], env=env_tmux, capture_output=True)
    cmd = f"exec {VENV_PYTHON} {__file__} serve > {LOG_FILE} 2>&1"
    subprocess.run([TMUX_BIN, "new-session", "-d", "-s", "ag_ubuntu_gui", cmd], env=env_tmux, check=True)
    for _ in range(40):
        live = is_online()
        if live:
            return {"ok": True, "started": True, "url": f"http://127.0.0.1:{HTTP_PORT}/", **live}
        time.sleep(0.2)
    raise RuntimeError(f"Ubuntu GUI failed to start (check {LOG_FILE})")


def cmd_stop() -> dict[str, Any]:
    env_tmux = dict(os.environ, TMUX_TMPDIR=str(TMP_DIR))
    subprocess.run([TMUX_BIN, "kill-session", "-t", "ag_ubuntu_gui"], env=env_tmux, capture_output=True)
    subprocess.run([TMUX_BIN, "kill-session", "-t", "ag_ubuntu_xfce"], env=env_tmux, capture_output=True)
    subprocess.run(["pkill", "-f", "Xvnc :2"], capture_output=True)
    return {"ok": True, "stopped": True}


def main() -> None:
    parser = argparse.ArgumentParser(prog="ubuntu-gui-ctl", description="Persistent Ubuntu 24.04 XFCE4 GUI Server")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    sub.add_parser("stop")
    sub.add_parser("status")
    sub.add_parser("serve")
    sub.add_parser("xfce-session")

    args = parser.parse_args()
    if args.cmd == "serve":
        asyncio.run(serve_forever())
    elif args.cmd == "xfce-session":
        cmd, env = proot_linux.build_distro_proot_command(
            "ubuntu",
            ["/bin/bash", "-lc", "export DISPLAY=:2; exec dbus-run-session -- startxfce4"],
            extra_env={"DISPLAY": VNC_DISPLAY, "NO_AT_BRIDGE": "1"},
            extra_binds=[f"{PC_TMP}/.X11-unix:/tmp/.X11-unix"],
        )
        os.execvpe(cmd[0], cmd, env)
    elif args.cmd == "start":
        print(json.dumps(cmd_start(), indent=2))
    elif args.cmd == "stop":
        print(json.dumps(cmd_stop(), indent=2))
    elif args.cmd == "status":
        live = is_online()
        print(json.dumps({"online": bool(live), "url": f"http://127.0.0.1:{HTTP_PORT}/", "info": live}, indent=2))


if __name__ == "__main__":
    main()
