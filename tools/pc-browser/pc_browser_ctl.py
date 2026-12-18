"""CLI controller for the VSCodroid Desktop Chromium PC Browser.

Usage:
  .venv/bin/python tools/pc-browser/pc_browser_ctl.py start [--headless] [--url https://example.com]
  .venv/bin/python tools/pc-browser/pc_browser_ctl.py status
  .venv/bin/python tools/pc-browser/pc_browser_ctl.py stop
  .venv/bin/python tools/pc-browser/pc_browser_ctl.py shutdown
  .venv/bin/python tools/pc-browser/pc_browser_ctl.py open
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
SERVER_JS = WORKSPACE / "tools" / "pc-browser" / "browser_server.mjs"
NODE_BIN = Path("/data/user/0/com.vscodroid/files/usr/bin/node")
XDG_OPEN_JS = Path("/data/user/0/com.vscodroid/files/server/xdg-open.js")
TMP_DIR = os.environ.get("TMPDIR", "/data/user/0/com.vscodroid/cache/tmp")
LOG_FILE = HOME / ".vscodroid" / "pc-browser.log"
PORT = int(os.environ.get("PC_BROWSER_PORT", "8792"))
TMUX_SESSION = "ag_pc_browser"


def _tmux_env() -> dict[str, str]:
    env = dict(os.environ)
    env["TMUX_TMPDIR"] = TMP_DIR
    env["PC_BROWSER_PORT"] = str(PORT)
    return env


def _api(path: str, method: str = "GET", body: dict | None = None, timeout: float = 15.0) -> dict | None:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def cmd_start(mode: str = "gui", url: str = "about:blank") -> int:
    h = _api("/api/health", timeout=1.5)
    if h is None:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["tmux", "kill-session", "-t", TMUX_SESSION],
            env=_tmux_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        launch_cmd = f"exec {NODE_BIN} {SERVER_JS} >> {LOG_FILE} 2>&1"
        res = subprocess.run(
            ["tmux", "new-session", "-d", "-s", TMUX_SESSION, "bash", "-c", launch_cmd],
            env=_tmux_env(),
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            print(f"Failed to start pc-browser server: {res.stderr.strip()}", file=sys.stderr)
            return 1
        for _ in range(30):
            time.sleep(0.2)
            h = _api("/api/health", timeout=1.0)
            if h is not None:
                break
        if h is None:
            print("pc-browser server failed to come online; check log:", LOG_FILE, file=sys.stderr)
            return 1

    res = _api("/api/start", method="POST", body={"mode": mode, "initialUrl": url}, timeout=25.0)
    if not res or not res.get("cdpUp"):
        print(f"Failed to start Chromium: {json.dumps(res)}", file=sys.stderr)
        return 1
    print(json.dumps(res, indent=2))
    return 0


def cmd_stop() -> int:
    res = _api("/api/stop", method="POST", body={}, timeout=5.0)
    print(json.dumps(res or {"ok": True, "note": "not_running"}, indent=2))
    return 0


def cmd_shutdown() -> int:
    _api("/api/shutdown", method="POST", body={}, timeout=3.0)
    subprocess.run(
        ["tmux", "kill-session", "-t", TMUX_SESSION],
        env=_tmux_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print("PC Browser shut down.")
    return 0


def cmd_status() -> int:
    h = _api("/api/health", timeout=1.5)
    if h:
        print(json.dumps({"online": True, **h}, indent=2))
        return 0
    print(
        json.dumps(
            {
                "online": False,
                "runtimeInstalled": Path("/data/data/com.vscodroid/pc/manifest.json").exists(),
                "uiUrl": f"http://127.0.0.1:{PORT}/",
            },
            indent=2,
        )
    )
    return 1


def cmd_open() -> int:
    rc = cmd_start(mode="gui")
    if rc != 0:
        return rc
    if XDG_OPEN_JS.exists() and os.environ.get("VSCODE_IPC_HOOK_CLI"):
        subprocess.run([str(NODE_BIN), str(XDG_OPEN_JS), f"http://127.0.0.1:{PORT}/"], check=False)
    else:
        print(f"PC Browser UI ready at http://127.0.0.1:{PORT}/ (or press Ctrl+Alt+B in VSCodroid)")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Control VSCodroid PC Browser (Desktop Chromium)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_start = sub.add_parser("start")
    p_start.add_argument("--headless", action="store_true")
    p_start.add_argument("--url", default="about:blank")
    sub.add_parser("stop")
    sub.add_parser("shutdown")
    sub.add_parser("status")
    sub.add_parser("open")
    args = parser.parse_args()

    if args.cmd == "start":
        sys.exit(cmd_start(mode="headless" if args.headless else "gui", url=args.url))
    elif args.cmd == "stop":
        sys.exit(cmd_stop())
    elif args.cmd == "shutdown":
        sys.exit(cmd_shutdown())
    elif args.cmd == "status":
        sys.exit(cmd_status())
    elif args.cmd == "open":
        sys.exit(cmd_open())


if __name__ == "__main__":
    main()
