"""CLI controller for the Antigravity <-> Phone Gemini Permanent 2-Way Bridge.

Usage:
  .venv/bin/python tools/gemini-bridge/bridge_ctl.py start
  .venv/bin/python tools/gemini-bridge/bridge_ctl.py status
  .venv/bin/python tools/gemini-bridge/bridge_ctl.py stop
  .venv/bin/python tools/gemini-bridge/bridge_ctl.py token
  .venv/bin/python tools/gemini-bridge/bridge_ctl.py send "Message to phone Gemini"
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
SERVER_JS = WORKSPACE / "tools" / "gemini-bridge" / "bridge_server.mjs"
NODE_BIN = Path("/data/user/0/com.vscodroid/files/usr/bin/node")
TMP_DIR = os.environ.get("TMPDIR", "/data/user/0/com.vscodroid/cache/tmp")
LOG_FILE = HOME / ".vscodroid" / "gemini-bridge.log"
DB_PATH = HOME / ".gemini" / "antigravity" / "mobile_hub.db"
PORT = int(os.environ.get("ANTIGRAVITY_BRIDGE_PORT", "8790"))
TMUX_SESSION = "ag_gemini_bridge"


def _tmux_env() -> dict[str, str]:
    env = dict(os.environ)
    env["TMUX_TMPDIR"] = TMP_DIR
    env["ANTIGRAVITY_BRIDGE_PORT"] = str(PORT)
    return env


def _health() -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/health", timeout=1.5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def cmd_start() -> int:
    h = _health()
    if h and h.get("status") == "ok":
        print(f"Bridge already running on http://127.0.0.1:{PORT} (hubOnline={h.get('antigravityHubOnline')})")
        return 0

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], env=_tmux_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    launch_cmd = f"exec {NODE_BIN} {SERVER_JS} >> {LOG_FILE} 2>&1"
    res = subprocess.run(
        ["tmux", "new-session", "-d", "-s", TMUX_SESSION, "bash", "-c", launch_cmd],
        env=_tmux_env(),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print(f"Failed to start bridge: {res.stderr.strip()}", file=sys.stderr)
        return 1

    for _ in range(25):
        time.sleep(0.2)
        h = _health()
        if h and h.get("status") == "ok":
            print(f"Bridge ONLINE at http://127.0.0.1:{PORT} (PWA + SSE + Streamable MCP /mcp)")
            return 0

    print("Bridge started in tmux, but health endpoint not ready yet. Check logs:", LOG_FILE, file=sys.stderr)
    return 1


def cmd_stop() -> int:
    res = subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], env=_tmux_env(), capture_output=True, text=True)
    if res.returncode == 0:
        print("Bridge stopped.")
        return 0
    print("Bridge was not running.")
    return 0


def cmd_status() -> int:
    h = _health()
    if h:
        print(json.dumps({"online": True, "url": f"http://127.0.0.1:{PORT}", **h}, indent=2))
        return 0
    print(json.dumps({"online": False, "url": f"http://127.0.0.1:{PORT}"}, indent=2))
    return 1


def cmd_token() -> int:
    if not DB_PATH.exists():
        print("Database not initialized yet; run 'start' first.", file=sys.stderr)
        return 1
    conn = sqlite3.connect(str(DB_PATH))
    try:
        row = conn.execute("SELECT value FROM bridge_kv WHERE key = 'bridge_api_token'").fetchone()
        if not row:
            print("Token not generated yet; run 'start' first.", file=sys.stderr)
            return 1
        val = row[0]
        try:
            val = json.loads(val)
        except Exception:
            pass
        print(val)
        return 0
    finally:
        conn.close()


def cmd_send(message: str, direction: str = "outbound", auto_dispatch: bool = False) -> int:
    endpoint = "/api/inbound" if direction == "inbound" else "/api/outbound"
    payload = json.dumps({"content": message, "source": "cli", "autoDispatch": auto_dispatch}).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{endpoint}",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            print(resp.read().decode("utf-8"))
            return 0
    except urllib.error.URLError as exc:
        print(f"Bridge unreachable (run 'bridge-start' first): {exc}", file=sys.stderr)
        return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Control the Antigravity <-> Phone Gemini 2-Way Bridge")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    sub.add_parser("stop")
    sub.add_parser("status")
    sub.add_parser("token")
    p_send = sub.add_parser("send")
    p_send.add_argument("message")
    p_send.add_argument("--direction", choices=["inbound", "outbound"], default="outbound")
    p_send.add_argument("--dispatch", action="store_true")

    args = parser.parse_args()
    if args.cmd == "start":
        sys.exit(cmd_start())
    elif args.cmd == "stop":
        sys.exit(cmd_stop())
    elif args.cmd == "status":
        sys.exit(cmd_status())
    elif args.cmd == "token":
        sys.exit(cmd_token())
    elif args.cmd == "send":
        sys.exit(cmd_send(args.message, direction=args.direction, auto_dispatch=args.dispatch))


if __name__ == "__main__":
    main()
