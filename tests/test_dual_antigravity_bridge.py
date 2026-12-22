"""Unit tests for tools/dual_antigravity_bridge.py (zero-secret, offline-safe)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import dual_antigravity_bridge as dab  # noqa: E402


def test_validate_remote_control_url_accepts_official_links():
    assert dab.validate_remote_control_url("https://antigravity.google/r/abc123")[0] is True
    assert dab.validate_remote_control_url("https://antigravity.google/remote/session-1")[0] is True


def test_validate_remote_control_url_rejects_untrusted_links():
    assert dab.validate_remote_control_url("http://antigravity.google/r/abc123")[0] is False
    assert dab.validate_remote_control_url("https://evil.example.com/r/abc123")[0] is False
    assert dab.validate_remote_control_url("https://antigravity.google/docs/models")[0] is False
    assert dab.validate_remote_control_url("javascript:alert(1)")[0] is False


def test_open_remote_control_url_blocks_invalid_domain():
    res = dab.open_remote_control_url("https://example.com/r/nope")
    assert res["ok"] is False
    assert "Rejected URL" in res["error"]


def test_send_handoff_rejects_empty_prompt():
    res = dab.send_handoff("   ")
    assert res["ok"] is False
    assert res["error"] == "empty_prompt"
