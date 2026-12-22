#!/usr/bin/env python3
"""Omni Bidirectional Relay — True Two-Way Brain <-> Workspace Communication.

Fixes the one-way ("uni") limitation so that:
  - Android Antigravity (`com.google.android.apps.antigravity`)
  - Mobile Gemini (`com.google.android.apps.bard`)
  - 100% Offline Local LLM (`Ascend-Qwen2.5-7B`)
can all send structured commands INTO this VSCodroid workspace, receive real
execution results (workspace status, file reads, pytest, Linux FHS/Ubuntu/Kali),
and sync replies back into the 2-Way Bridge (:8790) and `~/.vscodroid/omni_inbox.jsonl`.

Supported inbound command syntax (from any brain or Bridge PWA):
  @ws status
  @ws linux fhs <command>
  @ws linux ubuntu <command>
  @ws linux kali <command>
  @ws read <relative-workspace-path>
  @ws pytest <relative-test-path>

Security:
  - Strict workspace path confinement (blocks `..` traversal and `.env`/keystores/tokens).
  - Never prints, logs, or returns secrets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WORKSPACE = Path(os.environ.get("WORKSPACE", "/data/user/0/com.vscodroid/files/projects")).resolve()
HOME = Path(os.environ.get("HOME", str(Path.home())))
VSCODROID_DIR = HOME / ".vscodroid"
INBOX_LOG = VSCODROID_DIR / "omni_inbox.jsonl"
BRIDGE_URL = os.environ.get("ANTIGRAVITY_BRIDGE_URL", "http://127.0.0.1:8790")

sys.path.insert(0, str(WORKSPACE / "tools"))
import dual_antigravity_bridge as dab  # noqa: E402

BLOCKED_PATH_PATTERNS = (
    ".env",
    ".keystore",
    ".jks",
    ".pem",
    ".key",
    "hosts.yml",
    "token",
    "id_ed25519",
    "id_rsa",
    ".db",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_safe_workspace_path(rel_path: str) -> tuple[bool, Path | str]:
    clean = rel_path.strip().lstrip("/")
    if not clean or ".." in Path(clean).parts:
        return False, "path_traversal_blocked"
    lower = clean.lower()
    for pat in BLOCKED_PATH_PATTERNS:
        if pat in lower:
            return False, f"sensitive_path_blocked:{pat}"
    target = (WORKSPACE / clean).resolve()
    try:
        target.relative_to(WORKSPACE)
    except ValueError:
        return False, "outside_workspace_blocked"
    return True, target


def parse_ws_command(text: str) -> dict[str, Any] | None:
    """Extract an `@ws <verb> [args...]` directive from any brain's message."""
    m = re.search(r"@ws\s+(status|linux|read|pytest)(?:\s+(.*))?$", text.strip(), re.IGNORECASE | re.MULTILINE)
    if not m:
        return None
    verb = m.group(1).lower()
    rest = (m.group(2) or "").strip()
    if verb == "linux":
        parts = rest.split(None, 1)
        if len(parts) < 2:
            return {"verb": "linux", "env": "fhs", "command": rest}
        return {"verb": "linux", "env": parts[0].lower(), "command": parts[1]}
    return {"verb": verb, "arg": rest}


def execute_inbound_command(sender: str, text: str) -> dict[str, Any]:
    """Execute a safe workspace command sent by any external brain and log the round-trip."""
    parsed = parse_ws_command(text)
    if not parsed:
        return {"ok": False, "error": "no_ws_command_found", "hint": "Use @ws status | @ws linux fhs <cmd> | @ws read <path> | @ws pytest <path>"}

    verb = parsed["verb"]
    if verb == "status":
        result = dab.get_status()
    elif verb == "linux":
        result = dab.exec_linux_env(parsed.get("env", "fhs"), parsed.get("command", ""))
    elif verb == "read":
        ok, target = _is_safe_workspace_path(parsed.get("arg", ""))
        if not ok:
            result = {"ok": False, "error": str(target)}
        elif not isinstance(target, Path) or not target.is_file():
            result = {"ok": False, "error": "file_not_found"}
        else:
            content = target.read_text(encoding="utf-8", errors="replace")[:4000]
            result = {"ok": True, "path": str(target.relative_to(WORKSPACE)), "preview": content}
    elif verb == "pytest":
        ok, target = _is_safe_workspace_path(parsed.get("arg", ""))
        if not ok:
            result = {"ok": False, "error": str(target)}
        else:
            py_bin = WORKSPACE / ".venv" / "bin" / "python"
            proc = subprocess.run(
                [str(py_bin), "-m", "pytest", "-q", str(target)],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            result = {
                "ok": proc.returncode == 0,
                "exitCode": proc.returncode,
                "stdout": proc.stdout[:2000],
                "stderr": proc.stderr[:1000],
            }
    else:
        result = {"ok": False, "error": f"unsupported_verb:{verb}"}

    record = {
        "timestamp": _utc_now(),
        "direction": "inbound_to_workspace",
        "sender": sender,
        "command": parsed,
        "ok": bool(result.get("ok")),
    }
    try:
        VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
        with INBOX_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError:
        pass

    return {"ok": bool(result.get("ok")), "sender": sender, "command": parsed, "result": result}


def capture_active_brain_reply(brain: str = "antigravity") -> dict[str, Any]:
    """Read the latest visible reply text from Android Antigravity or Mobile Gemini back into VSCodroid."""
    pkg = dab.ANDROID_ANTIGRAVITY_PKG if brain == "antigravity" else dab.MOBILE_GEMINI_PKG
    dab.phone_mcp_rpc("tools/call", {"name": "app_launch", "arguments": {"package": pkg}})
    obs = dab.phone_mcp_rpc(
        "tools/call",
        {"name": "ui_observe_tree_and_frame", "arguments": {"include_frame": "false"}},
        timeout=8.0,
    )
    dab.return_to_vscodroid()
    raw = dab._extract_mcp_text(obs)
    text_dump = raw if isinstance(raw, str) else json.dumps(raw)
    # Extract visible TextView lines, skipping personal account headers
    lines = [
        ln.strip()
        for ln in text_dump.splitlines()
        if 'text="' in ln and "Signed in as" not in ln and "@gmail" not in ln
    ]
    entry = {
        "timestamp": _utc_now(),
        "direction": "brain_reply_captured",
        "brain": brain,
        "lines": lines[:25],
    }
    try:
        VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
        with INBOX_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass
    return {"ok": True, "brain": brain, "capturedLines": len(lines[:25]), "lines": lines[:25]}


def intercept_once(auto_reply: bool = True) -> dict[str, Any]:
    """Inspect active Android Antigravity or Mobile Gemini screen; if a new @ws command is emitted, execute & reply."""
    obs = dab.phone_mcp_rpc(
        "tools/call",
        {"name": "ui_observe_tree_and_frame", "arguments": {"include_frame": "false"}},
        timeout=6.0,
    )
    raw = dab._extract_mcp_text(obs)
    text_dump = raw if isinstance(raw, str) else json.dumps(raw)
    is_gemini = "PKG=com.google.android.googlequicksearchbox" in text_dump or "PKG=com.google.android.apps.bard" in text_dump
    is_ag = f"PKG={dab.ANDROID_ANTIGRAVITY_PKG}" in text_dump
    if not (is_gemini or is_ag):
        return {"ok": True, "matched": False, "reason": "foreground_app_not_gemini_or_antigravity"}

    sender = "mobile-gemini" if is_gemini else "android-antigravity"
    matches = re.findall(r'text="(@ws\s+(?:status|linux|read|pytest)[^"]*)"', text_dump, re.IGNORECASE)
    if not matches:
        return {"ok": True, "matched": False, "sender": sender}

    cmd_text = matches[-1].strip()
    sig = hashlib.sha256(f"{sender}:{cmd_text}".encode("utf-8")).hexdigest()[:16]
    state_file = VSCODROID_DIR / "omni_watcher_last.txt"
    last_sig = state_file.read_text(encoding="utf-8").strip() if state_file.exists() else ""
    if sig == last_sig:
        return {"ok": True, "matched": False, "sender": sender, "reason": "already_processed"}

    exec_res = execute_inbound_command(sender, cmd_text)
    try:
        VSCODROID_DIR.mkdir(parents=True, exist_ok=True)
        state_file.write_text(sig, encoding="utf-8")
    except OSError:
        pass

    reply_text = f"[OMNI RESULT for `{cmd_text}`]\n" + json.dumps(exec_res.get("result", {}), indent=2)[:1200]
    replied = None
    if auto_reply:
        query = "Ask Gemini" if is_gemini else "Steer or ask"
        replied = dab._extract_mcp_text(
            dab.phone_mcp_rpc(
                "tools/call",
                {"name": "ui_type", "arguments": {"query": query, "text": reply_text, "send_query": "Send"}},
                timeout=8.0,
            )
        )
    return {"ok": True, "matched": True, "sender": sender, "command": cmd_text, "replied": replied, "exec": exec_res}


def watch_loop(interval: float = 2.5) -> None:
    """Continuous zero-touch daemon: intercepts @ws commands from Gemini/Antigravity and replies automatically."""
    while True:
        try:
            res = intercept_once(auto_reply=True)
            if res.get("matched"):
                print(json.dumps({"event": "omni_intercepted", "sender": res.get("sender"), "command": res.get("command")}), flush=True)
        except Exception as exc:
            print(json.dumps({"event": "omni_watch_error", "error": str(exc)}), flush=True)
        time.sleep(max(1.0, interval))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="omni-relay",
        description="True Bidirectional Omni Relay: lets Android Antigravity, Mobile Gemini, and Offline LLM command this workspace.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exec = sub.add_parser("inbound", help="Execute an inbound @ws command from any brain")
    p_exec.add_argument("--sender", default="external-brain", help="Origin brain (android-antigravity|mobile-gemini|offline-llm)")
    p_exec.add_argument("text", help="Message containing @ws <status|linux|read|pytest> ...")

    p_cap = sub.add_parser("capture-reply", help="Capture latest reply text from Android Antigravity or Mobile Gemini into workspace")
    p_cap.add_argument("--brain", choices=["antigravity", "gemini"], default="antigravity")

    p_log = sub.add_parser("log", help="Show recent bidirectional Omni Relay events")
    p_log.add_argument("--limit", type=int, default=10)

    p_int = sub.add_parser("intercept-once", help="Check active Gemini/Antigravity screen once for @ws command and auto-reply")
    p_int.add_argument("--no-reply", action="store_true")

    p_watch = sub.add_parser("watch", help="Run continuous background daemon intercepting @ws commands from Gemini/Antigravity")
    p_watch.add_argument("--interval", type=float, default=2.5)

    args = parser.parse_args(argv)
    if args.cmd == "inbound":
        out = execute_inbound_command(args.sender, args.text)
    elif args.cmd == "capture-reply":
        out = capture_active_brain_reply(args.brain)
    elif args.cmd == "intercept-once":
        out = intercept_once(auto_reply=not args.no_reply)
    elif args.cmd == "watch":
        watch_loop(interval=args.interval)
        return 0
    elif args.cmd == "log":
        entries: list[Any] = []
        if INBOX_LOG.exists():
            lines = INBOX_LOG.read_text(encoding="utf-8").splitlines()[-max(1, min(args.limit, 50)):]
            for ln in lines:
                try:
                    entries.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass
        out = {"ok": True, "count": len(entries), "events": entries}
    else:
        out = {"ok": False, "error": f"unknown_cmd:{args.cmd}"}

    print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
