"""Build the portable, credential-free Antigravity VSCodroid patch bundle.

  .venv/bin/python tools/build_vscodroid_patch.py

Output: dist/antigravity-vscodroid-patch-v<version>.tar.gz (+ .sha256)
Secrets (.env, keystores, databases, tokens) are never included; the build fails if one slips in.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
EXT = TOOLS / "antigravity-fullscreen"
PKG = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
VERSION = PKG["version"]
OUT = ROOT / "dist" / f"antigravity-vscodroid-patch-v{VERSION}.tar.gz"
PREFIX = f"antigravity-vscodroid-patch-v{VERSION}"

FORBIDDEN_NAMES = re.compile(r"(\.env($|\.)|\.keystore$|\.jks$|\.db($|-)|id_rsa|credentials)", re.I)
SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"ya29\.[0-9A-Za-z_\-]{20,}"),
]

README = f"""# Antigravity Standalone Mobile Patch for VSCodroid v{VERSION}

Credential-free. Sign in with YOUR OWN Google account; phone control uses only the Android
permissions YOU grant. Nothing here bypasses any Android permission, sandbox, or account check.

## Install (inside VSCodroid's terminal)
    tar xzf {PREFIX}.tar.gz && cd {PREFIX}
    python3 install.py                 # add --enable-engine if Antigravity's panel shows a spawn error
    # fully close & reopen VSCodroid, then:
    bridge-start

## Uninstall
    python3 install.py --uninstall

## Contents
- antigravity-fullscreen-{VERSION}.vsix : standalone UI, click/back-forth glitch guards, wake watchdog, self-heal
- antigravity-mcp/   : `antigravity-mobile-hub` MCP server (status, tmux jobs, SQLite memory, bridge, Phone-MCP proxy)
- gemini-bridge/     : 2-way Gemini phone bridge (PWA at http://127.0.0.1:8790, Android share target, SSE, /mcp)
- install.py         : idempotent installer with full revert
"""


def build_vsix() -> Path:
    subprocess.run([sys.executable, str(EXT / "build_vsix.py")], check=True)
    vsix = EXT / f"antigravity-fullscreen-{VERSION}.vsix"
    assert vsix.exists(), vsix
    return vsix


def collect() -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = [
        (TOOLS / "vscodroid_patch" / "install.py", "install.py"),
        (build_vsix(), f"antigravity-fullscreen-{VERSION}.vsix"),
        (TOOLS / "antigravity-mcp" / "server.mjs", "antigravity-mcp/server.mjs"),
        (TOOLS / "antigravity-mcp" / "store.mjs", "antigravity-mcp/store.mjs"),
        (TOOLS / "gemini-bridge" / "bridge_server.mjs", "gemini-bridge/bridge_server.mjs"),
    ]
    return files


def audit(path: Path, arcname: str) -> None:
    if FORBIDDEN_NAMES.search(path.name):
        raise SystemExit(f"Refusing to bundle sensitive file: {arcname}")
    if path.suffix in {".vsix"}:
        return
    text = path.read_text(encoding="utf-8", errors="ignore")
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            raise SystemExit(f"Possible secret in {arcname} (pattern {pat.pattern})")


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    files = collect()
    for src, arc in files:
        audit(src, arc)
    with tarfile.open(OUT, "w:gz") as tf:
        for src, arc in files:
            tf.add(src, arcname=f"{PREFIX}/{arc}", filter=_normalize)
        data = README.encode("utf-8")
        info = tarfile.TarInfo(f"{PREFIX}/README.md")
        info.size = len(data)
        info.mode = 0o644
        tf.addfile(info, io.BytesIO(data))
    digest = hashlib.sha256(OUT.read_bytes()).hexdigest()
    OUT.with_suffix(OUT.suffix + ".sha256").write_text(f"{digest}  {OUT.name}\n", encoding="utf-8")
    print(f"Built {OUT} ({OUT.stat().st_size} bytes)\nsha256 {digest}")


def _normalize(ti: tarfile.TarInfo) -> tarfile.TarInfo:
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    ti.mtime = 0
    ti.mode = 0o755 if ti.name.endswith("install.py") else 0o644
    return ti


if __name__ == "__main__":
    main()
