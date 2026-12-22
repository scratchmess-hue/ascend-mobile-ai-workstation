"""Unit tests for tools/omni_relay.py (bidirectional Omni Relay, zero-secret)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import omni_relay as relay  # noqa: E402


def test_parse_ws_commands():
    assert relay.parse_ws_command("@ws status") == {"verb": "status", "arg": ""}
    assert relay.parse_ws_command("Please run @ws linux kali nmap -V") == {
        "verb": "linux",
        "env": "kali",
        "command": "nmap -V",
    }
    assert relay.parse_ws_command("@ws read README.md") == {"verb": "read", "arg": "README.md"}
    assert relay.parse_ws_command("hello world") is None


def test_sensitive_paths_and_traversal_are_blocked():
    assert relay._is_safe_workspace_path("../.ssh/id_ed25519")[0] is False
    assert relay._is_safe_workspace_path(".env")[0] is False
    assert relay._is_safe_workspace_path("android-antigravity-omni/omni-release.keystore")[0] is False
    assert relay._is_safe_workspace_path("README.md")[0] is True


def test_inbound_read_and_block():
    ok_res = relay.execute_inbound_command("mobile-gemini", "@ws read README.md")
    assert ok_res["ok"] is True
    assert ok_res["result"]["path"] == "README.md"

    blocked = relay.execute_inbound_command("offline-llm", "@ws read .env")
    assert blocked["ok"] is False
    assert "sensitive_path_blocked" in blocked["result"]["error"]
