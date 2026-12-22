#!/usr/bin/env python3
"""Dual-Antigravity Bridge — Permanent Link Between VSCodroid Antigravity & Android Antigravity App.

Connects the local VSCodroid Antigravity workstation with the installed official
Google Antigravity Android app (`com.google.android.apps.antigravity`) through:
  1. Official Google Antigravity Remote Control (WebRTC / https://antigravity.google/r/...)
  2. Android Antigravity Omni Phone-MCP (http://127.0.0.1:8788/mcp)
  3. Permanent Two-Way Bridge (http://127.0.0.1:8790) & ACID SQLite handoff log

Security:
  - Never prints, logs, or commits tokens, API keys, cookies, or personal data.
  - Restricts remote pairing deep-links strictly to https://antigravity.google/.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ANDROID_ANTIGRAVITY_PKG = "com.google.android.apps.antigravity"
MOBILE_GEMINI_PKG = "com.google.android.apps.bard"
VSCODROID_PKG = "com.vscodroid"
WORKSPACE = Path(os.environ.get("WORKSPACE", "/data/user/0/com.vscodroid/files/projects"))
LINUX_ENV_BINS = {
    "fhs": "linux-sh",
    "ubuntu": "ubuntu-sh",
    "kali": "kali-sh",
}
PHONE_MCP_URL = os.environ.get("PHONE_MCP_URL", "http://127.0.0.1:8788/mcp")
BRIDGE_URL = os.environ.get("ANTIGRAVITY_BRIDGE_URL", "http://127.0.0.1:8790")
WS_BRIDGE_URL = os.environ.get("WORKSTATION_BRIDGE_URL", "http://127.0.0.1:8796")
HOME = Path(os.environ.get("HOME", str(Path.home())))
VSCODROID_DIR = HOME / ".vscodroid"
TOKEN_FILE = VSCODROID_DIR / "phone_mcp_token"
HANDOFF_STATE_FILE = VSCODROID_DIR / "dual_antigravity_state.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_phone_mcp_token() -> str:
    env_tok = os.environ.get("PHONE_MCP_TOKEN", "").strip()
    if env_tok:
        return env_tok
    try:
        if TOKEN_FILE.exists():
            return TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 4.0,
) -> dict[str, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {"raw": raw}
            return {"ok": 200 <= resp.status < 300, "status": resp.status, "data": parsed}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return {"ok": False, "status": exc.code, "error": body[:300]}
    except Exception as exc:
        return {"ok": False, "status": 0, "error": str(exc)}


def phone_mcp_rpc(method: str, params: dict[str, Any] | None = None, timeout: float = 5.0) -> dict[str, Any]:
    token = _load_phone_mcp_token()
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params or {},
    }
    return _http_json(PHONE_MCP_URL, method="POST", payload=body, headers=headers, timeout=timeout)


def _extract_mcp_text(rpc_resp: dict[str, Any]) -> Any:
    if not rpc_resp.get("ok"):
        return None
    result = (rpc_resp.get("data") or {}).get("result") or {}
    content = result.get("content") or []
    if content and isinstance(content, list):
        text = content[0].get("text", "")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return result


def get_phone_mcp_health() -> dict[str, Any]:
    health_url = PHONE_MCP_URL.rsplit("/mcp", 1)[0] + "/health"
    return _http_json(health_url, timeout=2.5)


def detect_android_antigravity() -> dict[str, Any]:
    rpc = phone_mcp_rpc(
        "tools/call",
        {"name": "app_list_installed", "arguments": {"query": "antigravity"}},
    )
    parsed = _extract_mcp_text(rpc)
    apps: list[dict[str, Any]] = []
    if isinstance(parsed, list):
        apps = parsed
    elif isinstance(parsed, dict) and isinstance(parsed.get("apps"), list):
        apps = parsed["apps"]

    official = next(
        (a for a in apps if a.get("packageName") == ANDROID_ANTIGRAVITY_PKG),
        None,
    )
    return {
        "installed": official is not None,
        "packageName": ANDROID_ANTIGRAVITY_PKG,
        "versionName": official.get("versionName") if official else None,
        "label": official.get("label") if official else None,
        "relatedApps": [
            {
                "packageName": a.get("packageName"),
                "label": a.get("label"),
                "versionName": a.get("versionName"),
            }
            for a in apps
        ],
    }


def detect_mobile_gemini() -> dict[str, Any]:
    rpc = phone_mcp_rpc(
        "tools/call",
        {"name": "app_list_installed", "arguments": {"query": "gemini"}},
    )
    parsed = _extract_mcp_text(rpc)
    apps: list[dict[str, Any]] = []
    if isinstance(parsed, list):
        apps = parsed
    elif isinstance(parsed, dict) and isinstance(parsed.get("apps"), list):
        apps = parsed["apps"]

    gemini = next(
        (a for a in apps if a.get("packageName") == MOBILE_GEMINI_PKG),
        None,
    )
    return {
        "installed": gemini is not None,
        "packageName": MOBILE_GEMINI_PKG,
        "versionName": gemini.get("versionName") if gemini else None,
        "label": gemini.get("label") if gemini else None,
    }


def detect_linux_envs() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, binary in LINUX_ENV_BINS.items():
        resolved = shutil.which(binary)
        out[key] = {"binary": binary, "available": resolved is not None, "path": resolved}
    return out


def detect_offline_llm() -> dict[str, Any]:
    script = WORKSPACE / "tools" / "offline_ai_engine.py"
    py_bin = WORKSPACE / ".venv" / "bin" / "python"
    if not script.exists() or not py_bin.exists():
        return {"offlineReady": False, "reason": "offline_ai_engine_missing"}
    try:
        proc = subprocess.run(
            [str(py_bin), str(script), "status"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            return {
                "offlineReady": bool(data.get("offlineReady")),
                "vulkan": (data.get("vulkan") or {}).get("device"),
                "models": [m.get("name") for m in (data.get("models") or [])],
            }
    except Exception as exc:
        return {"offlineReady": False, "error": str(exc)}
    return {"offlineReady": False}


def validate_remote_control_url(url: str) -> tuple[bool, str]:
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except Exception:
        return False, "invalid_url"
    if parsed.scheme != "https":
        return False, "must_use_https"
    if parsed.netloc.lower() != "antigravity.google":
        return False, "must_target_antigravity_google"
    if not (parsed.path.startswith("/r/") or parsed.path.startswith("/remote")):
        return False, "must_be_remote_control_path"
    return True, "ok"


def get_status() -> dict[str, Any]:
    phone_health = get_phone_mcp_health()
    phone_info = phone_health.get("data") if phone_health.get("ok") else {}
    android_app = detect_android_antigravity() if phone_health.get("ok") else {
        "installed": False,
        "packageName": ANDROID_ANTIGRAVITY_PKG,
        "versionName": None,
        "label": None,
        "relatedApps": [],
    }
    mobile_gemini = detect_mobile_gemini() if phone_health.get("ok") else {
        "installed": False,
        "packageName": MOBILE_GEMINI_PKG,
        "versionName": None,
        "label": None,
    }
    linux_envs = detect_linux_envs()
    offline_llm = detect_offline_llm()
    bridge_health = _http_json(f"{BRIDGE_URL}/api/health", timeout=2.0)
    ws_health = _http_json(f"{WS_BRIDGE_URL}/health", timeout=2.0)

    saved_state: dict[str, Any] = {}
    try:
        if HANDOFF_STATE_FILE.exists():
            saved_state = json.loads(HANDOFF_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        saved_state = {}

    accessibility_ready = bool(phone_info.get("accessibilityConnected"))
    next_steps: list[str] = []
    if not android_app.get("installed"):
        next_steps.append("Install Google Antigravity on Android (com.google.android.apps.antigravity).")
    if not accessibility_ready:
        next_steps.append(
            "Enable 'Antigravity Omni Control Engine' in Android Settings -> Accessibility "
            "to unlock zero-touch UI handoffs between both Antigravity instances."
        )
    next_steps.append(
        "For encrypted WebRTC Remote Control from anywhere, enable Settings -> Environments -> "
        "Remote Control in VSCodroid Antigravity and pair via the Android Antigravity app."
    )

    return {
        "ok": True,
        "timestamp": _utc_now(),
        "androidAntigravity": android_app,
        "mobileGemini": mobile_gemini,
        "offlineLlm": offline_llm,
        "linuxEnvironments": linux_envs,
        "channels": {
            "phoneMcp": {
                "url": PHONE_MCP_URL,
                "online": bool(phone_health.get("ok")),
                "accessibilityConnected": accessibility_ready,
                "notificationsConnected": bool(phone_info.get("notificationsConnected")),
                "version": phone_info.get("version"),
            },
            "twoWayBridge": {
                "url": BRIDGE_URL,
                "online": bool(bridge_health.get("ok")),
            },
            "workstationBridge": {
                "url": WS_BRIDGE_URL,
                "online": bool(ws_health.get("ok")),
            },
        },
        "lastHandoff": saved_state.get("lastHandoff"),
        "nextSteps": next_steps,
    }


def launch_android_antigravity() -> dict[str, Any]:
    rpc = phone_mcp_rpc(
        "tools/call",
        {"name": "app_launch", "arguments": {"package": ANDROID_ANTIGRAVITY_PKG}},
    )
    return {"ok": bool(rpc.get("ok")), "package": ANDROID_ANTIGRAVITY_PKG, "result": _extract_mcp_text(rpc)}


def launch_mobile_gemini() -> dict[str, Any]:
    rpc = phone_mcp_rpc(
        "tools/call",
        {"name": "app_launch", "arguments": {"package": MOBILE_GEMINI_PKG}},
    )
    return {"ok": bool(rpc.get("ok")), "package": MOBILE_GEMINI_PKG, "result": _extract_mcp_text(rpc)}


def run_gemini_roundtrip(
    prompt: str,
    *,
    screenshot_out: str | None = None,
    wait_seconds: float = 3.5,
    return_home: bool = True,
) -> dict[str, Any]:
    """Tri-Brain UI round-trip to Mobile Gemini (com.google.android.apps.bard)."""
    handoff_res = send_handoff(prompt, mode="bridge", return_home=False)
    if not handoff_res.get("ok"):
        return handoff_res

    health = get_phone_mcp_health()
    if not bool((health.get("data") or {}).get("accessibilityConnected")):
        return {
            "ok": False,
            "error": "accessibility_disconnected",
            "handoff": handoff_res.get("handoff"),
            "hint": "Enable Antigravity Omni Control Engine in Android Accessibility Settings.",
        }

    launch_res = launch_mobile_gemini()
    time.sleep(2.0)

    type_rpc = phone_mcp_rpc(
        "tools/call",
        {
            "name": "ui_type",
            "arguments": {
                "query": "Ask Gemini",
                "text": prompt.strip(),
                "send_query": "Send",
            },
        },
        timeout=8.0,
    )
    time.sleep(max(0.5, wait_seconds))

    saved_path = None
    if screenshot_out:
        obs_rpc = phone_mcp_rpc(
            "tools/call",
            {"name": "ui_observe_tree_and_frame", "arguments": {"include_frame": "true"}},
            timeout=10.0,
        )
        content = ((obs_rpc.get("data") or {}).get("result") or {}).get("content") or []
        for item in content:
            if item.get("type") == "image" and item.get("data"):
                out_path = Path(screenshot_out)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(base64.b64decode(item["data"]))
                saved_path = str(out_path)
                break

    ret_res = return_to_vscodroid() if return_home else None
    return {
        "ok": True,
        "target": MOBILE_GEMINI_PKG,
        "handoff": handoff_res.get("handoff"),
        "launch": launch_res,
        "typed": _extract_mcp_text(type_rpc),
        "screenshotPath": saved_path,
        "returnVscodroid": ret_res,
    }


def ask_offline_llm(prompt: str, max_tokens: int = 128) -> dict[str, Any]:
    """Query the local 100% offline Ascend-Qwen2.5-7B LLM and persist to 2-Way Bridge."""
    clean = prompt.strip()
    if not clean:
        return {"ok": False, "error": "empty_prompt"}
    script = WORKSPACE / "tools" / "offline_ai_engine.py"
    py_bin = WORKSPACE / ".venv" / "bin" / "python"
    if not script.exists() or not py_bin.exists():
        return {"ok": False, "error": "offline_ai_engine_missing"}
    proc = subprocess.run(
        [str(py_bin), str(script), "chat", clean, "--max-tokens", str(max_tokens), "--json"],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or proc.stdout)[:400]}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {"raw": proc.stdout.strip()}
    send_handoff(f"[Offline LLM] {clean[:120]}", mode="bridge", return_home=False)
    return {"ok": True, "offlineLlm": data}


def exec_linux_env(env_name: str, command: str, timeout: int = 30) -> dict[str, Any]:
    """Execute a command inside one of the 3 connected Linux environments (fhs, ubuntu, kali)."""
    if env_name not in LINUX_ENV_BINS:
        return {"ok": False, "error": f"invalid_env: {env_name}. Choose from {list(LINUX_ENV_BINS)}"}
    clean_cmd = command.strip()
    if not clean_cmd:
        return {"ok": False, "error": "empty_command"}
    binary = shutil.which(LINUX_ENV_BINS[env_name])
    if not binary:
        return {"ok": False, "error": f"binary_not_found: {LINUX_ENV_BINS[env_name]}"}
    proc = subprocess.run(
        [binary, "-c", clean_cmd],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return {
        "ok": proc.returncode == 0,
        "env": env_name,
        "binary": LINUX_ENV_BINS[env_name],
        "exitCode": proc.returncode,
        "stdout": proc.stdout[:4000],
        "stderr": proc.stderr[:2000],
    }


def return_to_vscodroid() -> dict[str, Any]:
    rpc = phone_mcp_rpc(
        "tools/call",
        {"name": "app_launch", "arguments": {"package": VSCODROID_PKG}},
    )
    return {"ok": bool(rpc.get("ok")), "package": VSCODROID_PKG, "result": _extract_mcp_text(rpc)}


def open_remote_control_url(url: str) -> dict[str, Any]:
    valid, reason = validate_remote_control_url(url)
    if not valid:
        return {"ok": False, "error": f"Rejected URL ({reason}). Only https://antigravity.google/r/... or /remote... URLs are allowed."}
    rpc = phone_mcp_rpc(
        "tools/call",
        {"name": "device_open_url", "arguments": {"url": url.strip()}},
    )
    return {"ok": bool(rpc.get("ok")), "url": url.strip(), "result": _extract_mcp_text(rpc)}


def send_handoff(prompt: str, *, mode: str = "bridge", return_home: bool = True) -> dict[str, Any]:
    clean_prompt = prompt.strip()
    if not clean_prompt:
        return {"ok": False, "error": "empty_prompt"}

    bridge_payload = {
        "source": "vscodroid-antigravity",
        "sender": "vscodroid-antigravity",
        "content": clean_prompt,
        "metadata": {"target": "android-antigravity", "mode": mode, "package": ANDROID_ANTIGRAVITY_PKG},
    }
    bridge_res = _http_json(f"{BRIDGE_URL}/api/outbound", method="POST", payload=bridge_payload, timeout=3.0)

    record = {
        "timestamp": _utc_now(),
        "mode": mode,
        "promptPreview": clean_prompt[:160],
        "bridgePersisted": bool(bridge_res.get("ok")),
    }
    try:
        VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
        HANDOFF_STATE_FILE.write_text(json.dumps({"lastHandoff": record}, indent=2), encoding="utf-8")
    except OSError:
        pass

    ui_result = None
    if mode == "ui":
        health = get_phone_mcp_health()
        acc = bool((health.get("data") or {}).get("accessibilityConnected"))
        if not acc:
            ui_result = {
                "ok": False,
                "reason": "accessibility_disconnected",
                "hint": "Enable Antigravity Omni Control Engine in Android Accessibility Settings for live UI injection.",
            }
        else:
            launch_res = launch_android_antigravity()
            ui_result = {"launch": launch_res}
            if return_home:
                ui_result["returnVscodroid"] = return_to_vscodroid()

    return {
        "ok": True,
        "handoff": record,
        "bridgeResponse": bridge_res.get("data") if bridge_res.get("ok") else {"error": bridge_res.get("error")},
        "ui": ui_result,
    }


def read_inbox(limit: int = 10) -> dict[str, Any]:
    res = _http_json(f"{BRIDGE_URL}/api/messages?limit={max(1, min(limit, 50))}", timeout=3.0)
    return {
        "ok": bool(res.get("ok")),
        "bridgeUrl": BRIDGE_URL,
        "messages": res.get("data") if res.get("ok") else [],
        "error": None if res.get("ok") else res.get("error"),
    }


def run_ui_roundtrip(
    prompt: str,
    *,
    screenshot_out: str | None = None,
    wait_seconds: float = 3.5,
    return_home: bool = True,
) -> dict[str, Any]:
    """Full Dual-Antigravity UI round-trip: persist -> launch -> inject prompt -> screenshot -> return."""
    handoff_res = send_handoff(prompt, mode="bridge", return_home=False)
    if not handoff_res.get("ok"):
        return handoff_res

    health = get_phone_mcp_health()
    if not bool((health.get("data") or {}).get("accessibilityConnected")):
        return {
            "ok": False,
            "error": "accessibility_disconnected",
            "handoff": handoff_res.get("handoff"),
            "hint": "Enable Antigravity Omni Control Engine in Android Accessibility Settings.",
        }

    launch_res = launch_android_antigravity()
    time.sleep(2.0)

    type_rpc = phone_mcp_rpc(
        "tools/call",
        {
            "name": "ui_type",
            "arguments": {
                "query": "Ask anything, or start a run",
                "text": prompt.strip(),
                "send_query": "Send",
            },
        },
        timeout=8.0,
    )
    time.sleep(max(0.5, wait_seconds))

    saved_path = None
    if screenshot_out:
        obs_rpc = phone_mcp_rpc(
            "tools/call",
            {"name": "ui_observe_tree_and_frame", "arguments": {"include_frame": "true"}},
            timeout=10.0,
        )
        content = ((obs_rpc.get("data") or {}).get("result") or {}).get("content") or []
        for item in content:
            if item.get("type") == "image" and item.get("data"):
                out_path = Path(screenshot_out)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(base64.b64decode(item["data"]))
                saved_path = str(out_path)
                break

    ret_res = return_to_vscodroid() if return_home else None
    return {
        "ok": True,
        "handoff": handoff_res.get("handoff"),
        "launch": launch_res,
        "typed": _extract_mcp_text(type_rpc),
        "screenshotPath": saved_path,
        "returnVscodroid": ret_res,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dual-antigravity-ctl",
        description="Permanent Dual-Antigravity Bridge between VSCodroid Antigravity and Android Antigravity App.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="Inspect Tri-Brain (Android Antigravity, Mobile Gemini, Offline LLM) & 3 Linux envs")
    sub.add_parser("launch", help="Launch official Google Antigravity Android app")
    sub.add_parser("launch-gemini", help="Launch official Mobile Gemini Android app")
    sub.add_parser("return-home", help="Return foreground focus to VSCodroid")

    p_open = sub.add_parser("open-remote", help="Open official https://antigravity.google/r/... pairing link")
    p_open.add_argument("url", help="Official antigravity.google Remote Control URL")

    p_handoff = sub.add_parser("handoff", help="Send a persistent handoff message to Android Antigravity")
    p_handoff.add_argument("prompt", help="Task or message to hand off")
    p_handoff.add_argument("--mode", choices=["bridge", "ui"], default="bridge")
    p_handoff.add_argument("--no-return", action="store_true", help="Do not return to VSCodroid after UI launch")

    p_inbox = sub.add_parser("inbox", help="Read recent Dual-Antigravity bridge messages")
    p_inbox.add_argument("--limit", type=int, default=10)

    p_rt = sub.add_parser("roundtrip", help="Launch Android Antigravity, inject prompt, capture screenshot, return")
    p_rt.add_argument("prompt", help="Prompt to send to Android Antigravity")
    p_rt.add_argument("--out", default=None, help="Optional path to save live screenshot")
    p_rt.add_argument("--wait", type=float, default=3.5, help="Seconds to wait before screenshot")
    p_rt.add_argument("--no-return", action="store_true", help="Stay in Android Antigravity after roundtrip")

    p_grt = sub.add_parser("gemini-roundtrip", help="Launch Mobile Gemini, inject prompt, capture screenshot, return")
    p_grt.add_argument("prompt", help="Prompt to send to Mobile Gemini")
    p_grt.add_argument("--out", default=None, help="Optional path to save live screenshot")
    p_grt.add_argument("--wait", type=float, default=3.5, help="Seconds to wait before screenshot")
    p_grt.add_argument("--no-return", action="store_true", help="Stay in Mobile Gemini after roundtrip")

    p_off = sub.add_parser("offline-ask", help="Query local fully offline Ascend-Qwen2.5-7B LLM")
    p_off.add_argument("prompt", help="Prompt for the offline LLM")
    p_off.add_argument("--max-tokens", type=int, default=128)

    p_lin = sub.add_parser("linux-exec", help="Run a command in one of the 3 Linux environments (fhs, ubuntu, kali)")
    p_lin.add_argument("--env", choices=["fhs", "ubuntu", "kali"], default="fhs")
    p_lin.add_argument("command", help="Shell command to run inside the selected Linux environment")

    args = parser.parse_args(argv)

    if args.cmd == "status":
        out = get_status()
    elif args.cmd == "launch":
        out = launch_android_antigravity()
    elif args.cmd == "launch-gemini":
        out = launch_mobile_gemini()
    elif args.cmd == "return-home":
        out = return_to_vscodroid()
    elif args.cmd == "open-remote":
        out = open_remote_control_url(args.url)
    elif args.cmd == "handoff":
        out = send_handoff(args.prompt, mode=args.mode, return_home=not args.no_return)
    elif args.cmd == "inbox":
        out = read_inbox(limit=args.limit)
    elif args.cmd == "roundtrip":
        out = run_ui_roundtrip(args.prompt, screenshot_out=args.out, wait_seconds=args.wait, return_home=not args.no_return)
    elif args.cmd == "gemini-roundtrip":
        out = run_gemini_roundtrip(args.prompt, screenshot_out=args.out, wait_seconds=args.wait, return_home=not args.no_return)
    elif args.cmd == "offline-ask":
        out = ask_offline_llm(args.prompt, max_tokens=args.max_tokens)
    elif args.cmd == "linux-exec":
        out = exec_linux_env(args.env, args.command)
    else:
        out = {"ok": False, "error": f"unknown_command: {args.cmd}"}

    print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
