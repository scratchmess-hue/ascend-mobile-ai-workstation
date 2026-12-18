#!/usr/bin/env python3
"""Install native aarch64 Desktop Chromium + Xvnc + Openbox runtime into /data/data/com.vscodroid/pc.

Uses Termux's Android Bionic aarch64 packages and exact 27-byte prefix relocation:
  /data/data/com.termux/files -> /data/data/com.vscodroid/pc
so all RPATHs, shared libraries, X11, fonts, and Chromium assets resolve cleanly
under VSCodroid's libtermux-exec.so + /system/bin/linker64 without root.
"""

from __future__ import annotations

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
import stat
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
CACHE_DIR = Path("/data/user/0/com.vscodroid/cache/tmp/pc_browser_debs")
VSCODROID_EXEC_PRELOAD = "/data/user/0/com.vscodroid/files/usr/lib/libtermux-exec.so"

ROOT_PACKAGES = [
    "chromium",
    "tigervnc",
    "openbox",
    "ttf-dejavu",
    "xorg-server-xvfb",
    "dbus",
    "fontconfig",
]

SKIP_BINARY_PATCH_EXTS = {
    ".pak", ".dat", ".bin", ".ttf", ".otf", ".woff", ".woff2",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
    ".gz", ".xz", ".bz2", ".zip", ".mo", ".po", ".h", ".hpp",
}


def fetch_bytes(url: str, retries: int = 3) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "vscodroid-pc-browser/1.0"})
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
            req = urllib.request.Request(url, headers={"User-Agent": "vscodroid-pc-browser/1.0"})
            tmp = dest.with_suffix(".part")
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as f:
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


def build_procself_shim() -> Path:
    shim_src = PC_USR / "src" / "vscodroid_procself_shim.c"
    shim_so = PC_USR / "lib" / "libvscodroid-procself.so"
    shim_src.parent.mkdir(parents=True, exist_ok=True)
    shim_so.parent.mkdir(parents=True, exist_ok=True)
    shim_src.write_text(
        r'''#define _GNU_SOURCE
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
static char g_self_exe[PATH_MAX] = {0};

__attribute__((constructor))
static void init_self_exe(void) {
    const char *p = getenv("VSCODROID_PROC_SELF_EXE");
    if (!p || p[0] != '/') p = getenv("TERMUX_EXEC__PROC_SELF_EXE");
    if (p && p[0] == '/') {
        snprintf(g_self_exe, sizeof(g_self_exe), "%s", p);
        return;
    }
    int fd = open("/proc/self/cmdline", O_RDONLY);
    if (fd >= 0) {
        char buf[8192];
        ssize_t n = read(fd, buf, sizeof(buf) - 1);
        close(fd);
        if (n > 0) {
            buf[n] = '\0';
            const char *a0 = buf;
            size_t l0 = strlen(a0);
            if ((strstr(a0, "linker64") != NULL) && (size_t)n > l0 + 1) {
                const char *a1 = buf + l0 + 1;
                if (a1[0] == '/') snprintf(g_self_exe, sizeof(g_self_exe), "%s", a1);
            } else if (a0[0] == '/') {
                snprintf(g_self_exe, sizeof(g_self_exe), "%s", a0);
            }
        }
    }
}

static const char *get_self_exe(void) {
    const char *p = getenv("VSCODROID_PROC_SELF_EXE");
    if (p && p[0] == '/') return p;
    p = getenv("TERMUX_EXEC__PROC_SELF_EXE");
    if (p && p[0] == '/') return p;
    if (g_self_exe[0] == '/') return g_self_exe;
    return NULL;
}

static int is_proc_self_exe(const char *path) {
    if (!path) return 0;
    if (strcmp(path, "/proc/self/exe") == 0) return 1;
    char buf[64];
    snprintf(buf, sizeof(buf), "/proc/%d/exe", (int)getpid());
    return strcmp(path, buf) == 0;
}

static int is_linker_path(const char *path) {
    if (!path) return 0;
    return strcmp(path, "/system/bin/linker64") == 0 ||
           strcmp(path, "/apex/com.android.runtime/bin/linker64") == 0;
}

ssize_t readlink(const char *pathname, char *buf, size_t bufsiz) {
    static ssize_t (*real_readlink)(const char *, char *, size_t) = NULL;
    if (!real_readlink) real_readlink = dlsym(RTLD_NEXT, "readlink");
    if (is_proc_self_exe(pathname)) {
        const char *exe = get_self_exe();
        if (exe && buf && bufsiz > 0) {
            size_t len = strlen(exe);
            if (len > bufsiz) len = bufsiz;
            memcpy(buf, exe, len);
            return (ssize_t)len;
        }
    }
    return real_readlink(pathname, buf, bufsiz);
}

ssize_t readlinkat(int dirfd, const char *pathname, char *buf, size_t bufsiz) {
    static ssize_t (*real_readlinkat)(int, const char *, char *, size_t) = NULL;
    if (!real_readlinkat) real_readlinkat = dlsym(RTLD_NEXT, "readlinkat");
    if (is_proc_self_exe(pathname)) {
        const char *exe = get_self_exe();
        if (exe && buf && bufsiz > 0) {
            size_t len = strlen(exe);
            if (len > bufsiz) len = bufsiz;
            memcpy(buf, exe, len);
            return (ssize_t)len;
        }
    }
    return real_readlinkat(dirfd, pathname, buf, bufsiz);
}

char *realpath(const char *path, char *resolved_path) {
    static char *(*real_realpath)(const char *, char *) = NULL;
    if (!real_realpath) real_realpath = dlsym(RTLD_NEXT, "realpath");
    if (is_proc_self_exe(path)) {
        const char *exe = get_self_exe();
        if (exe) {
            if (!resolved_path) resolved_path = malloc(PATH_MAX);
            if (resolved_path) {
                snprintf(resolved_path, PATH_MAX, "%s", exe);
                return resolved_path;
            }
        }
    }
    return real_realpath(path, resolved_path);
}

static char **ensure_env_vars(char *const envp[], const char *exe_for_child) {
    static const char *keys[] = {
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "TERMUX_APP__DATA_DIR",
        "TERMUX_APP__LEGACY_DATA_DIR",
        "TERMUX__PREFIX",
        "VSCODROID_PROC_SELF_EXE",
        "TERMUX_EXEC__PROC_SELF_EXE"
    };
    const int nkeys = (int)(sizeof(keys) / sizeof(keys[0]));
    int count = 0;
    if (envp) {
        while (envp[count]) count++;
    }
    char **out = calloc((size_t)(count + nkeys + 2), sizeof(char *));
    if (!out) return (char **)envp;
    int idx = 0;
    int seen[7] = {0};
    if (envp) {
        for (int i = 0; i < count; i++) {
            int skip = 0;
            for (int k = 0; k < nkeys; k++) {
                size_t kl = strlen(keys[k]);
                if (strncmp(envp[i], keys[k], kl) == 0 && envp[i][kl] == '=') {
                    seen[k] = 1;
                    if ((k == 5 || k == 6) && exe_for_child && exe_for_child[0] == '/') {
                        skip = 1;
                        seen[k] = 0;
                    }
                    break;
                }
            }
            if (!skip) out[idx++] = envp[i];
        }
    }
    for (int k = 0; k < nkeys; k++) {
        if (seen[k]) continue;
        const char *val = (k >= 5 && exe_for_child && exe_for_child[0] == '/') ? exe_for_child : getenv(keys[k]);
        if (val && val[0]) {
            size_t len = strlen(keys[k]) + 1 + strlen(val) + 1;
            char *kv = malloc(len);
            if (kv) {
                snprintf(kv, len, "%s=%s", keys[k], val);
                out[idx++] = kv;
            }
        }
    }
    out[idx] = NULL;
    return out;
}

static const char *rewrite_exec_path(const char *pathname, char *const argv[]) {
    if (is_proc_self_exe(pathname)) {
        const char *exe = get_self_exe();
        if (exe) return exe;
    }
    if (is_linker_path(pathname) && argv && argv[1] && argv[1][0] != '/') {
        const char *exe = get_self_exe();
        if (exe) return exe;
    }
    return pathname;
}

int execve(const char *pathname, char *const argv[], char *const envp[]) {
    static int (*real_execve)(const char *, char *const [], char *const []) = NULL;
    if (!real_execve) real_execve = dlsym(RTLD_NEXT, "execve");
    const char *target = rewrite_exec_path(pathname, argv);
    char **new_env = ensure_env_vars(envp, target);
    return real_execve(target, argv, new_env);
}

int execv(const char *pathname, char *const argv[]) {
    static int (*real_execv)(const char *, char *const []) = NULL;
    if (!real_execv) real_execv = dlsym(RTLD_NEXT, "execv");
    const char *target = rewrite_exec_path(pathname, argv);
    if (target && target[0] == '/') {
        setenv("VSCODROID_PROC_SELF_EXE", target, 1);
        setenv("TERMUX_EXEC__PROC_SELF_EXE", target, 1);
    }
    return real_execv(target, argv);
}

int execvp(const char *file, char *const argv[]) {
    static int (*real_execvp)(const char *, char *const []) = NULL;
    if (!real_execvp) real_execvp = dlsym(RTLD_NEXT, "execvp");
    const char *target = rewrite_exec_path(file, argv);
    if (target && target[0] == '/') {
        setenv("VSCODROID_PROC_SELF_EXE", target, 1);
        setenv("TERMUX_EXEC__PROC_SELF_EXE", target, 1);
    }
    return real_execvp(target, argv);
}

int execvpe(const char *file, char *const argv[], char *const envp[]) {
    static int (*real_execvpe)(const char *, char *const [], char *const []) = NULL;
    if (!real_execvpe) real_execvpe = dlsym(RTLD_NEXT, "execvpe");
    const char *target = rewrite_exec_path(file, argv);
    char **new_env = ensure_env_vars(envp, target);
    return real_execvpe(target, argv, new_env);
}

static const char *map_path(const char *path, char *out, size_t out_sz) {
    if (!path) return NULL;
    if (strcmp(path, "/etc/resolv.conf") == 0) {
        return "/data/data/com.vscodroid/pc/usr/etc/resolv.conf";
    }
    if (strcmp(path, "/etc/hosts") == 0) {
        return "/system/etc/hosts";
    }
    if (strncmp(path, "/dev/shm/", 9) == 0) {
        snprintf(out, out_sz, "/data/data/com.vscodroid/pc/usr/tmp/%s", path + 9);
        return out;
    }
    if (strcmp(path, "/dev/shm") == 0) {
        return "/data/data/com.vscodroid/pc/usr/tmp";
    }
    if (strncmp(path, "/data/data/com.termux/files", 27) == 0) {
        snprintf(out, out_sz, "/data/data/com.vscodroid/pc%s", path + 27);
        return out;
    }
    return path;
}

int open(const char *pathname, int flags, ...) {
    static int (*real_open)(const char *, int, ...) = NULL;
    if (!real_open) real_open = dlsym(RTLD_NEXT, "open");
    char mapped[4096];
    const char *p = map_path(pathname, mapped, sizeof(mapped));
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
        return real_open(p, flags, mode);
    }
    return real_open(p, flags);
}

int open64(const char *pathname, int flags, ...) {
    static int (*real_open64)(const char *, int, ...) = NULL;
    if (!real_open64) real_open64 = dlsym(RTLD_NEXT, "open64");
    char mapped[4096];
    const char *p = map_path(pathname, mapped, sizeof(mapped));
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
        return real_open64(p, flags, mode);
    }
    return real_open64(p, flags);
}

int openat(int dirfd, const char *pathname, int flags, ...) {
    static int (*real_openat)(int, const char *, int, ...) = NULL;
    if (!real_openat) real_openat = dlsym(RTLD_NEXT, "openat");
    char mapped[4096];
    const char *p = map_path(pathname, mapped, sizeof(mapped));
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
        return real_openat(dirfd, p, flags, mode);
    }
    return real_openat(dirfd, p, flags);
}
''',
        encoding="utf-8",
    )
    env = dict(os.environ)
    clang_bin = "/data/user/0/com.vscodroid/files/usr/bin/clang-21"
    env["LD_PRELOAD"] = VSCODROID_EXEC_PRELOAD
    env["TERMUX_APP__DATA_DIR"] = "/data/user/0/com.vscodroid"
    env["TERMUX_APP__LEGACY_DATA_DIR"] = "/data/data/com.vscodroid"
    env["TERMUX__PREFIX"] = "/data/user/0/com.vscodroid/files/usr"
    env["TERMUX_EXEC__PROC_SELF_EXE"] = clang_bin
    subprocess.run(
        [
            "/system/bin/linker64",
            clang_bin,
            "-shared",
            "-fPIC",
            "-O2",
            str(shim_src),
            "-ldl",
            "-o",
            str(shim_so),
        ],
        env=env,
        check=True,
    )
    return shim_so


def run_postinstall() -> None:
    (PC_USR / "tmp").mkdir(parents=True, exist_ok=True)
    os.chmod(PC_USR / "tmp", 0o1777)
    PC_HOME.mkdir(parents=True, exist_ok=True)
    (PC_HOME / ".config").mkdir(parents=True, exist_ok=True)

    etc_dir = PC_USR / "etc"
    etc_dir.mkdir(parents=True, exist_ok=True)
    resolv = etc_dir / "resolv.conf"
    if not resolv.exists():
        resolv.write_text("nameserver 8.8.8.8\nnameserver 1.1.1.1\n", encoding="utf-8")

    # Copy VSCodroid's verified TLS cert bundle if cert.pem is missing
    cert_dest = etc_dir / "tls" / "cert.pem"
    cert_src = Path("/data/user/0/com.vscodroid/files/usr/etc/tls/cert.pem")
    if not cert_dest.exists() and cert_src.exists():
        cert_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cert_src, cert_dest)

    env = dict(os.environ)
    env["LD_PRELOAD"] = VSCODROID_EXEC_PRELOAD
    env["TERMUX_APP__DATA_DIR"] = "/data/user/0/com.vscodroid"
    env["TERMUX_APP__LEGACY_DATA_DIR"] = "/data/data/com.vscodroid"
    env["TERMUX__PREFIX"] = str(PC_USR)
    env["LD_LIBRARY_PATH"] = f"{PC_USR / 'lib'}:/data/user/0/com.vscodroid/files/usr/lib"
    env["FONTCONFIG_PATH"] = str(PC_USR / "etc" / "fonts")
    env["XDG_DATA_DIRS"] = str(PC_USR / "share")

    glib_compile = PC_USR / "bin" / "glib-compile-schemas"
    schemas_dir = PC_USR / "share" / "glib-2.0" / "schemas"
    if glib_compile.exists() and schemas_dir.exists():
        subprocess.run(["/system/bin/linker64", str(glib_compile), str(schemas_dir)], env=env, check=False)

    gdk_loaders = PC_USR / "bin" / "gdk-pixbuf-query-loaders"
    if gdk_loaders.exists():
        out = subprocess.run(
            ["/system/bin/linker64", str(gdk_loaders)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode == 0 and out.stdout:
            cache = PC_USR / "lib" / "gdk-pixbuf-2.0" / "2.10.0" / "loaders.cache"
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(out.stdout, encoding="utf-8")

    fc_cache = PC_USR / "bin" / "fc-cache"
    if fc_cache.exists():
        subprocess.run(["/system/bin/linker64", str(fc_cache), "-f"], env=env, check=False)

    # Generate empty machine-id for dbus if needed
    dbus_id = PC_USR / "var" / "lib" / "dbus" / "machine-id"
    dbus_id.parent.mkdir(parents=True, exist_ok=True)
    if not dbus_id.exists():
        dbus_id.write_text("4d7c1e9f2a8b40319c6e5f0b12345678\n", encoding="utf-8")


def main() -> None:
    if "--shim-only" in sys.argv:
        shim_so = build_procself_shim()
        print("Built shim:", shim_so)
        return
    post_only = "--post-only" in sys.argv
    print("Fetching Termux aarch64 package indexes...")
    all_pkgs: dict[str, dict] = {}
    all_prov: dict[str, list[str]] = {}
    for repo_name, base_url in REPOS.items():
        gz = fetch_bytes(f"{base_url}/{INDEX_PATHS[repo_name]}")
        raw = gzip.decompress(gz).decode("utf-8", errors="replace")
        pkgs, prov = parse_packages(raw, repo_name)
        all_pkgs.update(pkgs)
        for k, v in prov.items():
            all_prov.setdefault(k, []).extend(v)

    closure = resolve_closure(all_pkgs, all_prov, ROOT_PACKAGES)
    if not post_only:
        total_mb = sum(int(p["Size"]) for p in closure) / 1e6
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
            if idx % 40 == 0 or idx == len(debs):
                print(f"Extracted {idx}/{len(debs)} packages ({total_files} files)...")

    print("Building VSCodroid /proc/self/exe + /dev/shm shim...")
    shim_so = build_procself_shim()
    print("Running post-install setup (schemas, fontconfig, TLS, dbus)...")
    run_postinstall()

    manifest = {
        "installedPackages": len(closure),
        "chromiumVersion": all_pkgs["chromium"]["Version"],
        "tigervncVersion": all_pkgs["tigervnc"]["Version"],
        "pcRoot": str(PC_ROOT),
        "shim": str(shim_so),
    }
    (PC_ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # Clean up downloaded .deb cache
    shutil.rmtree(CACHE_DIR, ignore_errors=True)
    shutil.rmtree("/data/user/0/com.vscodroid/cache/tmp/pkgcheck", ignore_errors=True)
    print("Runtime install complete:", json.dumps(manifest))


if __name__ == "__main__":
    main()
