#!/usr/bin/env python3
"""Wire Android 15 SELinux-safe tcbin trampolines, toolchain-exec.tsv entries, and pc-run/re-studio wrappers.

Ensures EVERY compiler, language runtime, decoder, emulator, and IDA-class RE binary
works directly by name in VS Code terminals, VS Code extensions/LSPs, and Antigravity run_command.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

PC_ROOT = Path("/data/data/com.vscodroid/pc")
PC_USR = PC_ROOT / "usr"
PC_BIN = PC_USR / "bin"
PC_LIB = PC_USR / "lib"
VSCODROID_USR = Path("/data/user/0/com.vscodroid/files/usr")
VSCODROID_BIN = VSCODROID_USR / "bin"
VSCODROID_LIB = VSCODROID_USR / "lib"
TCBIN_DIR = VSCODROID_USR / "libexec" / "tcbin"
PCBIN_DIR = VSCODROID_USR / "libexec" / "pcbin"
EXEC_TABLE = Path("/data/user/0/com.vscodroid/files/home/.vscodroid/toolchain-exec.tsv")
PC_EXEC_TABLE = Path("/data/user/0/com.vscodroid/files/home/.vscodroid/pc-exec.tsv")
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
PC_EXEC_SH = PC_BIN / "pc-exec.sh"
PC_GO_SH = PC_BIN / "pc-go-wrapper.sh"
PC_ZIG_SH = PC_BIN / "pc-zig-wrapper.sh"
PC_ELF_RUN_SRC = PC_USR / "src" / "pc_elf_run.c"
PC_ELF_RUN_BIN = PC_BIN / "pc-elf-run"
PC_LINKER_SH = PC_BIN / "pc-clang-linker.sh"
PC_RUN_SH = PC_BIN / "pc-run.sh"
RE_STUDIO_SH = PC_BIN / "re-studio.sh"
KOTLINC_SH = PC_BIN / "kotlinc.sh"
LINUX_SH = PC_BIN / "linux-sh.sh"
Q_LAB_SH = PC_BIN / "q-lab.sh"
PC_PY_SH = PC_BIN / "pc-python.sh"
PC_ADB_SH = PC_BIN / "pc-adb-wrapper.sh"
PHONE_CTL_SH = PC_BIN / "phone-ctl.sh"
WS_BRIDGE_SH = PC_BIN / "ws-bridge.sh"
UBUNTU_SH = PC_BIN / "ubuntu-sh.sh"
KALI_SH = PC_BIN / "kali-sh.sh"
UBUNTU_GUI_SH = PC_BIN / "ubuntu-gui-ctl.sh"
RF_ANALYZE_SH = PC_BIN / "rf-analyze.sh"
RF_SENTINEL_SH = PC_BIN / "rf-sentinel.sh"
DFIR_STUDIO_SH = PC_BIN / "dfir-studio.sh"

VSCODROID_EXEC_TOOLS = [
    "clang", "clang++", "clang-21", "cc", "c++", "gcc", "g++",
    "ld", "ld.lld", "lld", "llvm-ar", "llvm-nm", "llvm-objcopy",
    "llvm-objdump", "llvm-ranlib", "llvm-readelf", "llvm-size", "llvm-strip",
    "ar", "ranlib", "nm", "strip", "objcopy", "size",
]

PC_EXEC_TOOLS = [
    # Compilers & Languages
    "rustc", "cargo", "rustdoc", "rust-analyzer",
    "go", "gofmt", "gopls",
    "zig", "zls",
    "tcc", "nasm", "yasm",
    "lua5.4", "luac5.4", "luajit", "lua-language-server",
    "cmake", "ctest", "ninja", "pkg-config",
    # WebAssembly
    "wat2wasm", "wasm2wat", "wasm2c", "wasm2js", "wasm-objdump", "wasm-strip", "wasm-validate",
    "wasm-opt", "wasm-dis", "wasm-as", "wasm-interp", "wasmtime", "pc-elf-run",
    # IDA-Class Reverse Engineering, Debuggers & Binary Utilities
    "r2", "radare2", "rabin2", "rasm2", "rahash2", "radiff2", "rafind2", "rax2", "ragg2",
    "rizin", "rz-bin", "rz-asm", "rz-diff", "rz-find", "rz-hash", "rz-ax",
    "cstool", "gdb", "gdbserver", "lldb", "lldb-dap", "codelldb", "codelldb-launch",
    "objdump", "readelf", "strings", "c++filt", "addr2line", "as",
    "patchelf", "eu-readelf", "eu-nm", "eu-strings", "upx", "yara", "binwalk", "xxd",
    # Android / JVM Decompilers
    "jadx", "apktool", "procyon-decompiler", "d2j-dex2jar",
    # Decoders & Media
    "ffmpeg", "ffprobe", "jq", "yq", "protoc", "exiftool", "sqlite3",
    # Cross-Arch QEMU User Emulators
    "qemu-x86_64", "qemu-i386", "qemu-riscv64", "qemu-arm", "qemu-aarch64",
    # Linux FHS (proot), Authorized Android ADB, Local Vulkan AI/ML
    "proot", "proot-distro", "adb", "fastboot",
    "llama-cli", "llama-server", "ollama",
    # GitHub CLI (Termux Android build; Linux build dies on seccomp faccessat2)
    "gh",
]

EXTRA_WRAPPERS = {
    "pc-run": PC_RUN_SH,
    "re-studio": RE_STUDIO_SH,
    "kotlinc": KOTLINC_SH,
    "linux-sh": LINUX_SH,
    "q-lab": Q_LAB_SH,
    "pc-python": PC_PY_SH,
    "phone-ctl": PHONE_CTL_SH,
    "ws-bridge": WS_BRIDGE_SH,
    "ubuntu-sh": UBUNTU_SH,
    "kali-sh": KALI_SH,
    "ubuntu-gui-ctl": UBUNTU_GUI_SH,
    "rf-analyze": RF_ANALYZE_SH,
    "rf-sentinel": RF_SENTINEL_SH,
    "dfir-studio": DFIR_STUDIO_SH,
    "procyon": PC_BIN / "procyon-decompiler",
}


def find_trampoline() -> Path:
    for cand in (TCBIN_DIR / "clangd", TCBIN_DIR / "java"):
        if cand.is_symlink():
            target = Path(os.path.realpath(cand))
            if target.exists():
                return target
    found = shutil.which("libexec-trampoline.so")
    if found:
        return Path(found)
    for p in Path("/data/app").glob("**/com.vscodroid*/lib/arm64/libexec-trampoline.so"):
        return p
    raise RuntimeError("Could not locate VSCodroid libexec-trampoline.so")


PC_ELF_RUN_C = r'''#define _GNU_SOURCE
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

extern char **environ;

static uintptr_t pg_down(uintptr_t v, uintptr_t pg) { return v & ~(pg - 1); }
static uintptr_t pg_up(uintptr_t v, uintptr_t pg) { return (v + pg - 1) & ~(pg - 1); }

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: pc-elf-run <elf64-aarch64> [args...]\n");
        return 2;
    }
    const char *path = argv[1];
    int fd = open(path, O_RDONLY);
    if (fd < 0) { perror("pc-elf-run open"); return 127; }

    Elf64_Ehdr eh;
    if (pread(fd, &eh, sizeof(eh), 0) != sizeof(eh) || memcmp(eh.e_ident, ELFMAG, SELFMAG) != 0) {
        fprintf(stderr, "pc-elf-run: not ELF64: %s\n", path);
        close(fd);
        return 126;
    }
    Elf64_Phdr *ph = calloc(eh.e_phnum, eh.e_phentsize);
    if (!ph || pread(fd, ph, (size_t)eh.e_phnum * eh.e_phentsize, (off_t)eh.e_phoff) < 0) {
        perror("pc-elf-run pread ph");
        close(fd);
        return 126;
    }

    uintptr_t pg = (uintptr_t)sysconf(_SC_PAGESIZE);
    if (pg < 4096) pg = 4096;

    uintptr_t min_va = UINTPTR_MAX, max_va = 0;
    for (int i = 0; i < eh.e_phnum; i++) {
        if (ph[i].p_type != PT_LOAD) continue;
        if (ph[i].p_vaddr < min_va) min_va = ph[i].p_vaddr;
        if (ph[i].p_vaddr + ph[i].p_memsz > max_va) max_va = ph[i].p_vaddr + ph[i].p_memsz;
    }

    uintptr_t bias = 0;
    if (eh.e_type == ET_DYN) {
        uintptr_t span = pg_up(max_va - pg_down(min_va, pg), pg);
        void *resv = mmap(NULL, span, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (resv == MAP_FAILED) { perror("mmap reserve"); close(fd); return 126; }
        munmap(resv, span);
        bias = (uintptr_t)resv - pg_down(min_va, pg);
    }

    uintptr_t phdr_addr = 0;
    const Elf64_Dyn *dyn = NULL;
    for (int i = 0; i < eh.e_phnum; i++) {
        if (ph[i].p_type == PT_DYNAMIC) dyn = (const Elf64_Dyn *)(bias + ph[i].p_vaddr);
        if (ph[i].p_type != PT_LOAD) continue;
        uintptr_t seg_start = pg_down(bias + ph[i].p_vaddr, pg);
        uintptr_t file_end = bias + ph[i].p_vaddr + ph[i].p_filesz;
        uintptr_t mem_end = pg_up(bias + ph[i].p_vaddr + ph[i].p_memsz, pg);
        uintptr_t map_end = pg_up(file_end, pg);
        off_t off_start = (off_t)pg_down(ph[i].p_offset, pg);

        if (ph[i].p_offset == 0) phdr_addr = bias + ph[i].p_vaddr + eh.e_phoff;

        int prot = 0;
        if (ph[i].p_flags & PF_R) prot |= PROT_READ;
        if (ph[i].p_flags & PF_X) prot |= PROT_EXEC;

        if (!(ph[i].p_flags & PF_W)) {
            if (ph[i].p_filesz > 0) {
                void *m = mmap((void *)seg_start, map_end - seg_start, prot, MAP_PRIVATE | MAP_FIXED, fd, off_start);
                if (m == MAP_FAILED) { perror("mmap RO/RX"); close(fd); return 126; }
            }
            if (mem_end > map_end) {
                void *z = mmap((void *)map_end, mem_end - map_end, PROT_READ, MAP_PRIVATE | MAP_FIXED | MAP_ANONYMOUS, -1, 0);
                if (z == MAP_FAILED) { perror("mmap RO tail"); close(fd); return 126; }
            }
        } else {
            void *m = mmap((void *)seg_start, mem_end - seg_start, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_FIXED | MAP_ANONYMOUS, -1, 0);
            if (m == MAP_FAILED) { perror("mmap RW"); close(fd); return 126; }
            if (ph[i].p_filesz > 0) {
                size_t rem = ph[i].p_filesz, done = 0;
                while (rem > 0) {
                    ssize_t n = pread(fd, (void *)(bias + ph[i].p_vaddr + done), rem, (off_t)(ph[i].p_offset + done));
                    if (n <= 0) break;
                    done += (size_t)n; rem -= (size_t)n;
                }
            }
        }
    }
    if (!phdr_addr) phdr_addr = bias + min_va + eh.e_phoff;

    if (eh.e_type == ET_DYN && dyn) {
        uintptr_t rela_addr = 0, relasz = 0;
        for (const Elf64_Dyn *d = dyn; d->d_tag != DT_NULL; d++) {
            if (d->d_tag == DT_RELA) rela_addr = bias + d->d_un.d_ptr;
            else if (d->d_tag == DT_RELASZ) relasz = d->d_un.d_val;
            else if (d->d_tag == DT_NEEDED) {
                fprintf(stderr, "pc-elf-run: ELF has DT_NEEDED; run via /system/bin/linker64\n");
                close(fd);
                return 125;
            }
        }
        if (rela_addr && relasz) {
            const Elf64_Rela *rela = (const Elf64_Rela *)rela_addr;
            size_t count = relasz / sizeof(Elf64_Rela);
            for (size_t i = 0; i < count; i++) {
                if (ELF64_R_TYPE(rela[i].r_info) == R_AARCH64_RELATIVE) {
                    *(uint64_t *)(bias + rela[i].r_offset) = (uint64_t)(bias + rela[i].r_addend);
                }
            }
        }
    }
    close(fd);

    int envc = 0;
    while (environ && environ[envc]) envc++;
    int t_argc = argc - 1;
    size_t stk_sz = 8 * 1024 * 1024;
    uint8_t *stk = mmap(NULL, stk_sz, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (stk == MAP_FAILED) { perror("mmap stack"); return 126; }
    uint64_t *sp = (uint64_t *)(stk + stk_sz - 256);
    uint8_t *rnd = (uint8_t *)sp + 64;
    for (int i = 0; i < 16; i++) rnd[i] = (uint8_t)(i * 17 + 42);

    uint64_t auxv[] = {
        AT_PHDR, phdr_addr,
        AT_PHENT, eh.e_phentsize,
        AT_PHNUM, eh.e_phnum,
        AT_PAGESZ, pg,
        AT_BASE, 0,
        AT_FLAGS, 0,
        AT_ENTRY, bias + eh.e_entry,
        AT_UID, (uint64_t)getuid(),
        AT_EUID, (uint64_t)geteuid(),
        AT_GID, (uint64_t)getgid(),
        AT_EGID, (uint64_t)getegid(),
        AT_RANDOM, (uint64_t)rnd,
        AT_EXECFN, (uint64_t)path,
        AT_NULL, 0
    };
    size_t aux_q = sizeof(auxv) / sizeof(uint64_t);
    sp -= (1 + (size_t)t_argc + 1 + (size_t)envc + 1 + aux_q);
    sp = (uint64_t *)((uintptr_t)sp & ~15ULL);

    size_t idx = 0;
    sp[idx++] = (uint64_t)t_argc;
    for (int i = 0; i < t_argc; i++) sp[idx++] = (uint64_t)argv[i + 1];
    sp[idx++] = 0;
    for (int i = 0; i < envc; i++) sp[idx++] = (uint64_t)environ[i];
    sp[idx++] = 0;
    memcpy(&sp[idx], auxv, sizeof(auxv));

    uintptr_t entry = bias + eh.e_entry;
    __asm__ volatile("mov sp, %0\nmov x0, #0\nmov x1, #0\nmov x2, #0\nbr %1\n" :: "r"(sp), "r"(entry) : "x0","x1","x2","memory");
    return 126;
}
'''


def ensure_pc_elf_run() -> Path:
    if PC_ELF_RUN_BIN.exists() and PC_ELF_RUN_SRC.exists() and PC_ELF_RUN_SRC.read_text(encoding="utf-8", errors="replace") == PC_ELF_RUN_C:
        return PC_ELF_RUN_BIN
    PC_ELF_RUN_SRC.parent.mkdir(parents=True, exist_ok=True)
    PC_BIN.mkdir(parents=True, exist_ok=True)
    PC_ELF_RUN_SRC.write_text(PC_ELF_RUN_C, encoding="utf-8")
    env = dict(os.environ)
    env["TERMUX__PREFIX"] = str(VSCODROID_USR)
    env["LD_LIBRARY_PATH"] = f"{VSCODROID_LIB}:{PC_LIB}"
    if (VSCODROID_LIB / "libtermux-exec.so").exists():
        env["LD_PRELOAD"] = str(VSCODROID_LIB / "libtermux-exec.so")
    env["TERMUX_EXEC__PROC_SELF_EXE"] = str(VSCODROID_BIN / "clang-21")
    res = subprocess.run(
        ["/system/bin/linker64", str(VSCODROID_BIN / "clang-21"), "-O2", str(PC_ELF_RUN_SRC), "-o", str(PC_ELF_RUN_BIN)],
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    os.chmod(PC_ELF_RUN_BIN, 0o755)
    return PC_ELF_RUN_BIN


def write_helper_scripts() -> None:
    ensure_pc_elf_run()
    PC_BIN.mkdir(parents=True, exist_ok=True)
    # 1. Universal SELinux-safe binary/script launcher for both PC & VSCodroid usr tools
    PC_EXEC_SH.write_text(
        r'''#!/system/bin/sh
TARGET="$1"
shift
if [ -z "$TARGET" ]; then
    echo "pc-exec: missing target" >&2
    exit 127
fi
# Canonicalize symlinks via /system/bin/realpath before mutating PATH
REAL=$(/system/bin/realpath "$TARGET" 2>/dev/null || printf '%s' "$TARGET")
export HOME="${HOME:-/data/user/0/com.vscodroid/files/home}"
export TMPDIR="${TMPDIR:-/data/user/0/com.vscodroid/cache/tmp}"
/system/bin/mkdir -p "$TMPDIR" "$HOME/.cache/zig" "$HOME/.cache/go-build" "$HOME/go" "$HOME/.cargo" "$HOME/.rustup" 2>/dev/null
export GOROOT="/data/data/com.vscodroid/pc/usr/lib/go"
export GOPATH="${GOPATH:-$HOME/go}"
export GOCACHE="${GOCACHE:-$HOME/.cache/go-build}"
export GOMODCACHE="${GOMODCACHE:-$HOME/go/pkg/mod}"
export CGO_ENABLED="${CGO_ENABLED:-0}"
export CARGO_HOME="${CARGO_HOME:-$HOME/.cargo}"
export RUSTUP_HOME="${RUSTUP_HOME:-$HOME/.rustup}"
export ZIG_GLOBAL_CACHE_DIR="${ZIG_GLOBAL_CACHE_DIR:-$HOME/.cache/zig}"
export ZIG_LOCAL_CACHE_DIR="${ZIG_LOCAL_CACHE_DIR:-$HOME/.cache/zig}"
export JAVA_HOME="/data/user/0/com.vscodroid/files/usr/lib/jvm/java-25-openjdk"
export SSL_CERT_FILE="/data/data/com.vscodroid/pc/usr/etc/tls/cert.pem"
export CC="/data/user/0/com.vscodroid/files/usr/libexec/pcbin/clang-21"
export CXX="/data/user/0/com.vscodroid/files/usr/libexec/pcbin/clang++"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="/data/data/com.vscodroid/pc/usr/bin/pc-clang-linker.sh"
export LD_LIBRARY_PATH="/data/data/com.vscodroid/pc/usr/lib:/data/user/0/com.vscodroid/files/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="/data/user/0/com.vscodroid/files/usr/libexec/pcbin:/data/user/0/com.vscodroid/files/usr/libexec/tcbin:/data/data/com.vscodroid/pc/usr/bin:/data/user/0/com.vscodroid/files/usr/bin:/data/user/0/com.vscodroid/files/usr/lib/jvm/java-25-openjdk/bin:/system/bin"
export VSCODROID_PROC_SELF_EXE="$REAL"
export TERMUX_EXEC__PROC_SELF_EXE="$REAL"

PRELOAD=""
[ -f "/data/data/com.vscodroid/pc/usr/lib/libvscodroid-procself.so" ] && PRELOAD="/data/data/com.vscodroid/pc/usr/lib/libvscodroid-procself.so"
[ -f "/data/user/0/com.vscodroid/files/usr/lib/libtermux-exec.so" ] && PRELOAD="${PRELOAD:+$PRELOAD:}/data/user/0/com.vscodroid/files/usr/lib/libtermux-exec.so"
[ -n "$PRELOAD" ] && export LD_PRELOAD="$PRELOAD"

case "$REAL" in
    /data/user/0/com.vscodroid/files/usr/*)
        export TERMUX__PREFIX="/data/user/0/com.vscodroid/files/usr"
        ;;
    *)
        export TERMUX__PREFIX="/data/data/com.vscodroid/pc/usr"
        ;;
esac

case "$REAL" in
    /data/data/com.vscodroid/pc/usr/lib/zig/zig|/data/data/com.vscodroid/pc/usr/bin/zls|/data/data/com.vscodroid/pc/usr/lib/go/bin/*|/data/data/com.vscodroid/pc/usr/lib/go/pkg/tool/*)
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/pc-elf-run "$REAL" "$@"
        ;;
esac

# Inspect magic bytes to handle ELF vs script wrappers cleanly
MAGIC=$(/system/bin/dd if="$REAL" bs=4 count=1 2>/dev/null | /system/bin/od -An -tx1 | /system/bin/tr -d ' \n')
if [ "$MAGIC" = "7f454c46" ]; then
    exec /system/bin/linker64 "$REAL" "$@"
fi
SHEBANG=$(/system/bin/head -n 1 "$REAL" 2>/dev/null)
case "$SHEBANG" in
    *python*)
        if [ -f "/data/data/com.vscodroid/pc/usr/bin/python3" ]; then
            exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/python3 "$REAL" "$@"
        fi
        exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python "$REAL" "$@"
        ;;
    *node*)
        exec /system/bin/linker64 /data/user/0/com.vscodroid/files/usr/bin/node "$REAL" "$@"
        ;;
    *perl*)
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/perl "$REAL" "$@"
        ;;
    *bash*)
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/bash "$REAL" "$@"
        ;;
    *sh*)
        exec /system/bin/sh "$REAL" "$@"
        ;;
    *)
        exec /system/bin/sh "$REAL" "$@"
        ;;
esac
''',
        encoding="utf-8",
    )
    os.chmod(PC_EXEC_SH, 0o755)

    PC_LINKER_SH.write_text(
        r'''#!/system/bin/sh
export TERMUX__PREFIX="/data/user/0/com.vscodroid/files/usr"
export LD_LIBRARY_PATH="/data/user/0/com.vscodroid/files/usr/lib:/data/data/com.vscodroid/pc/usr/lib"
export LD_PRELOAD="/data/user/0/com.vscodroid/files/usr/lib/libtermux-exec.so"
export TERMUX_EXEC__PROC_SELF_EXE="/data/user/0/com.vscodroid/files/usr/bin/clang-21"
exec /system/bin/linker64 /data/user/0/com.vscodroid/files/usr/bin/clang-21 "$@"
''',
        encoding="utf-8",
    )
    os.chmod(PC_LINKER_SH, 0o755)

    PC_RUN_SH.write_text(
        r'''#!/system/bin/sh
if [ -z "$1" ]; then
    echo "Usage: pc-run <elf|wasm|jar|lua|py|js|ts> [args...]" >&2
    exit 2
fi
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/re_engine.py run "$@"
''',
        encoding="utf-8",
    )
    os.chmod(PC_RUN_SH, 0o755)

    RE_STUDIO_SH.write_text(
        r'''#!/system/bin/sh
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/re_engine.py "$@"
''',
        encoding="utf-8",
    )
    os.chmod(RE_STUDIO_SH, 0o755)

    KOTLINC_SH.write_text(
        r'''#!/system/bin/sh
KD="/data/user/0/com.vscodroid/files/projects/.android_toolchain/kotlin"
CP="$KD/kotlin-compiler-embeddable.jar:$KD/kotlin-stdlib.jar:$KD/kotlin-reflect.jar:$KD/kotlinx-coroutines-core.jar:$KD/annotations.jar"
exec /system/bin/linker64 /data/user/0/com.vscodroid/files/usr/lib/jvm/java-25-openjdk/bin/java -XX:UseSVE=0 -cp "$CP" org.jetbrains.kotlin.cli.jvm.K2JVMCompiler "$@"
''',
        encoding="utf-8",
    )
    os.chmod(KOTLINC_SH, 0o755)

    LINUX_SH.write_text(
        r'''#!/system/bin/sh
if [ "$1" = "-c" ]; then
    shift
    exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/proot_linux.py exec "$1"
elif [ $# -gt 0 ]; then
    exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/proot_linux.py exec "$*"
else
    exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/proot_linux.py shell
fi
''',
        encoding="utf-8",
    )
    os.chmod(LINUX_SH, 0o755)

    Q_LAB_SH.write_text(
        r'''#!/system/bin/sh
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/quantum_ml_lab.py "$@"
''',
        encoding="utf-8",
    )
    os.chmod(Q_LAB_SH, 0o755)

    PC_PY_SH.write_text(
        r'''#!/system/bin/sh
export PYTHONHOME="/data/data/com.vscodroid/pc/usr"
export PYTHONPATH="/data/data/com.vscodroid/pc/usr/lib/python3.14/site-packages:/data/user/0/com.vscodroid/files/projects/.venv/lib/python3.14/site-packages${PYTHONPATH:+:$PYTHONPATH}"
exec /data/data/com.vscodroid/pc/usr/bin/pc-exec.sh /data/data/com.vscodroid/pc/usr/bin/python3 "$@"
''',
        encoding="utf-8",
    )
    os.chmod(PC_PY_SH, 0o755)

    PC_ADB_SH.write_text(
        r'''#!/system/bin/sh
ADB_BIN="/data/data/com.vscodroid/pc/usr/bin/adb"
BASH_BIN="/data/data/com.vscodroid/pc/usr/bin/bash"
TMUX_BIN="/data/user/0/com.vscodroid/files/usr/bin/tmux"
export HOME="${HOME:-/data/user/0/com.vscodroid/files/home}"
export TMPDIR="${TMPDIR:-/data/user/0/com.vscodroid/cache/tmp}"
export TMUX_TMPDIR="$TMPDIR"
export LD_LIBRARY_PATH="/data/data/com.vscodroid/pc/usr/lib:/data/user/0/com.vscodroid/files/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
/system/bin/mkdir -p "$TMPDIR" "$HOME/.android" 2>/dev/null

adb_port_open() {
    /system/bin/linker64 "$BASH_BIN" -c 'exec 3<>/dev/tcp/127.0.0.1/5037' >/dev/null 2>&1
}

if [ "$1" = "--version" ] || [ "$1" = "version" ] || [ "$1" = "--help" ] || [ "$1" = "help" ] || [ "$1" = "server" ] || [ "$1" = "nodaemon" ]; then
    exec /system/bin/linker64 "$ADB_BIN" "$@"
fi

if [ "$1" = "kill-server" ]; then
    "$TMUX_BIN" kill-session -t adb_srv >/dev/null 2>&1 || true
    /system/bin/linker64 "$ADB_BIN" kill-server >/dev/null 2>&1 || true
    exit 0
fi

if ! adb_port_open; then
    "$TMUX_BIN" kill-session -t adb_srv >/dev/null 2>&1 || true
    "$TMUX_BIN" new-session -d -s adb_srv "/system/bin/linker64 $ADB_BIN -P 5037 server nodaemon >\"$TMPDIR/adb-server.log\" 2>&1"
    i=0
    while [ "$i" -lt 25 ]; do
        if adb_port_open; then
            break
        fi
        /system/bin/sleep 0.1
        i=$((i + 1))
    done
fi

if [ "$1" = "start-server" ]; then
    if adb_port_open; then
        exit 0
    fi
    echo "adb: failed to start nodaemon server (see $TMPDIR/adb-server.log)" >&2
    exit 1
fi

exec /system/bin/linker64 "$ADB_BIN" "$@"
''',
        encoding="utf-8",
    )
    os.chmod(PC_ADB_SH, 0o755)

    PHONE_CTL_SH.write_text(
        r'''#!/system/bin/sh
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/android_ctl.py "$@"
''',
        encoding="utf-8",
    )
    os.chmod(PHONE_CTL_SH, 0o755)

    WS_BRIDGE_SH.write_text(
        r'''#!/system/bin/sh
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/workstation_bridge.py "$@"
''',
        encoding="utf-8",
    )
    os.chmod(WS_BRIDGE_SH, 0o755)

    for wrapper_path, distro_name in ((UBUNTU_SH, "ubuntu"), (KALI_SH, "kali")):
        wrapper_path.write_text(
            f'''#!/system/bin/sh
if [ "$1" = "-c" ] && [ $# -ge 2 ]; then
    shift
    exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/proot_linux.py exec --distro {distro_name} "$1"
elif [ $# -gt 0 ]; then
    exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/proot_linux.py exec --distro {distro_name} "$*"
else
    exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ida-workbench/proot_linux.py shell --distro {distro_name}
fi
''',
            encoding="utf-8",
        )
        os.chmod(wrapper_path, 0o755)

    UBUNTU_GUI_SH.write_text(
        r'''#!/system/bin/sh
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/ubuntu_gui.py "$@"
''',
        encoding="utf-8",
    )
    os.chmod(UBUNTU_GUI_SH, 0o755)

    RF_ANALYZE_SH.write_text(
        r'''#!/system/bin/sh
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python /data/user/0/com.vscodroid/files/projects/tools/rf_analyzer.py "$@"
''',
        encoding="utf-8",
    )
    os.chmod(RF_ANALYZE_SH, 0o755)

    RF_SENTINEL_SH.write_text(
        r'''#!/system/bin/sh
export PYTHONPATH="/data/user/0/com.vscodroid/files/projects/rf-sentinel-5g${PYTHONPATH:+:$PYTHONPATH}"
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python -m rf_sentinel.cli "$@"
''',
        encoding="utf-8",
    )
    os.chmod(RF_SENTINEL_SH, 0o755)

    DFIR_STUDIO_SH.write_text(
        r'''#!/system/bin/sh
export PYTHONPATH="/data/user/0/com.vscodroid/files/projects${PYTHONPATH:+:$PYTHONPATH}"
exec /data/user/0/com.vscodroid/files/projects/.venv/bin/python -m dfir_studio.cli "$@"
''',
        encoding="utf-8",
    )
    os.chmod(DFIR_STUDIO_SH, 0o755)

    PC_GO_SH.write_text(
        r'''#!/system/bin/sh
export HOME="${HOME:-/data/user/0/com.vscodroid/files/home}"
export GOROOT="/data/data/com.vscodroid/pc/usr/lib/go"
export GOPATH="${GOPATH:-$HOME/go}"
export GOCACHE="${GOCACHE:-$HOME/.cache/go-build}"
export GOMODCACHE="${GOMODCACHE:-$HOME/go/pkg/mod}"
export CGO_ENABLED="${CGO_ENABLED:-0}"
export SSL_CERT_FILE="/data/data/com.vscodroid/pc/usr/etc/tls/cert.pem"
TOOLEXEC="/data/user/0/com.vscodroid/files/usr/libexec/pcbin/pc-elf-run"
[ -e "$TOOLEXEC" ] || TOOLEXEC="/data/user/0/com.vscodroid/files/usr/libexec/tcbin/pc-elf-run"
case "$1" in
    build|test|install|get|generate)
        SUB="$1"
        shift
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/pc-elf-run "$GOROOT/bin/go" "$SUB" -toolexec="$TOOLEXEC" "$@"
        ;;
    run)
        shift
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/pc-elf-run "$GOROOT/bin/go" run -toolexec="$TOOLEXEC" -exec="$TOOLEXEC" "$@"
        ;;
    *)
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/pc-elf-run "$GOROOT/bin/go" "$@"
        ;;
esac
''',
        encoding="utf-8",
    )
    os.chmod(PC_GO_SH, 0o755)

    PC_ZIG_SH.write_text(
        r'''#!/system/bin/sh
export HOME="${HOME:-/data/user/0/com.vscodroid/files/home}"
export ZIG_GLOBAL_CACHE_DIR="${ZIG_GLOBAL_CACHE_DIR:-$HOME/.cache/zig}"
export ZIG_LOCAL_CACHE_DIR="${ZIG_LOCAL_CACHE_DIR:-$HOME/.cache/zig}"
/system/bin/mkdir -p "$ZIG_GLOBAL_CACHE_DIR" 2>/dev/null
ZIG_ELF="/data/data/com.vscodroid/pc/usr/lib/zig/zig"
ZIG_LIB="/data/data/com.vscodroid/pc/usr/lib/zig/lib"
case "$1" in
    build-exe|build-obj|build-lib|test|run)
        SUB="$1"
        shift
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/pc-elf-run "$ZIG_ELF" "$SUB" --zig-lib-dir "$ZIG_LIB" "$@"
        ;;
    *)
        exec /system/bin/linker64 /data/data/com.vscodroid/pc/usr/bin/pc-elf-run "$ZIG_ELF" "$@"
        ;;
esac
''',
        encoding="utf-8",
    )
    os.chmod(PC_ZIG_SH, 0o755)


def _sync_dir(target_dir: Path, table_path: Path, desired_rows: dict[str, list[str]], trampoline: Path) -> int:
    target_dir.mkdir(parents=True, exist_ok=True)
    existing_lines: list[str] = []
    if table_path.exists():
        for ln in table_path.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            cmd = ln.split("\t", 1)[0]
            if cmd in desired_rows and cmd != "":
                continue
            existing_lines.append(ln)
    merged = existing_lines + ["\t".join(row) for row in desired_rows.values()]
    tmp = table_path.with_name(f"{table_path.name}.tmp.{os.getpid()}")
    tmp.write_text("\n".join(merged) + "\n", encoding="utf-8")
    tmp.replace(table_path)

    linked = 0
    for cmd in desired_rows:
        link_path = target_dir / cmd
        if link_path.is_symlink() and os.readlink(link_path) == str(trampoline):
            linked += 1
            continue
        if link_path.exists() or link_path.is_symlink():
            link_path.unlink()
        link_path.symlink_to(trampoline)
        linked += 1
    return linked


def sync_trampolines() -> dict[str, int]:
    write_helper_scripts()
    trampoline = find_trampoline()

    desired_rows: dict[str, list[str]] = {}
    for cmd in VSCODROID_EXEC_TOOLS:
        cand = VSCODROID_BIN / cmd
        if cand.exists() or cand.is_symlink():
            desired_rows[cmd] = [cmd, "/system/bin/sh", str(PC_EXEC_SH), str(cand)]

    for cmd in PC_EXEC_TOOLS:
        cand = PC_BIN / cmd
        if cand.exists() or cand.is_symlink():
            desired_rows[cmd] = [cmd, "/system/bin/sh", str(PC_EXEC_SH), str(cand)]
    if (PC_BIN / "lua5.4").exists() or (PC_BIN / "lua5.4").is_symlink():
        desired_rows["lua"] = ["lua", "/system/bin/sh", str(PC_EXEC_SH), str(PC_BIN / "lua5.4")]

    # Override go, zig, and adb with smart native wrappers (adb auto-starts nodaemon server without execl)
    desired_rows["go"] = ["go", "/system/bin/sh", str(PC_GO_SH)]
    desired_rows["zig"] = ["zig", "/system/bin/sh", str(PC_ZIG_SH)]
    desired_rows["adb"] = ["adb", "/system/bin/sh", str(PC_ADB_SH)]

    for cmd, script in EXTRA_WRAPPERS.items():
        if cmd == "procyon":
            desired_rows[cmd] = [cmd, "/system/bin/sh", str(PC_EXEC_SH), str(script)]
        else:
            desired_rows[cmd] = [cmd, "/system/bin/sh", str(script)]

    # Seed pc-exec.tsv with VSCodroid's native toolchain-exec.tsv entries too
    if EXEC_TABLE.exists() and not PC_EXEC_TABLE.exists():
        PC_EXEC_TABLE.write_text(EXEC_TABLE.read_text(encoding="utf-8"), encoding="utf-8")

    tc_linked = _sync_dir(TCBIN_DIR, EXEC_TABLE, desired_rows, trampoline)
    pc_linked = _sync_dir(PCBIN_DIR, PC_EXEC_TABLE, desired_rows, trampoline)

    patched_codelldb = patch_codelldb_extension()
    return {
        "registeredCommands": len(desired_rows),
        "tcbinSymlinks": tc_linked,
        "pcbinSymlinks": pc_linked,
        "codelldbPatched": patched_codelldb,
    }


def patch_codelldb_extension() -> int:
    patched = 0
    ext_root = Path.home() / ".vscodroid" / "extensions"
    for ext_js in ext_root.glob("vadimcn.vscode-lldb-*/extension.js"):
        raw = ext_js.read_text(encoding="utf-8", errors="replace")
        updated = (
            raw.replace("/data/data/com.termux/files/usr/bin/codelldb-launch", str(TCBIN_DIR / "codelldb-launch"))
            .replace("/data/data/com.termux/files/usr/bin/codelldb", str(TCBIN_DIR / "codelldb"))
            .replace("/data/data/com.termux/files", "/data/data/com.vscodroid/pc")
        )
        if updated != raw:
            ext_js.write_text(updated, encoding="utf-8")
            patched += 1
    return patched


def main() -> None:
    res = sync_trampolines()
    print("Synced tcbin trampolines:", res)


if __name__ == "__main__":
    main()
