#!/usr/bin/env python3
"""Standard Linux FHS Namespace (LD_PRELOAD FHS + PRoot + QEMU) & Authorized System Agentic Bridge.

Maps /usr, /bin, /lib, /etc, /tmp, /workspace, /root cleanly inside VSCodroid's
user-space without root and without Android 15 SELinux app_data_file execve denials:
  - Builds libvscodroid-fhs.so (LD_PRELOAD FHS syscall virtualizer + linker64 execve router)
  - Supports proot / qemu-aarch64 for full proot-distro Debian/Ubuntu/Alpine rootfs when present
  - Exposes authorized device automation status (ADB Wireless Debugging + Omni Phone-MCP :8788)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import re_engine  # noqa: E402

PC_ROOT = Path("/data/data/com.vscodroid/pc")
PC_USR = PC_ROOT / "usr"
PC_BIN = PC_USR / "bin"
PC_LIB = PC_USR / "lib"
FHS_SRC = PC_USR / "src" / "vscodroid_fhs_shim.c"
FHS_SO = PC_LIB / "libvscodroid-fhs.so"
WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
HOME = Path(os.environ.get("HOME", "/data/user/0/com.vscodroid/files/home"))
TMP_DIR = Path(os.environ.get("TMPDIR", "/data/user/0/com.vscodroid/cache/tmp"))
DISTRO_ROOT = PC_USR / "var" / "lib" / "proot-distro" / "installed-rootfs"

FHS_SHIM_C = r'''#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

extern char **environ;

static const char *map_fhs(const char *path, char *out, size_t out_sz) {
    if (!path || path[0] != '/') return path;
    struct { const char *virt; const char *real; } rules[] = {
        {"/workspace", "/data/user/0/com.vscodroid/files/projects"},
        {"/root", "/data/user/0/com.vscodroid/files/home"},
        {"/tmp", "/data/user/0/com.vscodroid/cache/tmp"},
        {"/usr", "/data/data/com.vscodroid/pc/usr"},
        {"/bin", "/data/data/com.vscodroid/pc/usr/bin"},
        {"/lib", "/data/data/com.vscodroid/pc/usr/lib"},
        {"/etc/resolv.conf", "/data/data/com.vscodroid/pc/usr/etc/resolv.conf"},
        {"/etc/hosts", "/system/etc/hosts"},
        {"/etc", "/data/data/com.vscodroid/pc/usr/etc"},
        {"/var", "/data/data/com.vscodroid/pc/usr/var"},
        {"/opt", "/data/data/com.vscodroid/pc/usr/opt"},
        {"/dev/shm", "/data/data/com.vscodroid/pc/usr/tmp"},
        {"/data/data/com.termux/files", "/data/data/com.vscodroid/pc"},
    };
    for (size_t i = 0; i < sizeof(rules)/sizeof(rules[0]); i++) {
        size_t vl = strlen(rules[i].virt);
        if (strcmp(path, rules[i].virt) == 0) {
            snprintf(out, out_sz, "%s", rules[i].real);
            return out;
        }
        if (strncmp(path, rules[i].virt, vl) == 0 && path[vl] == '/') {
            snprintf(out, out_sz, "%s%s", rules[i].real, path + vl);
            return out;
        }
    }
    return path;
}

static int is_elf_file(const char *p) {
    int (*r_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
    int fd = r_open ? r_open(p, O_RDONLY) : -1;
    if (fd < 0) return 0;
    unsigned char magic[4] = {0};
    ssize_t n = read(fd, magic, 4);
    close(fd);
    return n == 4 && magic[0] == 0x7f && magic[1] == 'E' && magic[2] == 'L' && magic[3] == 'F';
}

static int needs_linker_trampoline(const char *p) {
    if (!p) return 0;
    if (strncmp(p, "/system/", 8) == 0 || strncmp(p, "/apex/", 6) == 0) return 0;
    return (strncmp(p, "/data/", 6) == 0) && is_elf_file(p);
}

int open(const char *pathname, int flags, ...) {
    static int (*real_fn)(const char *, int, ...) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "open");
    char buf[PATH_MAX];
    const char *p = map_fhs(pathname, buf, sizeof(buf));
    if (flags & O_CREAT) {
        va_list ap; va_start(ap, flags); mode_t m = (mode_t)va_arg(ap, int); va_end(ap);
        return real_fn(p, flags, m);
    }
    return real_fn(p, flags);
}

int open64(const char *pathname, int flags, ...) {
    static int (*real_fn)(const char *, int, ...) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "open64");
    char buf[PATH_MAX];
    const char *p = map_fhs(pathname, buf, sizeof(buf));
    if (flags & O_CREAT) {
        va_list ap; va_start(ap, flags); mode_t m = (mode_t)va_arg(ap, int); va_end(ap);
        return real_fn(p, flags, m);
    }
    return real_fn(p, flags);
}

int openat(int dirfd, const char *pathname, int flags, ...) {
    static int (*real_fn)(int, const char *, int, ...) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "openat");
    char buf[PATH_MAX];
    const char *p = map_fhs(pathname, buf, sizeof(buf));
    if (flags & O_CREAT) {
        va_list ap; va_start(ap, flags); mode_t m = (mode_t)va_arg(ap, int); va_end(ap);
        return real_fn(dirfd, p, flags, m);
    }
    return real_fn(dirfd, p, flags);
}

int openat64(int dirfd, const char *pathname, int flags, ...) {
    static int (*real_fn)(int, const char *, int, ...) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "openat64");
    char buf[PATH_MAX];
    const char *p = map_fhs(pathname, buf, sizeof(buf));
    if (flags & O_CREAT) {
        va_list ap; va_start(ap, flags); mode_t m = (mode_t)va_arg(ap, int); va_end(ap);
        return real_fn(dirfd, p, flags, m);
    }
    return real_fn(dirfd, p, flags);
}

int __open_2(const char *pathname, int flags) {
    return open(pathname, flags);
}

int __openat_2(int dirfd, const char *pathname, int flags) {
    return openat(dirfd, pathname, flags);
}

int fstatat(int dirfd, const char *pathname, struct stat *statbuf, int flags) {
    static int (*real_fn)(int, const char *, struct stat *, int) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "fstatat");
    char buf[PATH_MAX];
    return real_fn(dirfd, map_fhs(pathname, buf, sizeof(buf)), statbuf, flags);
}

int fstatat64(int dirfd, const char *pathname, struct stat64 *statbuf, int flags) {
    static int (*real_fn)(int, const char *, struct stat64 *, int) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "fstatat64");
    char buf[PATH_MAX];
    return real_fn(dirfd, map_fhs(pathname, buf, sizeof(buf)), statbuf, flags);
}

int faccessat(int dirfd, const char *pathname, int mode, int flags) {
    static int (*real_fn)(int, const char *, int, int) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "faccessat");
    char buf[PATH_MAX];
    return real_fn(dirfd, map_fhs(pathname, buf, sizeof(buf)), mode, flags);
}

int access(const char *pathname, int mode) {
    static int (*real_fn)(const char *, int) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "access");
    char buf[PATH_MAX];
    return real_fn(map_fhs(pathname, buf, sizeof(buf)), mode);
}

int stat(const char *pathname, struct stat *statbuf) {
    static int (*real_fn)(const char *, struct stat *) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "stat");
    char buf[PATH_MAX];
    return real_fn(map_fhs(pathname, buf, sizeof(buf)), statbuf);
}

int stat64(const char *pathname, struct stat64 *statbuf) {
    static int (*real_fn)(const char *, struct stat64 *) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "stat64");
    char buf[PATH_MAX];
    return real_fn(map_fhs(pathname, buf, sizeof(buf)), statbuf);
}

int lstat(const char *pathname, struct stat *statbuf) {
    static int (*real_fn)(const char *, struct stat *) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "lstat");
    char buf[PATH_MAX];
    return real_fn(map_fhs(pathname, buf, sizeof(buf)), statbuf);
}

DIR *opendir(const char *name) {
    static DIR *(*real_fn)(const char *) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "opendir");
    char buf[PATH_MAX];
    return real_fn(map_fhs(name, buf, sizeof(buf)));
}

int chdir(const char *path) {
    static int (*real_fn)(const char *) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "chdir");
    char buf[PATH_MAX];
    return real_fn(map_fhs(path, buf, sizeof(buf)));
}

ssize_t readlink(const char *pathname, char *buf_out, size_t bufsiz) {
    static ssize_t (*real_fn)(const char *, char *, size_t) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "readlink");
    char buf[PATH_MAX];
    return real_fn(map_fhs(pathname, buf, sizeof(buf)), buf_out, bufsiz);
}

ssize_t readlinkat(int dirfd, const char *pathname, char *buf_out, size_t bufsiz) {
    static ssize_t (*real_fn)(int, const char *, char *, size_t) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "readlinkat");
    char buf[PATH_MAX];
    return real_fn(dirfd, map_fhs(pathname, buf, sizeof(buf)), buf_out, bufsiz);
}

char *realpath(const char *path, char *resolved_path) {
    static char *(*real_fn)(const char *, char *) = NULL;
    if (!real_fn) real_fn = dlsym(RTLD_NEXT, "realpath");
    char buf[PATH_MAX];
    return real_fn(map_fhs(path, buf, sizeof(buf)), resolved_path);
}

int execve(const char *pathname, char *const argv[], char *const envp[]) {
    static int (*real_execve)(const char *, char *const [], char *const []) = NULL;
    if (!real_execve) real_execve = dlsym(RTLD_NEXT, "execve");
    char buf[PATH_MAX];
    const char *p = map_fhs(pathname, buf, sizeof(buf));
    if (needs_linker_trampoline(p)) {
        int argc = 0;
        while (argv && argv[argc]) argc++;
        char **nargv = calloc((size_t)(argc + 3), sizeof(char *));
        if (nargv) {
            nargv[0] = "/system/bin/linker64";
            nargv[1] = (char *)p;
            for (int i = 1; i < argc; i++) nargv[i + 1] = argv[i];
            nargv[argc + 1] = NULL;
            return real_execve("/system/bin/linker64", nargv, envp);
        }
    }
    return real_execve(p, argv, envp);
}

int execv(const char *pathname, char *const argv[]) {
    return execve(pathname, argv, environ);
}

int execvp(const char *file, char *const argv[]) {
    static int (*real_execvp)(const char *, char *const []) = NULL;
    if (!real_execvp) real_execvp = dlsym(RTLD_NEXT, "execvp");
    if (file && strchr(file, '/')) {
        return execve(file, argv, environ);
    }
    const char *path_env = getenv("PATH");
    if (path_env && file) {
        char *copy = strdup(path_env);
        char *save = NULL;
        for (char *tok = strtok_r(copy, ":", &save); tok; tok = strtok_r(NULL, ":", &save)) {
            char cand[PATH_MAX], mapped[PATH_MAX];
            snprintf(cand, sizeof(cand), "%s/%s", tok, file);
            const char *mp = map_fhs(cand, mapped, sizeof(mapped));
            struct stat st;
            if (stat(mp, &st) == 0 && !S_ISDIR(st.st_mode)) {
                free(copy);
                return execve(mp, argv, environ);
            }
        }
        free(copy);
    }
    return real_execvp(file, argv);
}
'''


def ensure_fhs_shim() -> Path:
    if FHS_SO.exists() and FHS_SRC.exists() and FHS_SRC.read_text(encoding="utf-8", errors="replace") == FHS_SHIM_C:
        return FHS_SO
    FHS_SRC.parent.mkdir(parents=True, exist_ok=True)
    FHS_SO.parent.mkdir(parents=True, exist_ok=True)
    FHS_SRC.write_text(FHS_SHIM_C, encoding="utf-8")
    res = re_engine.run_tool(
        "clang-21",
        ["-shared", "-fPIC", "-O2", str(FHS_SRC), "-ldl", "-o", str(FHS_SO)],
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed compiling libvscodroid-fhs.so: {res.stderr}")
    return FHS_SO


def proot_available() -> bool:
    return (PC_BIN / "proot").exists()


def build_fhs_env() -> dict[str, str]:
    shim = ensure_fhs_shim()
    env = re_engine.build_pc_env(PC_BIN / "bash")
    preloads = [str(shim)]
    if (PC_LIB / "libvscodroid-procself.so").exists():
        preloads.append(str(PC_LIB / "libvscodroid-procself.so"))
    if (Path("/data/user/0/com.vscodroid/files/usr/lib/libtermux-exec.so")).exists():
        preloads.append("/data/user/0/com.vscodroid/files/usr/lib/libtermux-exec.so")
    env["LD_PRELOAD"] = ":".join(preloads)
    env["PATH"] = "/usr/bin:/bin:/data/user/0/com.vscodroid/files/usr/libexec/tcbin:/system/bin"
    env["TERMUX__PREFIX"] = str(PC_USR)
    return env


def distro_root(distro: str) -> Path:
    d = distro.strip().lower()
    if d not in ("ubuntu", "kali"):
        raise ValueError(f"Unsupported PRoot distro: {distro}")
    return DISTRO_ROOT / d


def build_distro_proot_command(
    distro: str,
    inner_argv: list[str],
    extra_env: dict[str, str] | None = None,
    extra_binds: list[str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    root = distro_root(distro)
    if not (root / "bin" / "bash").exists() and not (root / "usr" / "bin" / "bash").exists():
        raise FileNotFoundError(f"{distro} rootfs not installed at {root}")
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    for d in ("dev", "proc", "sys", "tmp", "workspace", "root", "linkerconfig", "system", "apex"):
        (root / d).mkdir(parents=True, exist_ok=True)
    ld_cfg = root / "linkerconfig" / "ld.config.txt"
    if not ld_cfg.exists():
        ld_cfg.write_text("", encoding="utf-8")
    ps1 = r"[\u@kali-rolling \W]# " if distro == "kali" else r"[\u@ubuntu-24 \W]# "
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/root",
        "TERM": os.environ.get("TERM", "xterm-256color"),
        "LANG": "C.UTF-8",
        "TMPDIR": "/tmp",
        "DEBIAN_FRONTEND": "noninteractive",
        "PS1": ps1,
        "PROOT_NO_SECCOMP": "1",
        "PROOT_TMP_DIR": str(TMP_DIR),
    }
    if extra_env:
        env.update(extra_env)
    cmd = [
        "/system/bin/linker64",
        str(PC_BIN / "proot"),
        "--link2symlink",
        "-0",
        "-r", str(root),
        "-w", "/root",
        "-q", f"/system/bin/linker64 {PC_BIN / 'qemu-x86_64'}",
        "-b", "/dev",
        "-b", "/proc",
        "-b", "/sys",
        "-b", "/system",
        "-b", "/apex",
        "-b", str(PC_ROOT),
        "-b", f"{ld_cfg}:/linkerconfig/ld.config.txt",
        "-b", f"{TMP_DIR}:/tmp",
        "-b", f"{WORKSPACE}:/workspace",
        "-b", f"{HOME}:/host-home",
        *[arg for b in (extra_binds or []) for arg in ("-b", b)],
        *inner_argv,
    ]
    return cmd, env


def run_in_proot(command: str, cwd: str = "/workspace", timeout: int = 45, distro: str = "fhs") -> dict:
    """Execute a command inside a virtualized Linux FHS namespace or persistent Ubuntu/Kali PRoot distro."""
    d = (distro or "fhs").strip().lower()
    if d in ("ubuntu", "kali"):
        wrapped = f"cd {cwd} 2>/dev/null || cd /workspace; {command}"
        cmd, env = build_distro_proot_command(d, ["/bin/bash", "-lc", wrapped])
        res = subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=timeout)
        return {
            "ok": res.returncode == 0,
            "mode": f"proot-{d}-amd64",
            "exitCode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
        }

    env = build_fhs_env()
    bash_bin = PC_BIN / "bash"
    real_cwd = str(WORKSPACE) if cwd == "/workspace" else cwd
    wrapped = f"cd {cwd} 2>/dev/null || cd /workspace; {command}"
    res = subprocess.run(
        ["/system/bin/linker64", str(bash_bin), "-c", wrapped],
        cwd=real_cwd if Path(real_cwd).exists() else str(WORKSPACE),
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    return {
        "ok": res.returncode == 0,
        "mode": "linux-fhs-virtualized",
        "exitCode": res.returncode,
        "stdout": res.stdout,
        "stderr": res.stderr,
    }


def launch_interactive_shell(distro: str = "fhs") -> int:
    d = (distro or "fhs").strip().lower()
    if d in ("ubuntu", "kali"):
        cmd, env = build_distro_proot_command(d, ["/bin/bash", "-li"])
        os.execvpe(cmd[0], cmd, env)
        return 0
    env = build_fhs_env()
    env["PS1"] = r"[\u@vscodroid-linux \W]\$ "
    os.execvpe("/system/bin/linker64", ["/system/bin/linker64", str(PC_BIN / "bash"), "--norc", "-i"], env)
    return 0


def system_agent_status() -> dict:
    """Inspect all authorized whole-system agentic channels (Linux FHS, PRoot, ADB, Omni Phone-MCP, PC Browser, IDA)."""
    adb_devices = ""
    if re_engine.resolve_tool("adb"):
        try:
            r = re_engine.run_tool("adb", ["devices", "-l"], timeout=5)
            adb_devices = r.stdout.strip()
        except Exception as e:
            adb_devices = str(e)

    def probe(url: str) -> bool:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                return 200 <= resp.status < 500
        except Exception:
            return False

    installed = [p.name for p in DISTRO_ROOT.iterdir() if p.is_dir()] if DISTRO_ROOT.exists() else []
    return {
        "ok": True,
        "fhsShimBuilt": FHS_SO.exists(),
        "prootInstalled": proot_available(),
        "prootDistroInstalled": installed,
        "ubuntuInstalled": "ubuntu" in installed,
        "kaliInstalled": "kali" in installed,
        "ubuntuGuiOnline": probe("http://127.0.0.1:8797/health"),
        "adbAvailable": bool(re_engine.resolve_tool("adb")),
        "adbOutput": adb_devices,
        "omniPhoneMcpOnline": probe("http://127.0.0.1:8788/health"),
        "geminiBridgeOnline": probe("http://127.0.0.1:8790/api/health"),
        "pcBrowserOnline": probe("http://127.0.0.1:8792/api/health"),
        "idaWorkbenchOnline": probe("http://127.0.0.1:8794/api/health"),
        "omniApkBuilt": any((WORKSPACE / "android-antigravity-omni" / "dist").glob("Android-Antigravity-Omni-*.apk")),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Linux FHS Runner & Persistent PRoot Distros (Ubuntu/Kali)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_sh = sub.add_parser("shell")
    p_sh.add_argument("--distro", default="fhs", choices=["fhs", "ubuntu", "kali"])
    p_exec = sub.add_parser("exec")
    p_exec.add_argument("command")
    p_exec.add_argument("--cwd", default="/workspace")
    p_exec.add_argument("--distro", default="fhs", choices=["fhs", "ubuntu", "kali"])
    p_exec.add_argument("--timeout", type=int, default=120)

    args = parser.parse_args()
    if args.cmd == "status":
        out = system_agent_status()
        print(json.dumps(out, indent=2))
    elif args.cmd == "shell":
        sys.exit(launch_interactive_shell(distro=args.distro))
    elif args.cmd == "exec":
        out = run_in_proot(args.command, cwd=args.cwd, timeout=args.timeout, distro=args.distro)
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
