#!/usr/bin/env python3
"""Unified Zero-Tantrum Android App Controller (`phone-ctl`).

Automates installed Android apps on this device through two official, user-consented channels:
  1. Android Antigravity Omni Phone-MCP (http://127.0.0.1:8788/mcp) — works offline & across app switches
     via AccessibilityService / NotificationListener / Shizuku without needing Wi-Fi or ADB.
  2. Official Wireless Debugging ADB (`adb`) — full UID 2000 shell control, APK install, uiautomator, screencap.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("HOME", "/data/user/0/com.vscodroid/files/home"))
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
VSCODROID_DIR = HOME / ".vscodroid"
TOKEN_FILE = VSCODROID_DIR / "phone_mcp_token"
HUB_DB = Path(os.environ.get("ANTIGRAVITY_HUB_DB") or (HOME / ".gemini" / "antigravity" / "mobile_hub.db"))
PHONE_MCP_URL = os.environ.get("PHONE_MCP_URL", "http://127.0.0.1:8788/mcp")
PHONE_MCP_HEALTH = PHONE_MCP_URL.removesuffix("/mcp") + "/health"
ADB_BIN = "/data/user/0/com.vscodroid/files/usr/libexec/pcbin/adb"


def _resolve_latest_omni_apk() -> Path:
    dist_dir = WORKSPACE / "android-antigravity-omni" / "dist"
    preferred = dist_dir / "Android-Antigravity-Omni-v1.6.0.apk"
    if preferred.is_file():
        return preferred
    candidates = sorted(dist_dir.glob("Android-Antigravity-Omni-v*.apk"), reverse=True)
    return candidates[0] if candidates else (dist_dir / "Android-Antigravity-Omni-v1.0.0.apk")


def load_token() -> str:
    """Resolve the Phone-MCP bearer token from env, token file, or Mobile Hub SQLite."""
    env_tok = (os.environ.get("PHONE_MCP_TOKEN") or os.environ.get("ANTIGRAVITY_PHONE_MCP_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    if TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    if HUB_DB.exists():
        try:
            conn = sqlite3.connect(str(HUB_DB))
            row = conn.execute("SELECT value FROM bridge_kv WHERE key = 'phone_mcp_token'").fetchone()
            conn.close()
            if row and row[0]:
                raw = str(row[0]).strip()
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, str) and parsed.strip():
                        return parsed.strip()
                except Exception:
                    pass
                return raw
        except Exception:
            pass
    return ""


def save_token(token: str) -> None:
    """Persist the Phone-MCP bearer token to ~/.vscodroid/phone_mcp_token and Mobile Hub SQLite."""
    clean = token.strip()
    if not clean:
        raise ValueError("Token must not be empty")
    VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(clean + "\n", encoding="utf-8")
    os.chmod(TOKEN_FILE, 0o600)
    if HUB_DB.exists():
        try:
            conn = sqlite3.connect(str(HUB_DB))
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
            conn.execute(
                "INSERT INTO bridge_kv(key, value, updated_at) VALUES ('phone_mcp_token', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (json.dumps(clean), now_iso),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass


def phone_mcp_health() -> dict[str, Any]:
    try:
        with urllib.request.urlopen(PHONE_MCP_HEALTH, timeout=1.5) as resp:
            return {"online": True, "status": resp.status, "info": json.loads(resp.read().decode("utf-8"))}
    except Exception as exc:
        return {"online": False, "error": str(exc)}


def phone_mcp_rpc(method: str, params: dict[str, Any] | None = None, token: str = "") -> dict[str, Any]:
    tok = token or load_token()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    payload = json.dumps({"jsonrpc": "2.0", "id": f"ctl-{int(time.time() * 1000)}", "method": method, "params": params or {}}).encode("utf-8")
    parsed = urllib.request.urlparse(PHONE_MCP_URL)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 8788, timeout=15)
    try:
        conn.request("POST", parsed.path or "/mcp", body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status >= 400:
            raise RuntimeError(f"Phone-MCP HTTP {resp.status}: {raw}")
        return json.loads(raw)
    finally:
        conn.close()


def phone_mcp_call(tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    resp = phone_mcp_rpc("tools/call", {"name": tool_name, "arguments": arguments or {}})
    if "error" in resp and resp["error"]:
        raise RuntimeError(f"Phone-MCP RPC error: {resp['error']}")
    return resp.get("result", resp)


def run_adb(args: list[str], serial: str | None = None, timeout: int = 20, binary: bool = False) -> subprocess.CompletedProcess:
    cmd = [ADB_BIN]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=not binary, timeout=timeout)


def adb_devices() -> list[dict[str, str]]:
    res = run_adb(["devices", "-l"], timeout=10)
    if res.returncode != 0:
        return []
    devices: list[dict[str, str]] = []
    for line in res.stdout.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 2:
            devices.append({"serial": parts[0], "state": parts[1], "detail": " ".join(parts[2:])})
    return devices


def pick_adb_serial(preferred: str | None = None) -> str | None:
    devs = [d for d in adb_devices() if d["state"] == "device"]
    if preferred:
        return preferred
    return devs[0]["serial"] if devs else None


def find_mcp_ui_element(tree_text: str, query: str) -> dict[str, Any] | None:
    q = query.strip().lower()
    if not q or not tree_text:
        return None
    for line in tree_text.splitlines():
        if q not in line.lower():
            continue
        m = re.match(r"^\[(\d+)\].*?@\((\d+),(\d+),(\d+),(\d+)\)\s*$", line.strip())
        if m:
            eid, l, t, r, b = map(int, m.groups())
            return {
                "id": eid,
                "bounds": (l, t, r, b),
                "center": ((l + r) // 2, (t + b) // 2),
                "line": line.strip(),
            }
    return None


def adb_dump_ui(serial: str | None = None) -> list[dict[str, Any]]:
    run_adb(["shell", "uiautomator", "dump", "/data/local/tmp/omni_ui.xml"], serial=serial, timeout=15)
    res = run_adb(["shell", "cat", "/data/local/tmp/omni_ui.xml"], serial=serial, timeout=10)
    if res.returncode != 0 or "<hierarchy" not in res.stdout:
        return []
    root = ET.fromstring(res.stdout[res.stdout.index("<") :])
    nodes: list[dict[str, Any]] = []
    idx = 1
    for el in root.iter("node"):
        bounds_str = el.attrib.get("bounds", "")
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds_str)
        if not m:
            continue
        l, t, r, b = map(int, m.groups())
        if r <= l or b <= t:
            continue
        text = el.attrib.get("text", "").strip()
        desc = el.attrib.get("content-desc", "").strip()
        rid = el.attrib.get("resource-id", "").split(":id/")[-1]
        clickable = el.attrib.get("clickable") == "true"
        editable = el.attrib.get("class", "").endswith("EditText")
        if text or desc or clickable or editable:
            nodes.append({
                "id": idx,
                "class": el.attrib.get("class", "").split(".")[-1],
                "package": el.attrib.get("package", ""),
                "resourceId": rid,
                "text": text,
                "desc": desc,
                "clickable": clickable,
                "bounds": [l, t, r, b],
                "center": [(l + r) // 2, (t + b) // 2],
            })
            idx += 1
    return nodes


def cmd_status(_args: argparse.Namespace) -> dict[str, Any]:
    health = phone_mcp_health()
    devs = adb_devices()
    tok = load_token()
    omni_apk = _resolve_latest_omni_apk()
    return {
        "ok": True,
        "phoneMcp": {**health, "url": PHONE_MCP_URL, "tokenConfigured": bool(tok)},
        "adb": {"devices": devs, "onlineCount": sum(1 for d in devs if d["state"] == "device")},
        "omniApkPath": str(omni_apk),
        "omniApkBuilt": omni_apk.is_file(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="phone-ctl", description="Unified Android App Automation CLI (Phone-MCP + ADB)")
    parser.add_argument("--serial", help="Optional ADB device serial")
    parser.add_argument("--backend", choices=["auto", "mcp", "adb"], default="auto")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show Phone-MCP and ADB readiness")
    sub.add_parser("ensure", help="Ensure Phone-MCP (:8788) is awake (via ADB if connected) and report readiness")

    p_tok = sub.add_parser("token", help="Get or set Phone-MCP bearer token")
    p_tok.add_argument("action", choices=["get", "set"])
    p_tok.add_argument("value", nargs="?")

    p_pair = sub.add_parser("pair", help="Pair Wireless Debugging (adb pair host:port code)")
    p_pair.add_argument("endpoint")
    p_pair.add_argument("code")

    p_conn = sub.add_parser("connect", help="Connect ADB over TCP/Wi-Fi (adb connect host:port)")
    p_conn.add_argument("endpoint")

    p_apps = sub.add_parser("apps", help="List installed Android apps")
    p_apps.add_argument("--query", default="")

    p_launch = sub.add_parser("launch", help="Launch an Android app by package or name")
    p_launch.add_argument("target")

    p_obs = sub.add_parser("observe", help="Inspect live UI tree and optionally save screenshot")
    p_obs.add_argument("--out", help="Output PNG/JPEG path for screenshot")
    p_obs.add_argument("--som", action="store_true", help="Annotate Set-of-Mark IDs on screenshot (Phone-MCP)")

    p_tap = sub.add_parser("tap", help="Tap screen coordinates x y")
    p_tap.add_argument("x", type=int)
    p_tap.add_argument("y", type=int)

    p_tap_id = sub.add_parser("tap-id", help="Tap semantic element ID from Phone-MCP observe")
    p_tap_id.add_argument("element_id", type=int)

    p_tap_txt = sub.add_parser("tap-text", help="Find UI element by text/desc/id and tap its center")
    p_tap_txt.add_argument("query")

    p_type = sub.add_parser("type", help="Type text into focused field")
    p_type.add_argument("text")
    p_type.add_argument("--enter", action="store_true")

    p_ti = sub.add_parser("type-into", help="Focus matching input query, type text, and optionally tap send button in 1 round-trip")
    p_ti.add_argument("query")
    p_ti.add_argument("text")
    p_ti.add_argument("--enter", action="store_true")
    p_ti.add_argument("--send", default="", help="Optional Send button query to tap after typing")

    p_swipe = sub.add_parser("swipe", help="Swipe x1 y1 x2 y2")
    p_swipe.add_argument("x1", type=int)
    p_swipe.add_argument("y1", type=int)
    p_swipe.add_argument("x2", type=int)
    p_swipe.add_argument("y2", type=int)
    p_swipe.add_argument("--ms", type=int, default=320)

    p_key = sub.add_parser("key", help="Press Android key (BACK, HOME, ENTER, RECENTS)")
    p_key.add_argument("key")

    sub.add_parser("notifications", help="List active Android notifications (Phone-MCP)")

    p_reply = sub.add_parser("reply", help="Reply inline to a notification key (Phone-MCP)")
    p_reply.add_argument("key")
    p_reply.add_argument("text")

    p_url = sub.add_parser("open-url", help="Open URL on Android")
    p_url.add_argument("url")

    p_inst = sub.add_parser("install", help="Install APK via ADB or Phone-MCP")
    p_inst.add_argument("apk_path")
    p_inst.add_argument("--launch", default="")

    p_call = sub.add_parser("call", help="Call any Phone-MCP tool directly (e.g. call ui_wait_for_element query=Send)")
    p_call.add_argument("tool_name")
    p_call.add_argument("kv", nargs="*")

    args = parser.parse_args()

    if args.cmd == "status":
        print(json.dumps(cmd_status(args), indent=2))
        return

    if args.cmd == "ensure":
        st = cmd_status(args)
        if not st["phoneMcp"]["online"]:
            serial = pick_adb_serial(args.serial)
            if serial:
                run_adb(
                    ["shell", "am", "start-foreground-service", "-n", "com.antigravity.omni/.service.OmniPhoneMcpService"],
                    serial=serial,
                    timeout=8,
                )
                time.sleep(0.6)
                st = cmd_status(args)
        print(json.dumps(st, indent=2))
        return

    if args.cmd == "token":
        if args.action == "set":
            if not args.value:
                raise SystemExit("Usage: phone-ctl token set <TOKEN>")
            save_token(args.value)
            print(json.dumps({"ok": True, "saved": True, "tokenFile": str(TOKEN_FILE)}, indent=2))
        else:
            tok = load_token()
            print(json.dumps({"ok": bool(tok), "token": tok}, indent=2))
        return

    if args.cmd == "pair":
        res = run_adb(["pair", args.endpoint, args.code], timeout=20)
        print(res.stdout.strip() or res.stderr.strip())
        sys.exit(res.returncode)

    if args.cmd == "connect":
        res = run_adb(["connect", args.endpoint], timeout=15)
        print(res.stdout.strip() or res.stderr.strip())
        sys.exit(res.returncode)

    mcp_up = args.backend != "adb" and phone_mcp_health().get("online", False)
    serial = pick_adb_serial(args.serial) if args.backend != "mcp" else None

    if args.backend == "mcp" and not mcp_up:
        raise SystemExit("Phone-MCP (127.0.0.1:8788) is offline. Launch Android Antigravity Omni first.")
    if args.backend == "adb" and not serial:
        raise SystemExit("No online ADB device. Run `phone-ctl pair <ip:port> <code>` and `phone-ctl connect <ip:port>`.")

    use_mcp = mcp_up if args.backend == "auto" else (args.backend == "mcp")

    if args.cmd == "apps":
        if use_mcp:
            res = phone_mcp_call("app_list_installed", {"query": args.query} if args.query else {})
            print(res["content"][0]["text"])
        elif serial:
            r = run_adb(["shell", "pm", "list", "packages", "-3"], serial=serial)
            pkgs = [ln.removeprefix("package:").strip() for ln in r.stdout.splitlines() if ln.strip()]
            if args.query:
                pkgs = [p for p in pkgs if args.query.lower() in p.lower()]
            print(json.dumps(sorted(pkgs), indent=2))
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected. Run `phone-ctl status`.")
        return

    if args.cmd == "launch":
        if use_mcp:
            res = phone_mcp_call("app_launch", {"package": args.target})
            print(json.dumps(res, indent=2))
        elif serial:
            r = run_adb(["shell", "monkey", "-p", args.target, "-c", "android.intent.category.LAUNCHER", "1"], serial=serial)
            print(r.stdout.strip() or r.stderr.strip())
            sys.exit(r.returncode)
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")
        return

    if args.cmd == "observe":
        want_frame = bool(args.out or args.som)
        if use_mcp:
            res = phone_mcp_call(
                "ui_observe_tree_and_frame",
                {"set_of_mark": str(bool(args.som)).lower(), "include_frame": str(want_frame).lower()},
            )
            for item in res.get("content", []):
                if item.get("type") == "text":
                    print(item.get("text", ""))
                elif item.get("type") == "image" and args.out:
                    Path(args.out).write_bytes(base64.b64decode(item["data"]))
                    print(f"[saved frame -> {args.out}]")
        elif serial:
            nodes = adb_dump_ui(serial=serial)
            for n in nodes:
                lbl = n["text"] or n["desc"] or n["resourceId"]
                print(f"[{n['id']}] {n['class']} {lbl!r} @({n['bounds'][0]},{n['bounds'][1]},{n['bounds'][2]},{n['bounds'][3]})")
            if args.out:
                img = run_adb(["exec-out", "screencap", "-p"], serial=serial, binary=True)
                Path(args.out).write_bytes(img.stdout)
                print(f"[saved frame -> {args.out}]")
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")
        return

    if args.cmd == "tap":
        if use_mcp:
            print(json.dumps(phone_mcp_call("ui_tap", {"x": str(args.x), "y": str(args.y)}), indent=2))
        elif serial:
            r = run_adb(["shell", "input", "tap", str(args.x), str(args.y)], serial=serial)
            sys.exit(r.returncode)
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")
        return

    if args.cmd == "tap-id":
        if not use_mcp:
            raise SystemExit("tap-id requires Phone-MCP (or use tap-text / tap with ADB).")
        print(json.dumps(phone_mcp_call("ui_tap", {"element_id": str(args.element_id)}), indent=2))
        return

    if args.cmd == "tap-text":
        if use_mcp:
            res = phone_mcp_call("ui_tap", {"query": args.query})
            if not res.get("isError"):
                print(json.dumps(res, indent=2))
                return
            obs = phone_mcp_call("ui_observe_tree_and_frame", {"set_of_mark": "false", "include_frame": "false"})
            tree_text = "\n".join(
                item.get("text", "") for item in obs.get("content", []) if item.get("type") == "text"
            )
            match = find_mcp_ui_element(tree_text, args.query)
            if not match:
                raise SystemExit(f"No visible UI element matched '{args.query}'")
            cx, cy = match["center"]
            print(json.dumps(phone_mcp_call("ui_tap", {"x": str(cx), "y": str(cy)}), indent=2))
            return
        elif serial:
            q = args.query.lower()
            for n in adb_dump_ui(serial=serial):
                hay = f"{n['text']} {n['desc']} {n['resourceId']}".lower()
                if q in hay:
                    cx, cy = n["center"]
                    r = run_adb(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
                    print(f"Tapped [{n['id']}] ({cx}, {cy})")
                    sys.exit(r.returncode)
            raise SystemExit(f"No visible UI element matched '{args.query}'")
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")

    if args.cmd == "type-into":
        if use_mcp:
            payload = {"query": args.query, "text": args.text, "press_enter": str(args.enter).lower()}
            if args.send:
                payload["send_query"] = args.send
            print(json.dumps(phone_mcp_call("ui_type", payload), indent=2))
            return
        elif serial:
            q = args.query.lower()
            tapped = False
            for n in adb_dump_ui(serial=serial):
                hay = f"{n['text']} {n['desc']} {n['resourceId']}".lower()
                if q in hay:
                    cx, cy = n["center"]
                    run_adb(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
                    tapped = True
                    break
            if not tapped:
                raise SystemExit(f"No input element matched '{args.query}'")
            time.sleep(0.2)
            escaped = args.text.replace(" ", "%s")
            r = run_adb(["shell", "input", "text", escaped], serial=serial)
            if r.returncode == 0 and args.enter and not args.send:
                run_adb(["shell", "input", "keyevent", "KEYCODE_ENTER"], serial=serial)
            if r.returncode == 0 and args.send:
                time.sleep(0.2)
                sq = args.send.lower()
                for n in adb_dump_ui(serial=serial):
                    hay = f"{n['text']} {n['desc']} {n['resourceId']}".lower()
                    if sq in hay:
                        run_adb(["shell", "input", "tap", str(n["center"][0]), str(n["center"][1])], serial=serial)
                        break
            sys.exit(r.returncode)
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")

    if args.cmd == "type":
        if use_mcp:
            print(json.dumps(phone_mcp_call("ui_type", {"text": args.text, "press_enter": str(args.enter).lower()}), indent=2))
        elif serial:
            escaped = args.text.replace(" ", "%s")
            r = run_adb(["shell", "input", "text", escaped], serial=serial)
            if r.returncode == 0 and args.enter:
                run_adb(["shell", "input", "keyevent", "KEYCODE_ENTER"], serial=serial)
            sys.exit(r.returncode)
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")
        return

    if args.cmd == "swipe":
        if use_mcp:
            print(
                json.dumps(
                    phone_mcp_call(
                        "ui_swipe",
                        {
                            "start_x": str(args.x1),
                            "start_y": str(args.y1),
                            "end_x": str(args.x2),
                            "end_y": str(args.y2),
                            "duration_ms": str(args.ms),
                        },
                    ),
                    indent=2,
                )
            )
        elif serial:
            r = run_adb(["shell", "input", "swipe", str(args.x1), str(args.y1), str(args.x2), str(args.y2), str(args.ms)], serial=serial)
            sys.exit(r.returncode)
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")
        return

    if args.cmd == "key":
        if use_mcp:
            print(json.dumps(phone_mcp_call("ui_press_key", {"key": args.key}), indent=2))
        elif serial:
            k = args.key.upper()
            if not k.startswith("KEYCODE_") and not k.isdigit():
                k = f"KEYCODE_{k}"
            r = run_adb(["shell", "input", "keyevent", k], serial=serial)
            sys.exit(r.returncode)
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")
        return

    if args.cmd == "notifications":
        if not mcp_up:
            raise SystemExit("notifications requires Phone-MCP.")
        print(phone_mcp_call("notification_list")["content"][0]["text"])
        return

    if args.cmd == "reply":
        if not mcp_up:
            raise SystemExit("reply requires Phone-MCP.")
        print(json.dumps(phone_mcp_call("notification_reply", {"key": args.key, "text": args.text}), indent=2))
        return

    if args.cmd == "open-url":
        if use_mcp:
            print(json.dumps(phone_mcp_call("device_open_url", {"url": args.url}), indent=2))
        elif serial:
            r = run_adb(["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", args.url], serial=serial)
            sys.exit(r.returncode)
        else:
            raise SystemExit("Neither Phone-MCP nor ADB is connected.")
        return

    if args.cmd == "install":
        if serial and args.backend != "mcp":
            r = run_adb(["install", "-r", "-g", args.apk_path], serial=serial, timeout=60)
            print(r.stdout.strip() or r.stderr.strip())
            sys.exit(r.returncode)
        elif mcp_up:
            arg_map = {"apk_path": args.apk_path}
            if args.launch:
                arg_map["launch_package"] = args.launch
            print(json.dumps(phone_mcp_call("apk_install_and_launch", arg_map), indent=2))
        else:
            raise SystemExit("Neither ADB nor Phone-MCP is connected.")
        return

    if args.cmd == "call":
        arg_map: dict[str, str] = {}
        for item in args.kv:
            if "=" not in item:
                raise SystemExit(f"Expected key=value argument, got: {item}")
            k, v = item.split("=", 1)
            arg_map[k] = v
        print(json.dumps(phone_mcp_call(args.tool_name, arg_map), indent=2))


if __name__ == "__main__":
    main()
