#!/usr/bin/env python3
"""Install native aarch64 compilers, languages, decoders, and IDA-class RE engines into /data/data/com.vscodroid/pc.

Reuses the exact 27-byte prefix relocation proven by tools/pc-browser/install_runtime.py:
  /data/data/com.termux/files -> /data/data/com.vscodroid/pc
while preserving existing PC Browser (Chromium + Xvnc + Openbox + libvscodroid-procself.so).
"""

from __future__ import annotations

import argparse
import bz2
import concurrent.futures
from compression import zstd
import gzip
import hashlib
import io
import json
import lzma
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import urllib.request

REPOS = {
    "termux-main": "https://packages.termux.dev/apt/termux-main",
    "termux-x11": "https://packages.termux.dev/apt/termux-x11",
}
INDEX_PATHS = {
    "termux-main": "dists/stable/main/binary-aarch64/Packages.gz",
    "termux-x11": "dists/x11/main/binary-aarch64/Packages.gz",
}

OLD_PREFIX = b"/data/data/com.termux/files"
NEW_PREFIX = b"/data/data/com.vscodroid/pc"
assert len(OLD_PREFIX) == len(NEW_PREFIX) == 27

PC_ROOT = Path("/data/data/com.vscodroid/pc")
PC_USR = PC_ROOT / "usr"
PC_HOME = PC_ROOT / "home"
CACHE_DIR = Path("/data/user/0/com.vscodroid/cache/tmp/re_toolchain_debs")
MANIFEST_PATH = PC_ROOT / "toolchain_manifest.json"
VSCODROID_EXEC_PRELOAD = "/data/user/0/com.vscodroid/files/usr/lib/libtermux-exec.so"

ROOT_PACKAGES = [
    # Reverse Engineering, Disassemblers, Decompilers, Debuggers & Analysis
    "radare2",
    "rizin",
    "capstone",
    "unicorn",
    "gdb",
    "lldb",
    "binutils",
    "patchelf",
    "elfutils",
    "upx",
    "yara",
    "binwalk",
    "xxd",
    # Android / JVM Decompilers
    "jadx",
    "apktool",
    "procyon-decompiler",
    "dex2jar",
    # Compilers, Languages & LSPs
    "rust",
    "rust-analyzer",
    "rust-std-wasm32-unknown-unknown",
    "golang",
    "gopls",
    "zig",
    "zls",
    "tcc",
    "nasm",
    "yasm",
    "lua54",
    "luajit",
    "lua-language-server",
    "cmake",
    "ninja",
    "pkg-config",
    # WebAssembly Toolchain
    "wabt",
    "binaryen",
    "wasmtime",
    # Decoders & Structured Inspection
    "ffmpeg",
    "jq",
    "yq",
    "protobuf",
    "exiftool",
    "sqlite",
    # Cross-Architecture Emulation (run x86_64, i386, RISC-V, ARM binaries on phone)
    "qemu-user-x86-64",
    "qemu-user-i386",
    "qemu-user-riscv64",
    "qemu-user-arm",
    "qemu-user-aarch64",
    # Linux FHS Mapping & Authorized Android Debugging
    "proot",
    "proot-distro",
    "android-tools",
    # Local AI / ML & Vulkan LLM Inference
    "llama-cpp",
    "llama-cpp-backend-vulkan",
    "ollama",
    "ollama-backend-vulkan",
    "python-torch",
    "python-torchvision",
    "python-onnxruntime",
    "python-scipy",
    "python-tflite-runtime",
    # Termux native LLDB VS Code extension package
    "vsix-package-codelldb",
    "codelldb",
]

# Skip compressed/binary archive containers where in-place byte replacement would corrupt CRC/streams
SKIP_BINARY_PATCH_EXTS = {
    ".pak", ".dat", ".bin", ".ttf", ".otf", ".woff", ".woff2",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
    ".gz", ".xz", ".bz2", ".zst", ".zip", ".jar", ".war", ".apk",
    ".dex", ".class", ".wasm", ".vsix", ".tar", ".tgz", ".7z",
    ".mo", ".po", ".h", ".hpp", ".pdf", ".mp3", ".mp4", ".ogg", ".wav",
}

PRESERVE_PATHS = {
    PC_ROOT / "manifest.json",
    PC_USR / "lib" / "libvscodroid-procself.so",
    PC_USR / "etc" / "resolv.conf",
    PC_USR / "etc" / "tls" / "cert.pem",
}


def fetch_bytes(url: str, retries: int = 3) -> bytes:
    last_err: Exception | None = None
    for _ in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "vscodroid-toolchain/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except Exception as err:
            last_err = err
    raise RuntimeError(f"Failed to download {url}: {last_err}")


def download_file(url: str, dest: Path, expected_sha256: str) -> Path:
    if dest.exists():
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        if digest == expected_sha256:
            return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "vscodroid-toolchain/1.0"})
            tmp = dest.with_suffix(".part")
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=180) as resp, open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
            digest = h.hexdigest()
            if digest != expected_sha256:
                raise RuntimeError(f"SHA256 mismatch for {url}: got {digest}, expected {expected_sha256}")
            tmp.replace(dest)
            return dest
        except Exception as err:
            last_err = err
    raise RuntimeError(f"Failed downloading {url}: {last_err}")


def parse_packages(raw_text: str, repo_name: str) -> tuple[dict[str, dict], dict[str, list[str]]]:
    pkgs: dict[str, dict] = {}
    provides: dict[str, list[str]] = {}
    for block in raw_text.strip().split("\n\n"):
        entry: dict[str, str] = {}
        for line in block.splitlines():
            if ": " in line and not line.startswith(" "):
                k, v = line.split(": ", 1)
                entry[k] = v
        pkg = entry.get("Package")
        if not pkg:
            continue
        entry["_repo"] = repo_name
        # Prefer termux-main if duplicate unless only in x11
        if pkg not in pkgs or repo_name == "termux-main":
            pkgs[pkg] = entry
        for pv in entry.get("Provides", "").split(","):
            pv_name = pv.strip().split(" ")[0]
            if pv_name:
                provides.setdefault(pv_name, []).append(pkg)
    return pkgs, provides


def resolve_closure(all_pkgs: dict[str, dict], all_prov: dict[str, list[str]], roots: list[str]) -> list[dict]:
    seen: dict[str, dict] = {}
    queue = list(roots)
    while queue:
        pkg = queue.pop(0)
        if pkg in seen:
            continue
        if pkg not in all_pkgs:
            providers = all_prov.get(pkg)
            if providers:
                queue.append(providers[0])
                continue
            raise RuntimeError(f"Unresolved Termux dependency: {pkg}")
        info = all_pkgs[pkg]
        seen[pkg] = info
        for part in info.get("Depends", "").split(","):
            opts = [o.strip().split(" ")[0] for o in part.split("|") if o.strip()]
            chosen = next((o for o in opts if o in all_pkgs or o in all_prov), None)
            if chosen and chosen not in seen:
                queue.append(chosen)
    return [seen[k] for k in sorted(seen)]


def decompress_tar_member(name: str, payload: bytes) -> bytes:
    if name.endswith(".xz"):
        return lzma.decompress(payload)
    if name.endswith(".gz"):
        return gzip.decompress(payload)
    if name.endswith(".bz2"):
        return bz2.decompress(payload)
    if name.endswith(".zst"):
        return zstd.decompress(payload)
    if name.endswith(".tar"):
        return payload
    raise RuntimeError(f"Unsupported tar compression: {name}")


def relocate_bytes(data: bytes) -> bytes:
    if OLD_PREFIX not in data:
        return data
    return data.replace(OLD_PREFIX, NEW_PREFIX)


def extract_deb(deb_path: Path, root_dir: Path) -> int:
    raw = deb_path.read_bytes()
    if raw[:8] != b"!<arch>\n":
        raise RuntimeError(f"Invalid .deb archive: {deb_path}")
    pos = 8
    data_payload: bytes | None = None
    data_name = ""
    while pos < len(raw):
        hdr = raw[pos : pos + 60]
        if len(hdr) < 60:
            break
        pos += 60
        name = hdr[:16].decode("latin1").strip().rstrip("/")
        size = int(hdr[48:58].decode("latin1").strip())
        payload = raw[pos : pos + size]
        pos += size + (size % 2)
        if name.startswith("data.tar"):
            data_name = name
            data_payload = payload
            break
    if data_payload is None:
        raise RuntimeError(f"Missing data.tar.* in {deb_path}")

    tar_bytes = decompress_tar_member(data_name, data_payload)
    files_extracted = 0
    strip_prefix = "data/data/com.termux/files/"
    old_str = OLD_PREFIX.decode("utf-8")
    new_str = NEW_PREFIX.decode("utf-8")

    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for member in tf.getmembers():
            rel = member.name.lstrip("./")
            if rel == "data/data/com.termux/files" or not rel.startswith(strip_prefix):
                continue
            rel = rel[len(strip_prefix) :]
            if not rel:
                continue
            rel_path = Path(rel)
            if rel_path.is_absolute() or ".." in rel_path.parts:
                continue
            target = root_dir / rel_path
            if target in PRESERVE_PATHS:
                continue

            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            if member.issym():
                link_target = member.linkname
                if old_str in link_target:
                    link_target = link_target.replace(old_str, new_str)
                if target.exists() or target.is_symlink():
                    target.unlink()
                target.symlink_to(link_target)
                files_extracted += 1
            elif member.islnk():
                link_rel = member.linkname.lstrip("./")
                if link_rel.startswith(strip_prefix):
                    link_rel = link_rel[len(strip_prefix) :]
                src = root_dir / link_rel
                if target.exists() or target.is_symlink():
                    target.unlink()
                if src.exists():
                    os.link(src, target)
                files_extracted += 1
            elif member.isfile():
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                content = fobj.read()
                if target.suffix.lower() not in SKIP_BINARY_PATCH_EXTS:
                    content = relocate_bytes(content)
                if target.exists() or target.is_symlink():
                    target.unlink()
                target.write_bytes(content)
                mode = member.mode & 0o777
                if mode:
                    try:
                        os.chmod(target, mode)
                    except OSError:
                        pass
                files_extracted += 1
    return files_extracted


def post_configure() -> None:
    (PC_USR / "tmp").mkdir(parents=True, exist_ok=True)
    os.chmod(PC_USR / "tmp", 0o1777)
    for sub in (".cargo", ".rustup", "go", ".cache/zig", ".cache/go-build", ".config/radare2", ".local/share/radare2"):
        (PC_HOME / sub).mkdir(parents=True, exist_ok=True)
    # Ensure zig / go / cargo / r2 caches write cleanly inside PC_HOME or user HOME
    cert_dest = PC_USR / "etc" / "tls" / "cert.pem"
    cert_src = Path("/data/user/0/com.vscodroid/files/usr/etc/tls/cert.pem")
    if not cert_dest.exists() and cert_src.exists():
        cert_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cert_src, cert_dest)


def main() -> None:
    parser = argparse.ArgumentParser(description="Install Termux aarch64 compilers, decoders, AI/ML, proot & RE engines")
    parser.add_argument("--force", action="store_true", help="Reinstall even if toolchain_manifest.json exists")
    parser.add_argument("--update", action="store_true", help="Install only newly added packages not yet in toolchain_manifest.json")
    args = parser.parse_args()

    existing_versions: dict[str, str] = {}
    if MANIFEST_PATH.exists():
        try:
            existing_versions = json.loads(MANIFEST_PATH.read_text(encoding="utf-8")).get("versions", {})
        except Exception:
            existing_versions = {}
        if not args.force and not args.update:
            print("Already installed:", MANIFEST_PATH)
            return

    target_roots = ROOT_PACKAGES if (args.force or not args.update) else [p for p in ROOT_PACKAGES if p not in existing_versions]
    if not target_roots:
        print("All packages already present in toolchain_manifest.json")
        return

    print("Fetching Termux main + x11 aarch64 package indexes...")
    all_pkgs: dict[str, dict] = {}
    all_prov: dict[str, list[str]] = {}
    for repo_name, base_url in REPOS.items():
        gz = fetch_bytes(f"{base_url}/{INDEX_PATHS[repo_name]}")
        raw = gzip.decompress(gz).decode("utf-8", errors="replace")
        pkgs, prov = parse_packages(raw, repo_name)
        for k, v in pkgs.items():
            if k not in all_pkgs or repo_name == "termux-main":
                all_pkgs[k] = v
        for k, v in prov.items():
            all_prov.setdefault(k, []).extend(v)

    closure = resolve_closure(all_pkgs, all_prov, target_roots)
    total_mb = sum(int(p.get("Size", 0)) for p in closure) / 1e6
    print(f"Resolved {len(closure)} packages ({total_mb:.1f} MB download).")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    debs: list[Path] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = []
        for info in closure:
            repo = info["_repo"]
            rel = info["Filename"]
            url = f"{REPOS[repo]}/{rel}"
            dest = CACHE_DIR / Path(rel).name
            futs.append(pool.submit(download_file, url, dest, info["SHA256"]))
        for idx, fut in enumerate(concurrent.futures.as_completed(futs), 1):
            debs.append(fut.result())
            if idx % 25 == 0 or idx == len(futs):
                print(f"Downloaded {idx}/{len(futs)} packages...")

    PC_ROOT.mkdir(parents=True, exist_ok=True)
    total_files = 0
    for idx, deb in enumerate(sorted(debs), 1):
        total_files += extract_deb(deb, PC_ROOT)
        if idx % 35 == 0 or idx == len(debs):
            print(f"Extracted {idx}/{len(debs)} packages ({total_files} files)...")

    post_configure()

    versions = {p: all_pkgs[p]["Version"] for p in ROOT_PACKAGES if p in all_pkgs}
    manifest = {
        "installedPackages": len(closure),
        "totalFilesExtracted": total_files,
        "pcRoot": str(PC_ROOT),
        "versions": versions,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(CACHE_DIR, ignore_errors=True)
    print("Toolchain installation complete:", json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
