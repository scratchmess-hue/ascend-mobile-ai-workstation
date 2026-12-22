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
import json
import os
import re
import subprocess
import sys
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

    args = parser.parse_args(argv)
    if args.cmd == "inbound":
        out = execute_inbound_command(args.sender, args.text)
    elif args.cmd == "capture-reply":
        out = capture_active_brain_reply(args.brain)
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
