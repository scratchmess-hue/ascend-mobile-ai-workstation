#!/usr/bin/env python3
"""Unified IDA-Class Reverse Engineering, Polyglot Compiler, Decoder & Emulation Engine.

Provides both an importable Python API and a JSON CLI for VS Code (local.ida-workbench),
Antigravity MCP (tools/ida-workbench/mcp_server.mjs), and direct agent shell calls.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import ctypes
import gzip
import hashlib
import json
import lzma
import os
import re
import shlex
import shutil
import struct
import subprocess
import tempfile
import time
import urllib.parse
import zlib
from compression import zstd
from pathlib import Path
from typing import Any

PC_ROOT = Path("/data/data/com.vscodroid/pc")
PC_USR = PC_ROOT / "usr"
PC_BIN = PC_USR / "bin"
PC_LIB = PC_USR / "lib"
PC_HOME = PC_ROOT / "home"
VSCODROID_USR = Path("/data/user/0/com.vscodroid/files/usr")
VSCODROID_BIN = VSCODROID_USR / "bin"
VSCODROID_LIB = VSCODROID_USR / "lib"
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
TMP_DIR = Path(os.environ.get("TMPDIR", "/data/user/0/com.vscodroid/cache/tmp"))
LINKER64 = "/system/bin/linker64"

PROCSELF_SO = PC_LIB / "libvscodroid-procself.so"
TERMUX_EXEC_SO = VSCODROID_LIB / "libtermux-exec.so"


def build_pc_env(target_exe: str | Path | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build an Android 15 SELinux-safe environment for Termux-relocated & VSCodroid binaries."""
    env = dict(os.environ)
    preloads: list[str] = []
    if PROCSELF_SO.exists():
        preloads.append(str(PROCSELF_SO))
    if TERMUX_EXEC_SO.exists():
        preloads.append(str(TERMUX_EXEC_SO))

    user_home = env.get("HOME", "/data/user/0/com.vscodroid/files/home")
    pc_tmp = str(PC_USR / "tmp")
    Path(pc_tmp).mkdir(parents=True, exist_ok=True)
    cache_home = Path(user_home) / ".cache"
    for d in (
        cache_home / "zig",
        cache_home / "go-build",
        Path(user_home) / "go",
        Path(user_home) / ".cargo",
        Path(user_home) / ".rustup",
        Path(user_home) / ".local" / "share" / "radare2",
        Path(user_home) / ".config" / "radare2",
    ):
        d.mkdir(parents=True, exist_ok=True)

    env.update(
        {
            "HOME": user_home,
            "TMPDIR": env.get("TMPDIR", pc_tmp),
            "LD_PRELOAD": ":".join(preloads),
            "LD_LIBRARY_PATH": f"{PC_LIB}:{VSCODROID_LIB}",
            "TERMUX__PREFIX": str(PC_USR),
            "TERMUX_APP__DATA_DIR": "/data/user/0/com.vscodroid",
            "TERMUX_APP__LEGACY_DATA_DIR": "/data/data/com.vscodroid",
            "VSCODROID_EXEC_TABLE": str(Path(user_home) / ".vscodroid" / "pc-exec.tsv"),
            "CGO_ENABLED": env.get("CGO_ENABLED", "0"),
            "PATH": f"{VSCODROID_USR / 'libexec' / 'pcbin'}:{VSCODROID_USR / 'libexec' / 'tcbin'}:{PC_BIN}:{VSCODROID_BIN}:{VSCODROID_USR / 'lib' / 'jvm' / 'java-25-openjdk' / 'bin'}:/system/bin",
            "SSL_CERT_FILE": str(PC_USR / "etc" / "tls" / "cert.pem"),
            "JAVA_HOME": str(VSCODROID_USR / "lib" / "jvm" / "java-25-openjdk"),
            "GOROOT": str(PC_USR / "lib" / "go"),
            "GOPATH": str(Path(user_home) / "go"),
            "GOCACHE": str(cache_home / "go-build"),
            "GOMODCACHE": str(Path(user_home) / "go" / "pkg" / "mod"),
            "CARGO_HOME": str(Path(user_home) / ".cargo"),
            "RUSTUP_HOME": str(Path(user_home) / ".rustup"),
            "ZIG_GLOBAL_CACHE_DIR": str(cache_home / "zig"),
            "ZIG_LOCAL_CACHE_DIR": str(cache_home / "zig"),
            "CC": str(VSCODROID_BIN / "clang-21"),
            "CXX": str(VSCODROID_BIN / "clang++"),
            "CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER": str(VSCODROID_BIN / "clang-21"),
            "XDG_CONFIG_HOME": str(Path(user_home) / ".config"),
            "XDG_DATA_HOME": str(Path(user_home) / ".local" / "share"),
            "XDG_CACHE_HOME": str(cache_home),
        }
    )
    if target_exe:
        exe_str = str(target_exe)
        env["VSCODROID_PROC_SELF_EXE"] = exe_str
        env["TERMUX_EXEC__PROC_SELF_EXE"] = exe_str
    if extra:
        env.update(extra)
    return env


def resolve_tool(name: str) -> Path | None:
    for cand in (PC_BIN / name, VSCODROID_BIN / name):
        if cand.exists() or cand.is_symlink():
            return cand
    found = shutil.which(name)
    return Path(found) if found else None


def _is_elf(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def run_tool(
    tool: str | Path,
    args: list[str],
    *,
    cwd: str | Path | None = None,
    input_data: str | bytes | None = None,
    timeout: int = 45,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    tool_path = Path(tool) if "/" in str(tool) else resolve_tool(str(tool))
    if not tool_path or not (tool_path.exists() or tool_path.is_symlink()):
        raise FileNotFoundError(f"Tool not found: {tool}")

    elf_run = PC_BIN / "pc-elf-run"
    resolved = tool_path.resolve() if tool_path.is_symlink() else tool_path
    if tool_path.name == "zig":
        resolved = PC_USR / "lib" / "zig" / "zig"
    elif tool_path.name == "go":
        resolved = PC_USR / "lib" / "go" / "bin" / "go"
    elif tool_path.name == "gofmt":
        resolved = PC_USR / "lib" / "go" / "bin" / "gofmt"

    env = build_pc_env(resolved, extra_env)

    # VSCodroid's own usr/bin tools (e.g. clang-21) expect TERMUX__PREFIX=/data/user/0/com.vscodroid/files/usr
    if str(resolved).startswith(str(VSCODROID_USR)):
        env["TERMUX__PREFIX"] = str(VSCODROID_USR)

    if resolved.name == "lld" and tool_path.name == "ld.lld":
        args = ["-flavor", "gnu", *args]

    # Native zero-QEMU execution for static ET_EXEC (zig, zls) & zero-DT_NEEDED Go binaries (go, gofmt, compile/link)
    if (
        resolved == PC_USR / "lib" / "zig" / "zig"
        or resolved == PC_USR / "bin" / "zls"
        or "/lib/go/bin/" in str(resolved)
        or "/lib/go/pkg/tool/" in str(resolved)
    ) and elf_run.exists():
        cmd = [LINKER64, str(elf_run), str(resolved), *args]
        if isinstance(input_data, bytes):
            input_data = input_data.decode("utf-8", errors="replace")
        return subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, input=input_data, text=True, capture_output=True, timeout=timeout)

    if tool_path.name == "zig":
        zig_elf = PC_USR / "lib" / "zig" / "zig"
        qemu_bin = PC_BIN / "qemu-aarch64"
        env = build_pc_env(zig_elf, extra_env)
        cmd = [LINKER64, str(qemu_bin), str(zig_elf), *args]
        if isinstance(input_data, bytes):
            input_data = input_data.decode("utf-8", errors="replace")
        return subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, input=input_data, text=True, capture_output=True, timeout=timeout)

    if _is_elf(resolved):
        cmd = [LINKER64, str(resolved), *args]
    else:
        # Handle #!/.../bin/... or #!/.../env <interp> scripts safely under SELinux
        first_line = ""
        try:
            first_line = resolved.read_bytes()[:160].decode("utf-8", errors="replace").splitlines()[0]
        except Exception:
            pass
        shebang_toks = first_line[2:].strip().split() if first_line.startswith("#!") else []
        interp_hint = shebang_toks[1] if len(shebang_toks) >= 2 and Path(shebang_toks[0]).name == "env" else (Path(shebang_toks[0]).name if shebang_toks else "")
        interp_lc = interp_hint.lower()
        if "python" in interp_lc:
            py_bin = PC_BIN / "python3"
            if py_bin.exists():
                cmd = [LINKER64, str(py_bin), str(resolved), *args]
            else:
                cmd = [str(WORKSPACE / ".venv" / "bin" / "python"), str(resolved), *args]
        elif "node" in interp_lc:
            cmd = [LINKER64, str(VSCODROID_BIN / "node"), str(resolved), *args]
        elif "perl" in interp_lc and (PC_BIN / "perl").exists():
            cmd = [LINKER64, str(PC_BIN / "perl"), str(resolved), *args]
        elif "ruby" in interp_lc and (VSCODROID_BIN / "ruby").exists():
            cmd = [LINKER64, str(VSCODROID_BIN / "ruby"), str(resolved), *args]
        elif "bash" in interp_lc or interp_lc == "sh":
            sh_bin = PC_BIN / "bash" if (PC_BIN / "bash").exists() else Path("/system/bin/sh")
            cmd = ([LINKER64, str(sh_bin)] if sh_bin != Path("/system/bin/sh") else [str(sh_bin)]) + [str(resolved), *args]
        else:
            cmd = [str(resolved), *args]

    if isinstance(input_data, bytes):
        input_data = input_data.decode("utf-8", errors="replace")
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        input=input_data,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def run_java_tool(jar_or_class: str | Path, args: list[str], *, cp: str = "", main_class: str = "", timeout: int = 60) -> subprocess.CompletedProcess[str]:
    java_bin = VSCODROID_USR / "lib" / "jvm" / "java-25-openjdk" / "bin" / "java"
    env = build_pc_env(java_bin)
    env["TERMUX__PREFIX"] = str(VSCODROID_USR)
    cmd = [
        LINKER64,
        str(java_bin),
        "-XX:UseSVE=0",
        f"-Duser.home={env['HOME']}",
        f"-Djava.io.tmpdir={env['TMPDIR']}",
    ]
    if cp:
        cmd.extend(["-cp", cp, main_class, *args])
    else:
        cmd.extend(["-jar", str(jar_or_class), *args])
    return subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=timeout)


# ---- Smart Universal Binary Runner (pc-run) ----

def inspect_elf_target(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        eh = f.read(64)
        if eh[:4] != b"\x7fELF" or len(eh) < 52:
            return {"is_elf": False}
        ei_class = eh[4]  # 1=32, 2=64
        e_type, e_machine = struct.unpack_from("<HH", eh, 16)
        arch_map = {3: "i386", 40: "arm", 62: "x86_64", 183: "aarch64", 243: "riscv64"}
        arch = arch_map.get(e_machine, f"machine-{e_machine}")
        has_interp = False
        has_needed = False
        is_android = False
        if ei_class == 2 and len(eh) == 64:
            e_phoff = struct.unpack_from("<Q", eh, 32)[0]
            e_phentsize, e_phnum = struct.unpack_from("<HH", eh, 54)
            f.seek(e_phoff)
            ph_raw = f.read(e_phentsize * min(e_phnum, 64))
            for idx in range(min(e_phnum, 64)):
                off = idx * e_phentsize
                if off + 56 > len(ph_raw):
                    break
                p_type, _p_flags, p_offset, _v, _pa, p_filesz, _ms, _al = struct.unpack_from("<IIQQQQQQ", ph_raw, off)
                if p_type == 3 and 0 < p_filesz < 256:  # PT_INTERP
                    has_interp = True
                    f.seek(p_offset)
                    interp = f.read(p_filesz)
                    if b"/system/bin/linker" in interp:
                        is_android = True
                elif p_type == 2 and 0 < p_filesz < 65536:  # PT_DYNAMIC
                    f.seek(p_offset)
                    dyn_raw = f.read(p_filesz)
                    for doff in range(0, len(dyn_raw) - 15, 16):
                        d_tag, _d_val = struct.unpack_from("<qQ", dyn_raw, doff)
                        if d_tag == 0:
                            break
                        if d_tag == 1:  # DT_NEEDED
                            has_needed = True
        head = eh + path.read_bytes()[64:4096]
        if b"/system/bin/linker" in head or b"Android" in head:
            is_android = True
        return {
            "is_elf": True,
            "bits": 64 if ei_class == 2 else 32,
            "e_type": e_type,
            "arch": arch,
            "has_interp": has_interp,
            "has_needed": has_needed,
            "is_android": is_android,
        }


def run_any_binary(target: str | Path, args: list[str] | None = None, timeout: int = 45) -> dict[str, Any]:
    p = Path(target).resolve()
    args = args or []
    if not p.exists():
        return {"ok": False, "error": f"File not found: {p}"}
    ext = p.suffix.lower()
    t0 = time.perf_counter()

    if ext == ".wasm":
        res = run_tool("wasmtime", [str(p), *args], timeout=timeout)
        runner = "wasmtime"
    elif ext == ".jar":
        res = run_java_tool(p, args, timeout=timeout)
        runner = "java-25"
    elif ext == ".lua":
        tool = "luajit" if resolve_tool("luajit") else "lua5.4"
        res = run_tool(tool, [str(p), *args], timeout=timeout)
        runner = tool
    elif ext == ".py":
        res = subprocess.run([str(WORKSPACE / ".venv" / "bin" / "python"), str(p), *args], text=True, capture_output=True, timeout=timeout)
        runner = "python3.14"
    elif ext in {".js", ".mjs", ".ts"}:
        res = run_tool(VSCODROID_BIN / "node", [str(p), *args], timeout=timeout)
        runner = "node24"
    else:
        elf = inspect_elf_target(p)
        if not elf["is_elf"]:
            return {"ok": False, "error": f"Unsupported executable format for {p.name}"}
        arch = elf["arch"]
        elf_run = PC_BIN / "pc-elf-run"
        if arch == "aarch64" and elf.get("bits") == 64 and not elf.get("has_needed") and (not elf.get("has_interp") or elf.get("is_android")) and elf_run.exists():
            res = subprocess.run([LINKER64, str(elf_run), str(p), *args], env=build_pc_env(p), text=True, capture_output=True, timeout=timeout)
            runner = "pc-elf-run-native-aarch64"
        elif arch == "aarch64" and elf["is_android"]:
            res = subprocess.run([LINKER64, str(p), *args], env=build_pc_env(p), text=True, capture_output=True, timeout=timeout)
            runner = "linker64-android-aarch64"
        else:
            qemu_map = {
                "x86_64": "qemu-x86_64",
                "i386": "qemu-i386",
                "riscv64": "qemu-riscv64",
                "arm": "qemu-arm",
                "aarch64": "qemu-aarch64",
            }
            q = qemu_map.get(arch)
            if not q or not resolve_tool(q):
                return {"ok": False, "error": f"No runner for ELF arch={arch}"}
            res = run_tool(q, [str(p), *args], timeout=timeout)
            runner = q

    return {
        "ok": res.returncode == 0,
        "runner": runner,
        "exitCode": res.returncode,
        "stdout": res.stdout,
        "stderr": res.stderr,
        "elapsedMs": round((time.perf_counter() - t0) * 1000, 2),
    }


# ---- IDA-Class Static Analysis, Disassembly, CFG & Decompilation (radare2 / jadx / procyon / wabt) ----

def _parse_json_safe(raw: str, default: Any) -> Any:
    txt = raw.strip()
    if not txt:
        return default
    # radare2 may print minor warnings before JSON array/object
    for idx, ch in enumerate(txt):
        if ch in "[{":
            try:
                return json.loads(txt[idx:])
            except json.JSONDecodeError:
                pass
    return default


def _run_r2_cmd(binary: Path, r2_cmd: str, timeout: int = 45) -> str:
    res = run_tool("r2", ["-e", "scr.color=0", "-e", "bin.relocs.apply=true", "-q", "-c", r2_cmd, str(binary)], timeout=timeout)
    if res.returncode != 0 and not res.stdout.strip():
        # Fallback to rizin if r2 exited non-zero without output
        if resolve_tool("rizin"):
            rz = run_tool("rizin", ["-e", "scr.color=0", "-q", "-c", r2_cmd, str(binary)], timeout=timeout)
            return rz.stdout
    return res.stdout


def analyze_binary(path: str | Path) -> dict[str, Any]:
    p = Path(path).resolve()
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}
    data = p.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    ext = p.suffix.lower()

    if ext == ".wasm":
        return _analyze_wasm(p, len(data), sha256)
    if ext in {".apk", ".dex"}:
        return _analyze_android(p, len(data), sha256)
    if ext in {".jar", ".class"}:
        return _analyze_jvm(p, len(data), sha256)

    info_raw = _run_r2_cmd(p, "iIj")
    funcs_raw = _run_r2_cmd(p, "aaa;aflj")
    secs_raw = _run_r2_cmd(p, "iSj")
    imps_raw = _run_r2_cmd(p, "iij")
    exps_raw = _run_r2_cmd(p, "iEj")
    strs_raw = _run_r2_cmd(p, "izj")

    info = _parse_json_safe(info_raw, {})
    funcs = _parse_json_safe(funcs_raw, [])
    secs = _parse_json_safe(secs_raw, [])
    imps = _parse_json_safe(imps_raw, [])
    exps = _parse_json_safe(exps_raw, [])
    strs = _parse_json_safe(strs_raw, [])

    clean_funcs = [
        {
            "name": f.get("name", f"fcn_{f.get('offset', 0):x}"),
            "offset": f.get("offset", 0),
            "addr": f"0x{f.get('offset', 0):x}",
            "size": f.get("size", 0),
            "nbbs": f.get("nbbs", 0),
            "cc": f.get("cc", 1),
            "signature": f.get("signature", ""),
        }
        for f in (funcs if isinstance(funcs, list) else [])
    ]
    clean_funcs.sort(key=lambda x: x["offset"])

    return {
        "ok": True,
        "kind": "native",
        "path": str(p),
        "name": p.name,
        "size": len(data),
        "sha256": sha256,
        "info": info,
        "sections": secs[:80] if isinstance(secs, list) else [],
        "imports": imps[:150] if isinstance(imps, list) else [],
        "exports": exps[:150] if isinstance(exps, list) else [],
        "strings": [
            {
                "addr": f"0x{s.get('vaddr', s.get('paddr', 0)):x}",
                "length": s.get("length", 0),
                "section": s.get("section", ""),
                "type": s.get("type", "ascii"),
                "string": s.get("string", ""),
            }
            for s in (strs[:250] if isinstance(strs, list) else [])
        ],
        "functions": clean_funcs[:300],
        "functionCount": len(clean_funcs),
    }


def _wasm_to_c(p: Path) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="wasm2c_", dir=str(TMP_DIR)) as td:
        out_c = Path(td) / "out.c"
        res = run_tool("wasm2c", [str(p), "-o", str(out_c)])
        if res.returncode == 0 and out_c.exists():
            return True, out_c.read_text(encoding="utf-8", errors="replace")
        return False, (res.stderr or res.stdout)


def _analyze_wasm(p: Path, size: int, sha256: str) -> dict[str, Any]:
    objdump = run_tool("wasm-objdump", ["-h", "-x", str(p)])
    wat = run_tool("wasm2wat", [str(p)])
    _ok, decomp_c = _wasm_to_c(p)
    funcs = []
    for line in wat.stdout.splitlines():
        m = re.match(r"^\s*\(func\s+(\$[^\s()]+|\(;(\d+);\))", line)
        if m:
            fname = m.group(1)
            funcs.append({"name": fname, "addr": fname, "offset": len(funcs), "size": 0, "nbbs": 1, "cc": 1})
    return {
        "ok": True,
        "kind": "wasm",
        "path": str(p),
        "name": p.name,
        "size": size,
        "sha256": sha256,
        "info": {"bin": {"arch": "wasm32", "bintype": "wasm"}},
        "functions": funcs[:300],
        "functionCount": len(funcs),
        "objdump": objdump.stdout[:20000],
        "wat": wat.stdout[:35000],
        "decompiled": decomp_c[:35000],
        "sections": [],
        "imports": [],
        "exports": [],
        "strings": [],
    }


def _analyze_android(p: Path, size: int, sha256: str) -> dict[str, Any]:
    out_dir = Path(tempfile.mkdtemp(prefix="jadx_", dir=str(TMP_DIR)))
    try:
        res = run_tool("jadx", ["-d", str(out_dir), "--no-res" if p.suffix.lower() == ".dex" else "--threads-count", "4", str(p)], timeout=60)
        java_files = sorted(out_dir.rglob("*.java"))
        funcs = [
            {
                "name": str(jf.relative_to(out_dir)),
                "addr": str(jf.relative_to(out_dir)),
                "offset": idx,
                "size": jf.stat().st_size,
                "nbbs": 1,
                "cc": 1,
            }
            for idx, jf in enumerate(java_files[:250])
        ]
        preview = ""
        if java_files:
            preview = java_files[0].read_text(encoding="utf-8", errors="replace")[:25000]
        return {
            "ok": True,
            "kind": "android",
            "path": str(p),
            "name": p.name,
            "size": size,
            "sha256": sha256,
            "info": {"bin": {"arch": "dalvik", "bintype": p.suffix.lstrip(".")}},
            "functions": funcs,
            "functionCount": len(java_files),
            "decompiled": preview,
            "jadxLog": (res.stdout + "\n" + res.stderr)[-3000:],
            "sections": [],
            "imports": [],
            "exports": [],
            "strings": [],
        }
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def _analyze_jvm(p: Path, size: int, sha256: str) -> dict[str, Any]:
    dec = run_tool("procyon-decompiler", [str(p)], timeout=45)
    jp = run_tool("javap", ["-c", "-p", str(p)], timeout=30) if p.suffix.lower() == ".class" else None
    return {
        "ok": True,
        "kind": "jvm",
        "path": str(p),
        "name": p.name,
        "size": size,
        "sha256": sha256,
        "info": {"bin": {"arch": "jvm", "bintype": p.suffix.lstrip(".")}},
        "functions": [{"name": p.stem, "addr": "0x0", "offset": 0, "size": size, "nbbs": 1, "cc": 1}],
        "functionCount": 1,
        "decompiled": dec.stdout[:40000] or dec.stderr[:4000],
        "disassembly": jp.stdout[:30000] if jp else "",
        "sections": [],
        "imports": [],
        "exports": [],
        "strings": [],
    }


def disassemble_function(path: str | Path, target: str = "entry0", count: int = 120) -> dict[str, Any]:
    p = Path(path).resolve()
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}
    if p.suffix.lower() == ".wasm":
        wat = run_tool("wasm2wat", [str(p)])
        return {"ok": True, "target": target, "text": wat.stdout[:40000], "ops": []}

    raw_json = _run_r2_cmd(p, f"aaa;s {target};pdfj")
    parsed = _parse_json_safe(raw_json, None)
    if not parsed or not parsed.get("ops"):
        # Fallback to pdj N at target
        pdj_raw = _run_r2_cmd(p, f"aa;s {target};pdj {count}")
        ops = _parse_json_safe(pdj_raw, [])
        txt = _run_r2_cmd(p, f"aa;s {target};pd {count}")
        return {"ok": True, "target": target, "ops": ops, "text": txt}

    txt = _run_r2_cmd(p, f"aaa;s {target};pdf")
    return {
        "ok": True,
        "target": parsed.get("name", target),
        "addr": f"0x{parsed.get('addr', 0):x}",
        "ops": parsed.get("ops", []),
        "text": txt,
    }


def decompile_function(path: str | Path, target: str = "entry0") -> dict[str, Any]:
    p = Path(path).resolve()
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}
    ext = p.suffix.lower()
    if ext == ".wasm":
        ok_c, code_c = _wasm_to_c(p)
        return {"ok": ok_c, "engine": "wabt:wasm2c", "code": code_c}
    if ext in {".jar", ".class"}:
        res = run_tool("procyon-decompiler", [str(p)])
        return {"ok": res.returncode == 0, "engine": "procyon-decompiler", "code": res.stdout or res.stderr}
    if ext in {".apk", ".dex"}:
        out_dir = Path(tempfile.mkdtemp(prefix="jadx_dec_", dir=str(TMP_DIR)))
        try:
            run_tool("jadx", ["-d", str(out_dir), "--threads-count", "4", str(p)], timeout=60)
            chosen = None
            for jf in sorted(out_dir.rglob("*.java")):
                rel = str(jf.relative_to(out_dir))
                if target in ("entry0", "") or target in rel:
                    chosen = jf
                    break
            code = chosen.read_text(encoding="utf-8", errors="replace") if chosen else "// No matching Java class found"
            return {"ok": True, "engine": "jadx", "code": code[:50000]}
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)

    pdc = _run_r2_cmd(p, f"aaa;s {target};pdc")
    xrefs_to = _parse_json_safe(_run_r2_cmd(p, f"aaa;s {target};axtj"), [])
    xrefs_from = _parse_json_safe(_run_r2_cmd(p, f"aaa;s {target};axfj"), [])
    return {
        "ok": True,
        "engine": "radare2:pdc",
        "target": target,
        "code": pdc,
        "xrefsTo": xrefs_to[:50] if isinstance(xrefs_to, list) else [],
        "xrefsFrom": xrefs_from[:50] if isinstance(xrefs_from, list) else [],
    }


def get_cfg(path: str | Path, target: str = "main") -> dict[str, Any]:
    p = Path(path).resolve()
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}
    raw = _run_r2_cmd(p, f"aaa;s {target};agj")
    graphs = _parse_json_safe(raw, [])
    if not graphs:
        return {"ok": True, "target": target, "blocks": [], "edges": [], "name": target}
    g = graphs[0]
    blocks = []
    edges = []
    for blk in g.get("blocks", []):
        src = blk.get("offset", 0)
        ops = [
            {"addr": f"0x{op.get('offset', 0):x}", "disasm": op.get("opcode", op.get("disasm", "")), "bytes": op.get("bytes", "")}
            for op in blk.get("ops", [])
        ]
        blocks.append({"offset": src, "addr": f"0x{src:x}", "size": blk.get("size", 0), "ops": ops})
        if "jump" in blk:
            edges.append({"from": f"0x{src:x}", "to": f"0x{blk['jump']:x}", "type": "jump"})
        if "fail" in blk:
            edges.append({"from": f"0x{src:x}", "to": f"0x{blk['fail']:x}", "type": "fail"})
    return {"ok": True, "name": g.get("name", target), "blocks": blocks, "edges": edges}


def hex_dump(path: str | Path, offset: int = 0, length: int = 512) -> dict[str, Any]:
    p = Path(path).resolve()
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}
    size = p.stat().st_size
    offset = max(0, min(offset, size))
    length = max(1, min(length, 4096))
    with open(p, "rb") as f:
        f.seek(offset)
        chunk = f.read(length)
    rows = []
    for i in range(0, len(chunk), 16):
        sl = chunk[i : i + 16]
        hex_cols = " ".join(f"{b:02x}" for b in sl)
        ascii_col = "".join(chr(b) if 32 <= b < 127 else "." for b in sl)
        rows.append({"addr": f"0x{offset + i:08x}", "hex": hex_cols, "ascii": ascii_col})
    return {"ok": True, "offset": offset, "length": len(chunk), "totalSize": size, "rows": rows}


def scan_signatures(path: str | Path, custom_yara: str | None = None) -> dict[str, Any]:
    p = Path(path).resolve()
    if not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}

    default_rule = r"""
rule Embedded_ELF_Header { strings: $e = { 7F 45 4C 46 } condition: $e }
rule Embedded_PE_Header { strings: $mz = "MZ" $pe = { 50 45 00 00 } condition: $mz and $pe }
rule Embedded_ZIP_APK { strings: $pk = { 50 4B 03 04 } condition: $pk }
rule UPX_Packed { strings: $u = "UPX!" condition: $u }
rule Suspicious_Shell_Exec { strings: $s1 = "/bin/sh" $s2 = "execve" $s3 = "system(" condition: any of them }
rule Crypto_Constants_AES_SBOX { strings: $s = { 63 7C 77 7B F2 6B 6F C5 } condition: $s }
"""
    rule_text = custom_yara.strip() if custom_yara and custom_yara.strip() else default_rule
    with tempfile.NamedTemporaryFile("w", suffix=".yar", delete=False, dir=str(TMP_DIR)) as tf:
        tf.write(rule_text)
        rule_path = Path(tf.name)
    try:
        yara_res = run_tool("yara", ["-s", str(rule_path), str(p)], timeout=20)
        bw_res = run_tool("binwalk", [str(p)], timeout=30) if resolve_tool("binwalk") else None
        ex_res = run_tool("exiftool", ["-json", str(p)], timeout=20) if resolve_tool("exiftool") else None
        upx_res = run_tool("upx", ["-t", str(p)], timeout=15) if resolve_tool("upx") else None
        return {
            "ok": True,
            "yaraMatches": [ln for ln in yara_res.stdout.splitlines() if ln.strip()],
            "yaraError": yara_res.stderr.strip(),
            "binwalk": bw_res.stdout if bw_res else "",
            "exiftool": _parse_json_safe(ex_res.stdout, []) if ex_res else [],
            "upxTest": (upx_res.stdout + upx_res.stderr).strip() if upx_res else "",
        }
    finally:
        rule_path.unlink(missing_ok=True)


# ---- Protocol, Codec & Raw Machine-Code Decoders ----

def _decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 70:
            raise ValueError("Varint too long")
    raise ValueError("Truncated varint")


def decode_protobuf_raw(buf: bytes, depth: int = 0) -> list[dict[str, Any]]:
    """Decode raw Protobuf wire format without a .proto schema."""
    if depth > 6:
        return []
    pos = 0
    fields: list[dict[str, Any]] = []
    while pos < len(buf):
        tag, pos = _decode_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x7
        if field_num == 0:
            raise ValueError("Invalid field 0")
        entry: dict[str, Any] = {"field": field_num, "wireType": wire_type}
        if wire_type == 0:
            v, pos = _decode_varint(buf, pos)
            entry["type"] = "varint"
            entry["uint"] = v
            entry["sint"] = (v >> 1) ^ -(v & 1)
        elif wire_type == 1:
            if pos + 8 > len(buf):
                raise ValueError("Truncated 64-bit field")
            raw8 = buf[pos : pos + 8]
            pos += 8
            entry["type"] = "fixed64"
            entry["uint64"] = struct.unpack("<Q", raw8)[0]
            entry["double"] = struct.unpack("<d", raw8)[0]
        elif wire_type == 2:
            ln, pos = _decode_varint(buf, pos)
            if pos + ln > len(buf):
                raise ValueError("Truncated length-delimited field")
            sub = buf[pos : pos + ln]
            pos += ln
            entry["type"] = "bytes"
            entry["length"] = ln
            try:
                txt = sub.decode("utf-8")
                if all(ch.isprintable() or ch in "\r\n\t" for ch in txt):
                    entry["utf8"] = txt
            except UnicodeDecodeError:
                pass
            if ln >= 2:
                try:
                    nested = decode_protobuf_raw(sub, depth + 1)
                    if nested:
                        entry["nested"] = nested
                except Exception:
                    pass
            entry["hex"] = sub[:64].hex()
        elif wire_type == 5:
            if pos + 4 > len(buf):
                raise ValueError("Truncated 32-bit field")
            raw4 = buf[pos : pos + 4]
            pos += 4
            entry["type"] = "fixed32"
            entry["uint32"] = struct.unpack("<I", raw4)[0]
            entry["float"] = struct.unpack("<f", raw4)[0]
        else:
            raise ValueError(f"Unsupported wire type {wire_type}")
        fields.append(entry)
    return fields


def decode_asn1_der(buf: bytes, offset: int = 0, end: int | None = None, depth: int = 0) -> list[dict[str, Any]]:
    """Decode ASN.1 BER/DER TLV tree cleanly in pure Python."""
    if end is None:
        end = len(buf)
    if depth > 12:
        return []
    nodes: list[dict[str, Any]] = []
    tag_names = {
        0x01: "BOOLEAN", 0x02: "INTEGER", 0x03: "BIT STRING", 0x04: "OCTET STRING",
        0x05: "NULL", 0x06: "OBJECT IDENTIFIER", 0x0C: "UTF8String",
        0x13: "PrintableString", 0x16: "IA5String", 0x17: "UTCTime",
        0x18: "GeneralizedTime", 0x30: "SEQUENCE", 0x31: "SET",
    }
    pos = offset
    while pos < end:
        tag = buf[pos]
        pos += 1
        if pos >= end:
            break
        lb = buf[pos]
        pos += 1
        if lb & 0x80:
            nbytes = lb & 0x7F
            if pos + nbytes > end:
                raise ValueError("Truncated ASN.1 length")
            length = int.from_bytes(buf[pos : pos + nbytes], "big")
            pos += nbytes
        else:
            length = lb
        if pos + length > end:
            raise ValueError("ASN.1 value overflows buffer")
        val = buf[pos : pos + length]
        pos += length
        constructed = bool(tag & 0x20)
        node: dict[str, Any] = {
            "tag": f"0x{tag:02x}",
            "name": tag_names.get(tag, f"CONTEXT[{tag & 0x1F}]" if (tag & 0xC0) == 0x80 else "UNKNOWN"),
            "length": length,
        }
        if constructed:
            node["children"] = decode_asn1_der(buf, pos - length, pos, depth + 1)
        elif tag == 0x02:
            node["int"] = int.from_bytes(val, "big", signed=True)
        elif tag in (0x0C, 0x13, 0x16, 0x17, 0x18):
            node["text"] = val.decode("utf-8", errors="replace")
        else:
            node["hex"] = val[:64].hex()
        nodes.append(node)
    return nodes


def _parse_input_bytes(data: str, input_format: str = "auto") -> bytes:
    fmt = input_format.lower()
    s = data.strip()
    if fmt == "hex" or (fmt == "auto" and re.fullmatch(r"(?:0x)?[0-9a-fA-F\s]+", s) and len(re.sub(r"\s+", "", s.removeprefix("0x"))) % 2 == 0 and len(s) >= 4):
        cleaned = re.sub(r"\s+", "", s.removeprefix("0x"))
        return bytes.fromhex(cleaned)
    if fmt == "base64":
        pad = "=" * (-len(s) % 4)
        return base64.b64decode(s + pad)
    return data.encode("utf-8")


def decode_payload(mode: str, data: str, input_format: str = "utf8", key: str = "") -> dict[str, Any]:
    mode = mode.lower().strip()
    if mode == "base64":
        pad = "=" * (-len(data.strip()) % 4)
        raw = base64.b64decode(data.strip() + pad)
        return {"ok": True, "mode": mode, "hex": raw.hex(), "utf8": raw.decode("utf-8", errors="replace"), "length": len(raw)}
    if mode == "base32":
        raw = base64.b32decode(data.strip(), casefold=True)
        return {"ok": True, "mode": mode, "hex": raw.hex(), "utf8": raw.decode("utf-8", errors="replace")}
    if mode == "base85":
        raw = base64.b85decode(data.strip())
        return {"ok": True, "mode": mode, "hex": raw.hex(), "utf8": raw.decode("utf-8", errors="replace")}
    if mode == "hex":
        raw = _parse_input_bytes(data, "hex")
        return {"ok": True, "mode": mode, "utf8": raw.decode("utf-8", errors="replace"), "base64": base64.b64encode(raw).decode()}
    if mode == "url":
        return {"ok": True, "mode": mode, "decoded": urllib.parse.unquote_plus(data)}
    if mode == "jwt":
        parts = data.strip().split(".")
        if len(parts) < 2:
            return {"ok": False, "error": "Invalid JWT (expected header.payload[.sig])"}
        def b64u(seg: str) -> dict[str, Any]:
            raw = base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))
            return json.loads(raw.decode("utf-8"))
        return {"ok": True, "mode": "jwt", "header": b64u(parts[0]), "payload": b64u(parts[1]), "signatureHex": base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4)).hex() if len(parts) > 2 and parts[2] else ""}
    if mode == "protobuf":
        raw = _parse_input_bytes(data, "hex" if input_format == "auto" else input_format)
        fields = decode_protobuf_raw(raw)
        protoc_out = ""
        if resolve_tool("protoc"):
            pr = run_tool("protoc", ["--decode_raw"], input_data=raw.decode("latin1"))
            protoc_out = pr.stdout
        return {"ok": True, "mode": "protobuf", "fields": fields, "protoc": protoc_out}
    if mode == "asn1":
        raw = _parse_input_bytes(data, "hex" if input_format == "auto" else input_format)
        return {"ok": True, "mode": "asn1", "tree": decode_asn1_der(raw)}
    if mode == "xor_bruteforce":
        raw = _parse_input_bytes(data, "hex" if input_format == "auto" else input_format)
        cands = []
        for k in range(256):
            dec = bytes(b ^ k for b in raw)
            printable = sum(1 for c in dec if 32 <= c < 127 or c in (9, 10, 13))
            if printable / max(1, len(dec)) >= 0.85:
                txt = dec.decode("utf-8", errors="replace")
                quality = sum(
                    2.0 if (65 <= c <= 90 or 97 <= c <= 122 or 48 <= c <= 57) else
                    1.5 if c in (32, 95, 123, 125, 45, 46, 58, 10) else
                    0.3 if 32 <= c < 127 else -3.0
                    for c in dec
                ) / max(1, len(dec))
                if any(w in txt for w in ("http", "FLAG", "flag", "CTF", "key", "pass", "json", "{")):
                    quality += 1.0
                cands.append({"keyHex": f"0x{k:02x}", "score": round(quality, 3), "text": txt[:240]})
        cands.sort(key=lambda x: -x["score"])
        return {"ok": True, "mode": "xor_bruteforce", "candidates": cands[:24]}
    if mode == "xor_key":
        raw = _parse_input_bytes(data, input_format)
        kb = key.encode("utf-8") if key else b"\x00"
        out = bytes(b ^ kb[i % len(kb)] for i, b in enumerate(raw))
        return {"ok": True, "mode": "xor_key", "hex": out.hex(), "utf8": out.decode("utf-8", errors="replace")}
    if mode in {"gzip", "zlib", "zstd", "lzma"}:
        raw = _parse_input_bytes(data, input_format)
        dec = {"gzip": gzip.decompress, "zlib": zlib.decompress, "zstd": zstd.decompress, "lzma": lzma.decompress}[mode](raw)
        return {"ok": True, "mode": mode, "utf8": dec.decode("utf-8", errors="replace"), "hex": dec[:256].hex(), "length": len(dec)}
    if mode == "cbor":
        import cbor2
        raw = _parse_input_bytes(data, "hex" if input_format == "auto" else input_format)
        return {"ok": True, "mode": "cbor", "decoded": cbor2.loads(raw)}
    if mode == "msgpack":
        import umsgpack
        raw = _parse_input_bytes(data, "hex" if input_format == "auto" else input_format)
        return {"ok": True, "mode": "msgpack", "decoded": umsgpack.unpackb(raw)}
    if mode == "x509":
        from cryptography import x509
        raw = _parse_input_bytes(data, "utf8" if "BEGIN CERTIFICATE" in data else input_format)
        cert = x509.load_pem_x509_certificate(raw) if b"BEGIN CERTIFICATE" in raw else x509.load_der_x509_certificate(raw)
        return {
            "ok": True,
            "mode": "x509",
            "subject": cert.subject.rfc4514_string(),
            "issuer": cert.issuer.rfc4514_string(),
            "serialNumber": hex(cert.serial_number),
            "notValidBefore": cert.not_valid_before_utc.isoformat(),
            "notValidAfter": cert.not_valid_after_utc.isoformat(),
        }

    return {"ok": False, "error": f"Unknown decode mode: {mode}"}


# ---- Capstone Disassembly & Assembler ----

_ARCH_MAP = {
    "arm64": ("arm", "64"),
    "aarch64": ("arm", "64"),
    "arm": ("arm", "32"),
    "thumb": ("arm", "16"),
    "x86_64": ("x86", "64"),
    "x64": ("x86", "64"),
    "x86": ("x86", "32"),
    "riscv64": ("riscv", "64"),
    "mips": ("mips", "32"),
}


_CS_ARCH_MAP = {
    "arm64": "arm64",
    "aarch64": "arm64",
    "arm": "arm",
    "thumb": "thumb",
    "x86_64": "x64",
    "x64": "x64",
    "x86": "x32",
    "riscv64": "riscv64",
    "mips": "mips",
}


def disasm_bytes(arch: str, hex_bytes: str, base_addr: int = 0x1000) -> dict[str, Any]:
    arch_norm, bits = _ARCH_MAP.get(arch.lower(), ("arm", "64"))
    cs_arch = _CS_ARCH_MAP.get(arch.lower(), "arm64")
    cleaned = re.sub(r"[^0-9a-fA-F]", "", hex_bytes.replace("0x", "").replace("\\x", ""))
    raw = bytes.fromhex(cleaned)
    if resolve_tool("cstool"):
        res = run_tool("cstool", [cs_arch, raw.hex(), f"0x{base_addr:x}"])
        lines = [" ".join(ln.split()) for ln in res.stdout.splitlines() if ln.strip()]
        if res.returncode == 0 and lines:
            return {"ok": True, "arch": arch_norm, "bits": bits, "instructions": lines, "text": "\n".join(lines), "stderr": res.stderr}
    res = run_tool("rasm2", ["-a", arch_norm, "-b", bits, "-o", f"0x{base_addr:x}", "-d", raw.hex()])
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    return {"ok": res.returncode == 0 and bool(lines), "arch": arch_norm, "bits": bits, "instructions": lines, "text": "\n".join(lines), "stderr": res.stderr}


def assemble_code(arch: str, asm_text: str) -> dict[str, Any]:
    arch_norm, bits = _ARCH_MAP.get(arch.lower(), ("arm", "64"))
    joined = "; ".join(ln.strip() for ln in asm_text.splitlines() if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith(";"))
    res = run_tool("rasm2", ["-a", arch_norm, "-b", bits, joined])
    hx = res.stdout.strip().replace("\n", "")
    return {"ok": res.returncode == 0 and bool(hx), "arch": arch_norm, "bits": bits, "hex": hx, "bytesLen": len(hx) // 2, "stderr": res.stderr}


# ---- Unicorn Multi-Arch CPU Emulator (direct ctypes -> libunicorn.so) ----

def emulate_unicorn(arch: str, code_hex: str, init_regs: dict[str, int] | None = None, max_insns: int = 64) -> dict[str, Any]:
    uni_so = PC_LIB / "libunicorn.so"
    if not uni_so.exists():
        return {"ok": False, "error": f"libunicorn.so missing at {uni_so}"}
    # Ensure libunicorn dependencies can resolve
    for dep in ("libstdc++.so", "libc++_shared.so"):
        dp = PC_LIB / dep
        if dp.exists():
            try:
                ctypes.CDLL(str(dp), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass
    uc = ctypes.CDLL(str(uni_so))

    UC_ARCH_ARM = 1
    UC_ARCH_ARM64 = 2
    UC_ARCH_X86 = 4
    UC_ARCH_RISCV = 9
    UC_MODE_ARM = 0
    UC_MODE_THUMB = 1 << 4
    UC_MODE_32 = 1 << 2
    UC_MODE_64 = 1 << 3
    UC_MODE_RISCV64 = 1 << 2

    # Register IDs from unicorn headers (arm64 / x86 / arm / riscv)
    ARM64_REGS = {
        **{f"X{i}": (199 + i if i < 29 else (1 if i == 29 else 2)) for i in range(31)},
        "SP": 4, "PC": 260,
    }
    X86_64_REGS = {
        "RAX": 35, "RBX": 36, "RCX": 37, "RDX": 38, "RSI": 43, "RDI": 24, "RBP": 34, "RSP": 44, "RIP": 41,
        **{f"R{i}": 106 + (i - 8) for i in range(8, 16)},
    }
    ARM_REGS = {**{f"R{i}": 66 + i for i in range(13)}, "SP": 12, "LR": 10, "PC": 11}
    RISCV_REGS = {f"X{i}": 1 + i for i in range(32)}
    RISCV_REGS["PC"] = 33

    cfg = {
        "arm64": (UC_ARCH_ARM64, UC_MODE_ARM, ARM64_REGS),
        "aarch64": (UC_ARCH_ARM64, UC_MODE_ARM, ARM64_REGS),
        "x86_64": (UC_ARCH_X86, UC_MODE_64, X86_64_REGS),
        "x86": (UC_ARCH_X86, UC_MODE_32, X86_64_REGS),
        "arm": (UC_ARCH_ARM, UC_MODE_ARM, ARM_REGS),
        "thumb": (UC_ARCH_ARM, UC_MODE_THUMB, ARM_REGS),
        "riscv64": (UC_ARCH_RISCV, UC_MODE_RISCV64, RISCV_REGS),
    }.get(arch.lower())
    if not cfg:
        return {"ok": False, "error": f"Unsupported Unicorn arch: {arch}"}

    uc_arch, uc_mode, reg_map = cfg
    cleaned = re.sub(r"[\s,]+", "", code_hex.replace("0x", "").replace("\\x", ""))
    code = bytes.fromhex(cleaned)
    if not code:
        return {"ok": False, "error": "Empty machine code"}

    uc.uc_open.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    uc.uc_mem_map.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_size_t, ctypes.c_uint32]
    uc.uc_mem_write.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_char_p, ctypes.c_size_t]
    uc.uc_reg_write.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    uc.uc_reg_read.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    uc.uc_emu_start.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_size_t]
    uc.uc_close.argtypes = [ctypes.c_void_p]

    eng = ctypes.c_void_p()
    err = uc.uc_open(uc_arch, uc_mode, ctypes.byref(eng))
    if err != 0:
        return {"ok": False, "error": f"uc_open failed with code {err}"}

    CODE_ADDR = 0x100000
    STACK_ADDR = 0x200000
    try:
        if uc.uc_mem_map(eng, CODE_ADDR, 0x10000, 7) != 0:
            return {"ok": False, "error": "uc_mem_map code failed"}
        if uc.uc_mem_map(eng, STACK_ADDR, 0x10000, 7) != 0:
            return {"ok": False, "error": "uc_mem_map stack failed"}
        if uc.uc_mem_write(eng, CODE_ADDR, code, len(code)) != 0:
            return {"ok": False, "error": "uc_mem_write failed"}

        sp_val = ctypes.c_uint64(STACK_ADDR + 0x8000)
        if "SP" in reg_map:
            uc.uc_reg_write(eng, reg_map["SP"], ctypes.byref(sp_val))
        elif "RSP" in reg_map:
            uc.uc_reg_write(eng, reg_map["RSP"], ctypes.byref(sp_val))

        for k, v in (init_regs or {}).items():
            rk = k.upper()
            if rk in reg_map:
                val = ctypes.c_uint64(int(v))
                uc.uc_reg_write(eng, reg_map[rk], ctypes.byref(val))

        emu_err = uc.uc_emu_start(eng, CODE_ADDR, CODE_ADDR + len(code), 0, max_insns)
        regs_out: dict[str, str] = {}
        watch_keys = (
            [f"X{i}" for i in range(10)] + ["SP", "PC"]
            if "arm64" in arch.lower() or "aarch64" in arch.lower()
            else ["RAX", "RBX", "RCX", "RDX", "RSI", "RDI", "RSP", "RIP"]
            if "x86" in arch.lower()
            else list(reg_map.keys())[:12]
        )
        for rk in watch_keys:
            if rk in reg_map:
                v = ctypes.c_uint64(0)
                uc.uc_reg_read(eng, reg_map[rk], ctypes.byref(v))
                regs_out[rk] = f"0x{v.value:x}"

        return {"ok": emu_err == 0, "emuCode": emu_err, "arch": arch, "codeBytes": len(code), "registers": regs_out}
    finally:
        uc.uc_close(eng)


# ---- Polyglot Compiler & Execution Workbench ----

def compile_and_run(language: str, code: str, stdin_data: str = "", keep_dir: Path | None = None) -> dict[str, Any]:
    lang = language.lower().strip()
    work = keep_dir or Path(tempfile.mkdtemp(prefix="polyglot_", dir=str(TMP_DIR)))
    work.mkdir(parents=True, exist_ok=True)
    cleanup = keep_dir is None
    bin_path: Path | None = None
    compile_ms = 0.0
    run_ms = 0.0

    try:
        if lang in {"c", "tcc"}:
            src = work / "main.c"
            out_bin = work / "prog"
            src.write_text(code, encoding="utf-8")
            compiler = "tcc" if lang == "tcc" else "clang-21"
            t0 = time.perf_counter()
            cres = run_tool(compiler, [str(src), "-O2", "-o", str(out_bin)] if compiler == "clang-21" else [str(src), "-o", str(out_bin)], cwd=work)
            compile_ms = (time.perf_counter() - t0) * 1000
            if cres.returncode != 0:
                return {"ok": False, "stage": "compile", "compiler": compiler, "stderr": cres.stderr, "stdout": cres.stdout}
            bin_path = out_bin
            t1 = time.perf_counter()
            rres = subprocess.run([LINKER64, str(out_bin)], env=build_pc_env(out_bin), input=stdin_data, text=True, capture_output=True, timeout=20)
            run_ms = (time.perf_counter() - t1) * 1000
        elif lang in {"cpp", "c++"}:
            src = work / "main.cpp"
            out_bin = work / "prog"
            src.write_text(code, encoding="utf-8")
            t0 = time.perf_counter()
            cres = run_tool("clang++", [str(src), "-std=c++20", "-O2", "-lc++_shared", "-o", str(out_bin)], cwd=work)
            compile_ms = (time.perf_counter() - t0) * 1000
            if cres.returncode != 0:
                return {"ok": False, "stage": "compile", "compiler": "clang++-21", "stderr": cres.stderr, "stdout": cres.stdout}
            bin_path = out_bin
            t1 = time.perf_counter()
            rres = subprocess.run([LINKER64, str(out_bin)], env=build_pc_env(out_bin), input=stdin_data, text=True, capture_output=True, timeout=20)
            run_ms = (time.perf_counter() - t1) * 1000
        elif lang == "rust":
            src = work / "main.rs"
            out_bin = work / "prog"
            src.write_text(code, encoding="utf-8")
            t0 = time.perf_counter()
            cres = run_tool("rustc", [str(src), "-C", f"linker={VSCODROID_BIN / 'clang-21'}", "-O", "-o", str(out_bin)], cwd=work)
            compile_ms = (time.perf_counter() - t0) * 1000
            if cres.returncode != 0:
                return {"ok": False, "stage": "compile", "compiler": "rustc", "stderr": cres.stderr, "stdout": cres.stdout}
            bin_path = out_bin
            t1 = time.perf_counter()
            rres = subprocess.run([LINKER64, str(out_bin)], env=build_pc_env(out_bin), input=stdin_data, text=True, capture_output=True, timeout=20)
            run_ms = (time.perf_counter() - t1) * 1000
        elif lang == "go":
            src = work / "main.go"
            out_bin = work / "prog"
            src.write_text(code, encoding="utf-8")
            toolexec = VSCODROID_USR / "libexec" / "pcbin" / "pc-elf-run"
            if not toolexec.exists():
                toolexec = VSCODROID_USR / "libexec" / "tcbin" / "pc-elf-run"
            t0 = time.perf_counter()
            cres = run_tool("go", ["build", f"-toolexec={toolexec}", "-o", str(out_bin), str(src)], cwd=work, timeout=90)
            compile_ms = (time.perf_counter() - t0) * 1000
            if cres.returncode != 0:
                return {"ok": False, "stage": "compile", "compiler": "go", "stderr": cres.stderr, "stdout": cres.stdout}
            bin_path = out_bin
            t1 = time.perf_counter()
            run_res = run_any_binary(out_bin, timeout=20)
            run_ms = (time.perf_counter() - t1) * 1000
            rres = subprocess.CompletedProcess([], 0 if run_res["ok"] else run_res.get("exitCode", 1), run_res.get("stdout", ""), run_res.get("stderr", ""))
        elif lang == "zig":
            src = work / "main.zig"
            out_bin = work / "prog"
            zig_cache = work / "zig-cache"
            zig_cache.mkdir(parents=True, exist_ok=True)
            src.write_text(code, encoding="utf-8")
            t0 = time.perf_counter()
            cres = None
            lres = None
            for attempt in range(2):
                cres = run_tool(
                    "zig",
                    [
                        "run",
                        str(src),
                        "--zig-lib-dir",
                        str(PC_USR / "lib" / "zig" / "lib"),
                        "-target",
                        "aarch64-linux-musl",
                        "--cache-dir",
                        str(zig_cache),
                        "--verbose-link",
                    ],
                    cwd=work,
                    timeout=90,
                )
                ld_line = next((ln for ln in (cres.stderr + "\n" + cres.stdout).splitlines() if ln.strip().startswith("ld.lld ")), "")
                if not ld_line:
                    return {"ok": False, "stage": "compile", "compiler": "zig", "stderr": cres.stderr, "stdout": cres.stdout}
                toks = shlex.split(ld_line)[1:]  # drop leading "ld.lld"
                cleaned_toks: list[str] = []
                i = 0
                while i < len(toks):
                    if toks[i] == "-o" and i + 1 < len(toks):
                        cleaned_toks.extend(["-o", str(out_bin)])
                        i += 2
                    elif toks[i] == "-mllvm" and i + 1 < len(toks):
                        i += 2
                    else:
                        cleaned_toks.append(toks[i])
                        i += 1
                missing_inputs = any((t.endswith(".a") or t.endswith(".o")) and not Path(t).exists() for t in cleaned_toks)
                if not missing_inputs:
                    lres = run_tool("zig", ["ld.lld", *cleaned_toks], cwd=work, timeout=30)
                    if lres.returncode == 0 and out_bin.exists():
                        break
                if attempt == 0:
                    gcache = Path(build_pc_env()["ZIG_GLOBAL_CACHE_DIR"])
                    shutil.rmtree(gcache / "z", ignore_errors=True)
                    shutil.rmtree(zig_cache, ignore_errors=True)
                    zig_cache.mkdir(parents=True, exist_ok=True)
            compile_ms = (time.perf_counter() - t0) * 1000
            if not lres or lres.returncode != 0 or not out_bin.exists():
                return {"ok": False, "stage": "link", "compiler": "zig ld.lld", "stderr": lres.stderr if lres else cres.stderr, "stdout": lres.stdout if lres else ""}
            bin_path = out_bin
            t1 = time.perf_counter()
            run_res = run_any_binary(out_bin, timeout=20)
            run_ms = (time.perf_counter() - t1) * 1000
            rres = subprocess.CompletedProcess([], 0 if run_res["ok"] else run_res.get("exitCode", 1), run_res.get("stdout", ""), run_res.get("stderr", ""))
        elif lang in {"nasm", "x86_64", "nasm_x86_64"}:
            src = work / "main.asm"
            obj = work / "main.o"
            out_bin = work / "prog"
            src.write_text(code, encoding="utf-8")
            t0 = time.perf_counter()
            cres = run_tool("nasm", ["-f", "elf64", str(src), "-o", str(obj)], cwd=work)
            if cres.returncode != 0:
                return {"ok": False, "stage": "assemble", "compiler": "nasm", "stderr": cres.stderr}
            lres = run_tool("ld.lld", [str(obj), "-o", str(out_bin)], cwd=work)
            compile_ms = (time.perf_counter() - t0) * 1000
            if lres.returncode != 0:
                return {"ok": False, "stage": "link", "compiler": "ld.lld", "stderr": lres.stderr}
            bin_path = out_bin
            t1 = time.perf_counter()
            rres = run_tool("qemu-x86_64", [str(out_bin)], cwd=work, input_data=stdin_data)
            run_ms = (time.perf_counter() - t1) * 1000
        elif lang in {"wat", "wasm"}:
            src = work / "main.wat"
            out_bin = work / "prog.wasm"
            src.write_text(code, encoding="utf-8")
            t0 = time.perf_counter()
            cres = run_tool("wat2wasm", [str(src), "-o", str(out_bin)], cwd=work)
            compile_ms = (time.perf_counter() - t0) * 1000
            if cres.returncode != 0:
                return {"ok": False, "stage": "compile", "compiler": "wat2wasm", "stderr": cres.stderr}
            bin_path = out_bin
            t1 = time.perf_counter()
            rres = run_tool("wasmtime", [str(out_bin)], cwd=work, input_data=stdin_data)
            run_ms = (time.perf_counter() - t1) * 1000
        elif lang in {"lua", "luajit"}:
            src = work / "main.lua"
            src.write_text(code, encoding="utf-8")
            tool = "luajit" if lang == "luajit" and resolve_tool("luajit") else "lua5.4"
            t1 = time.perf_counter()
            rres = run_tool(tool, [str(src)], cwd=work, input_data=stdin_data)
            run_ms = (time.perf_counter() - t1) * 1000
        elif lang == "java":
            m = re.search(r"public\s+class\s+([A-Za-z_]\w*)", code)
            cls = m.group(1) if m else "Main"
            src = work / f"{cls}.java"
            src.write_text(code, encoding="utf-8")
            javac = VSCODROID_USR / "lib" / "jvm" / "java-25-openjdk" / "bin" / "javac"
            t0 = time.perf_counter()
            env = build_pc_env(javac)
            env["TERMUX__PREFIX"] = str(VSCODROID_USR)
            cres = subprocess.run([LINKER64, str(javac), "-J-XX:UseSVE=0", str(src)], env=env, text=True, capture_output=True, timeout=30)
            compile_ms = (time.perf_counter() - t0) * 1000
            if cres.returncode != 0:
                return {"ok": False, "stage": "compile", "compiler": "javac-25", "stderr": cres.stderr}
            bin_path = work / f"{cls}.class"
            t1 = time.perf_counter()
            rres = run_java_tool("", [], cp=str(work), main_class=cls, timeout=20)
            run_ms = (time.perf_counter() - t1) * 1000
        elif lang == "kotlin":
            kotlin_dir = WORKSPACE / ".android_toolchain" / "kotlin"
            src = work / "Main.kt"
            out_jar = work / "prog.jar"
            src.write_text(code, encoding="utf-8")
            t0 = time.perf_counter()
            cp = ":".join(
                str(kotlin_dir / j)
                for j in (
                    "kotlin-compiler-embeddable.jar",
                    "kotlin-stdlib.jar",
                    "kotlin-reflect.jar",
                    "kotlinx-coroutines-core.jar",
                    "annotations.jar",
                )
            )
            rt_cp = f"{kotlin_dir / 'kotlin-stdlib.jar'}:{kotlin_dir / 'kotlin-reflect.jar'}"
            cres = run_java_tool(
                "",
                [str(src), "-no-stdlib", "-no-reflect", "-classpath", rt_cp, "-d", str(out_jar)],
                cp=cp,
                main_class="org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
                timeout=60,
            )
            compile_ms = (time.perf_counter() - t0) * 1000
            if cres.returncode != 0:
                return {"ok": False, "stage": "compile", "compiler": "kotlinc", "stderr": cres.stderr + cres.stdout}
            bin_path = out_jar
            t1 = time.perf_counter()
            rres = run_java_tool("", [], cp=f"{out_jar}:{rt_cp}", main_class="MainKt", timeout=20)
            run_ms = (time.perf_counter() - t1) * 1000
        else:
            return {"ok": False, "error": f"Unsupported language: {lang}"}

        asm_preview = ""
        if bin_path and bin_path.exists() and bin_path.suffix not in {".jar", ".class", ".wasm"}:
            objd = run_tool("llvm-objdump", ["-d", "--no-show-raw-insn", str(bin_path)], timeout=10)
            asm_preview = "\n".join(objd.stdout.splitlines()[:80])

        return {
            "ok": rres.returncode == 0,
            "language": lang,
            "exitCode": rres.returncode,
            "stdout": rres.stdout,
            "stderr": rres.stderr,
            "compileMs": round(compile_ms, 2),
            "runMs": round(run_ms, 2),
            "binaryPath": str(bin_path) if bin_path and not cleanup else "",
            "asmPreview": asm_preview,
        }
    finally:
        if cleanup:
            shutil.rmtree(work, ignore_errors=True)


def toolchain_inventory() -> dict[str, Any]:
    tools = [
        "clang-21", "clang++", "clangd", "rustc", "cargo", "rust-analyzer",
        "go", "gopls", "zig", "zls", "tcc", "nasm", "yasm", "lua5.4", "luajit",
        "lua-language-server", "cmake", "ninja", "wat2wasm", "wasm2wat",
        "wasm2c", "wasm2js", "wasm-opt", "wasmtime", "r2", "rizin", "cstool",
        "gdb", "lldb", "objdump", "readelf", "llvm-objdump", "llvm-readelf",
        "patchelf", "upx", "yara", "binwalk", "jadx", "apktool", "procyon-decompiler",
        "ffmpeg", "ffprobe", "jq", "yq", "protoc", "exiftool", "sqlite3",
        "qemu-x86_64", "qemu-i386", "qemu-riscv64", "qemu-arm", "qemu-aarch64",
        "proot", "adb", "llama-cli", "ollama",
    ]
    available = {t: str(resolve_tool(t)) for t in tools if resolve_tool(t)}
    return {
        "pcInstalled": (PC_ROOT / "toolchain_manifest.json").exists(),
        "count": len(available),
        "tools": available,
        "missing": [t for t in tools if t not in available],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="IDA Reverse Engineering, Polyglot Compiler & Decoder Engine")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inventory")

    p_run = sub.add_parser("run")
    p_run.add_argument("target")
    p_run.add_argument("args", nargs="*")

    p_an = sub.add_parser("analyze")
    p_an.add_argument("target")

    p_dis = sub.add_parser("disasm")
    p_dis.add_argument("target")
    p_dis.add_argument("--func", default="entry0")
    p_dis.add_argument("--count", type=int, default=120)

    p_dec = sub.add_parser("decompile")
    p_dec.add_argument("target")
    p_dec.add_argument("--func", default="entry0")

    p_cfg = sub.add_parser("cfg")
    p_cfg.add_argument("target")
    p_cfg.add_argument("--func", default="main")

    p_hex = sub.add_parser("hex")
    p_hex.add_argument("target")
    p_hex.add_argument("--offset", type=int, default=0)
    p_hex.add_argument("--length", type=int, default=512)

    p_scan = sub.add_parser("scan")
    p_scan.add_argument("target")
    p_scan.add_argument("--yara", default="")

    p_dec_p = sub.add_parser("decode")
    p_dec_p.add_argument("mode")
    p_dec_p.add_argument("data")
    p_dec_p.add_argument("--fmt", default="auto")
    p_dec_p.add_argument("--key", default="")

    p_asm_d = sub.add_parser("asm-disasm")
    p_asm_d.add_argument("arch")
    p_asm_d.add_argument("hex_bytes")

    p_asm_a = sub.add_parser("asm-build")
    p_asm_a.add_argument("arch")
    p_asm_a.add_argument("asm_text")

    p_emu = sub.add_parser("emulate")
    p_emu.add_argument("arch")
    p_emu.add_argument("code_hex")
    p_emu.add_argument("--regs", default="{}")
    p_emu.add_argument("--steps", type=int, default=64)

    p_comp = sub.add_parser("compile-run")
    p_comp.add_argument("language")
    p_comp.add_argument("code_or_file")
    p_comp.add_argument("--stdin", default="")
    p_comp.add_argument("--keep-dir", default="")

    args = parser.parse_args()
    if args.cmd == "inventory":
        out = toolchain_inventory()
    elif args.cmd == "run":
        out = run_any_binary(args.target, args.args)
    elif args.cmd == "analyze":
        out = analyze_binary(args.target)
    elif args.cmd == "disasm":
        out = disassemble_function(args.target, args.func, args.count)
    elif args.cmd == "decompile":
        out = decompile_function(args.target, args.func)
    elif args.cmd == "cfg":
        out = get_cfg(args.target, args.func)
    elif args.cmd == "hex":
        out = hex_dump(args.target, args.offset, args.length)
    elif args.cmd == "scan":
        out = scan_signatures(args.target, args.yara)
    elif args.cmd == "decode":
        out = decode_payload(args.mode, args.data, args.fmt, args.key)
    elif args.cmd == "asm-disasm":
        out = disasm_bytes(args.arch, args.hex_bytes)
    elif args.cmd == "asm-build":
        out = assemble_code(args.arch, args.asm_text)
    elif args.cmd == "emulate":
        out = emulate_unicorn(args.arch, args.code_hex, json.loads(args.regs), args.steps)
    elif args.cmd == "compile-run":
        p = Path(args.code_or_file)
        code = p.read_text(encoding="utf-8") if p.is_file() else args.code_or_file
        out = compile_and_run(args.language, code, args.stdin, Path(args.keep_dir) if args.keep_dir else None)
    else:
        out = {"ok": False, "error": "Unknown command"}
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
