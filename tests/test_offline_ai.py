"""Verification tests for the Ascend-distilled Offline AI stack on VSCodroid."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
HOME = Path.home()
PY = WORKSPACE / ".venv" / "bin" / "python"
ENGINE = WORKSPACE / "tools" / "offline_ai_engine.py"
MCP = WORKSPACE / "tools" / "antigravity-mcp" / "server.mjs"
EXT_SRC = WORKSPACE / "tools" / "ascend-offline-ai"
INSTALLED_EXT = HOME / ".vscodroid" / "extensions" / "local.ascend-offline-ai-1.0.0"


def test_offline_ai_vsix_and_install() -> None:
    pkg = json.loads((EXT_SRC / "package.json").read_text(encoding="utf-8"))
    assert pkg["name"] == "ascend-offline-ai"
    assert pkg["version"] == "1.0.0"
    vsix = EXT_SRC / f"{pkg['name']}-{pkg['version']}.vsix"
    assert vsix.is_file(), f"Missing VSIX {vsix}"
    with zipfile.ZipFile(vsix) as zf:
        names = set(zf.namelist())
        assert {"[Content_Types].xml", "extension.vsixmanifest", "extension/package.json", "extension/extension.js", "extension/README.md"} <= names

    assert INSTALLED_EXT.is_dir(), f"Extension not installed at {INSTALLED_EXT}"
    assert (INSTALLED_EXT / "extension.js").is_file()
    js = (INSTALLED_EXT / "extension.js").read_text(encoding="utf-8")
    assert "http://" not in js and "https://" not in js  # Zero external CDNs in Webview


def test_offline_engine_hardware_and_model_discovery() -> None:
    res = subprocess.run(
        [str(PY), str(ENGINE), "status"],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    data = json.loads(res.stdout)
    assert data["ok"] is True
    assert data["offlineReady"] is True
    assert len(data["cpu"]["perfCores"]) >= 1
    assert data["vulkan"]["available"] is True
    assert "Adreno" in (data["vulkan"]["device"] or "")
    names = [m["filename"] for m in data["models"]]
    assert "ascend-qwen2.5-7b-Q4_K_M.gguf" in names
    assert "ollama.com/library/ascend-qwen2.5-7b/latest" in data["ollama"]["registeredManifests"]


def test_antigravity_mcp_exposes_offline_ai_tools() -> None:
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, ANTIGRAVITY_HUB_DB=str(Path(d) / "hub.db"))
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "offline_ai_status", "arguments": {}}},
        ]
        out = subprocess.run(
            ["node", str(MCP)],
            input="\n".join(json.dumps(m) for m in msgs) + "\n",
            capture_output=True,
            text=True,
            env=env,
            timeout=25,
            check=True,
        ).stdout
        by_id = {r["id"]: r for r in (json.loads(line) for line in out.splitlines() if line.strip())}
        names = {t["name"] for t in by_id[2]["result"]["tools"]}
        assert {"offline_ai_status", "offline_ai_chat"} <= names
        st = json.loads(by_id[3]["result"]["content"][0]["text"])
        assert st["ok"] is True and st["offlineReady"] is True
