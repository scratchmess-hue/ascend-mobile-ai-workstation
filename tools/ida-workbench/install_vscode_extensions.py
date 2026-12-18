#!/usr/bin/env python3
"""Install compatible Open VSX language/RE extensions, Termux codelldb VSIX, and local.ida-workbench."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request

HOME = Path.home()
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
EXT_DIR = HOME / ".vscodroid" / "extensions"
PC_USR = Path("/data/data/com.vscodroid/pc/usr")
CACHE_DIR = Path("/data/user/0/com.vscodroid/cache/tmp/vsix_downloads")
VSCODROID_CLI = "/data/data/com.vscodroid/files/server/vscode-reh/bin/remote-cli/vscodroid"

OPEN_VSX_EXTENSIONS = [
    (
        "rust-lang.rust-analyzer",
        "rust-lang.rust-analyzer-0.4.3104",
        "https://open-vsx.org/api/rust-lang/rust-analyzer/0.4.3104/file/rust-lang.rust-analyzer-0.4.3104.vsix",
    ),
    (
        "golang.Go",
        "golang.go-0.58.0",
        "https://open-vsx.org/api/golang/Go/0.58.0/file/golang.Go-0.58.0.vsix",
    ),
    (
        "ziglang.vscode-zig",
        "ziglang.vscode-zig-0.7.1",
        "https://open-vsx.org/api/ziglang/vscode-zig/0.7.1/file/ziglang.vscode-zig-0.7.1.vsix",
    ),
    (
        "llvm-vs-code-extensions.vscode-clangd",
        "llvm-vs-code-extensions.vscode-clangd-0.6.0",
        "https://open-vsx.org/api/llvm-vs-code-extensions/vscode-clangd/0.6.0/file/llvm-vs-code-extensions.vscode-clangd-0.6.0.vsix",
    ),
    (
        "ms-vscode.hexeditor",
        "ms-vscode.hexeditor-1.12.0",
        "https://open-vsx.org/api/ms-vscode/hexeditor/1.12.0/file/ms-vscode.hexeditor-1.12.0.vsix",
    ),
    (
        "13xforever.language-x86-64-assembly",
        "13xforever.language-x86-64-assembly-3.1.5",
        "https://open-vsx.org/api/13xforever/language-x86-64-assembly/3.1.5/file/13xforever.language-x86-64-assembly-3.1.5.vsix",
    ),
    (
        "squarewave.arm-asm-syntax",
        "squarewave.arm-asm-syntax-1.3.1",
        "https://open-vsx.org/api/squarewave/arm-asm-syntax/1.3.1/file/squarewave.arm-asm-syntax-1.3.1.vsix",
    ),
    (
        "zovo.zovo-wasm-viewer",
        "zovo.zovo-wasm-viewer-0.1.10",
        "https://open-vsx.org/api/zovo/zovo-wasm-viewer/0.1.10/file/zovo.zovo-wasm-viewer-0.1.10.vsix",
    ),
    (
        "zovo.zovo-objdump-disasm-viewer",
        "zovo.zovo-objdump-disasm-viewer-0.1.6",
        "https://open-vsx.org/api/zovo/zovo-objdump-disasm-viewer/0.1.6/file/zovo.zovo-objdump-disasm-viewer-0.1.6.vsix",
    ),
]


def is_installed(prefix: str) -> bool:
    return any(EXT_DIR.glob(f"{prefix}*"))


def install_vsix(vsix_path: Path) -> None:
    cli = shutil.which("vscodroid") or VSCODROID_CLI
    subprocess.run([cli, "--install-extension", str(vsix_path), "--force"], check=True)


def download_vsix(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "vscodroid-ext-installer/1.0"})
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as f:
        shutil.copyfileobj(resp, f)
    tmp.replace(dest)
    return dest


def main() -> None:
    parser = argparse.ArgumentParser(description="Install VS Code language, debugger, hex & IDA extensions")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    # 1. Build and install local.ida-workbench
    ida_ext_dir = WORKSPACE / "tools" / "ida-workbench" / "vscode-ext"
    subprocess.run([str(WORKSPACE / ".venv" / "bin" / "python"), str(ida_ext_dir / "build_vsix.py")], check=True)
    ida_vsix = ida_ext_dir / "ida-workbench-1.0.0.vsix"
    if args.force or not is_installed("local.ida-workbench"):
        print("Installing local.ida-workbench...")
        install_vsix(ida_vsix)
    else:
        print("OK local.ida-workbench already installed")

    # 2. Install Termux native codelldb VSIX if present
    codelldb_vsixs = sorted(PC_USR.rglob("*codelldb*.vsix"))
    if codelldb_vsixs:
        if args.force or not is_installed("vadimcn.vscode-lldb"):
            print(f"Installing Termux native codelldb ({codelldb_vsixs[0].name})...")
            install_vsix(codelldb_vsixs[0])
        else:
            print("OK vadimcn.vscode-lldb already installed")

    # 3. Install compatible Open VSX extensions
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        for ext_id, folder_prefix, url in OPEN_VSX_EXTENSIONS:
            ns_name = ext_id.lower()
            if not args.force and any(p.name.lower().startswith(ns_name + "-") for p in EXT_DIR.iterdir() if p.is_dir()):
                print(f"OK {ext_id} already installed")
                continue
            print(f"Downloading {ext_id}...")
            vsix = download_vsix(url, CACHE_DIR / Path(url).name)
            print(f"Installing {ext_id}...")
            install_vsix(vsix)
    finally:
        shutil.rmtree(CACHE_DIR, ignore_errors=True)

    obsolete = EXT_DIR / ".obsolete"
    if not obsolete.exists():
        obsolete.write_text("{}", encoding="utf-8")
    print("VS Code extensions setup complete.")


if __name__ == "__main__":
    main()
