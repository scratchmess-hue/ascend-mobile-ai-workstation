"""Static Binary & Executable Forensics Inspector (ELF, PE32/PE32+, Mach-O/Fat, Android DEX).

Pure-Python + Adreno 710 GPU-entropy-accelerated static analysis engine for defensive binary triage:
headers, sections, RWX/packing detection, security hardening (PIE/ASLR/NX/RELRO/Canary/CFG),
imports/exports/imphash, dynamic libraries, DEX integrity checks, and IOC/string extraction.
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from dfir_studio.gpu_engine import get_gpu_engine


URL_RE = re.compile(rb"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{6,160}")
IP_RE = re.compile(rb"\b(?:\d{1,3}\.){3}\d{1,3}\b")
ASCII_STR_RE = re.compile(rb"[\x20-\x7e]{5,120}")
PATH_RE = re.compile(rb"(?:/[A-Za-z0-9._-]+){2,8}|[A-Za-z]:\\(?:[A-Za-z0-9._ -]+\\){1,6}[A-Za-z0-9._ -]+")

ELF_MACHINES = {
    3: "x86",
    40: "ARM (32-bit)",
    62: "x86_64",
    183: "AArch64 (ARM64)",
    243: "RISC-V",
}
ELF_TYPES = {0: "ET_NONE", 1: "ET_REL", 2: "ET_EXEC", 3: "ET_DYN (PIE/Shared)", 4: "ET_CORE"}

PE_MACHINES = {
    0x014C: "x86 (i386)",
    0x8664: "x86_64 (AMD64)",
    0x01C4: "ARMv7 Thumb-2",
    0xAA64: "ARM64 (AArch64)",
}
PE_SUBSYSTEMS = {
    1: "Native",
    2: "Windows GUI",
    3: "Windows CUI (Console)",
    9: "Windows CE GUI",
    10: "EFI Application",
}

MACHO_CPUS = {
    7: "x86",
    0x01000007: "x86_64",
    12: "ARM",
    0x0100000C: "ARM64",
}
MACHO_FTYPES = {
    1: "MH_OBJECT",
    2: "MH_EXECUTE",
    6: "MH_DYLIB",
    8: "MH_BUNDLE",
}

API_CATEGORIES = {
    "Network": ("socket", "connect", "send", "recv", "WSAStartup", "InternetOpen", "HttpSendRequest", "URLDownload", "getaddrinfo"),
    "Crypto": ("CryptEncrypt", "CryptDecrypt", "BCrypt", "EVP_", "AES_", "SHA256", "SSL_"),
    "Process/Memory": ("VirtualAlloc", "VirtualProtect", "CreateProcess", "CreateRemoteThread", "WriteProcessMemory", "mmap", "mprotect", "dlopen", "fork", "execve"),
    "Filesystem": ("CreateFile", "WriteFile", "ReadFile", "DeleteFile", "fopen", "unlink", "chmod"),
    "Registry/System": ("RegOpenKey", "RegSetValue", "GetProcAddress", "LoadLibrary", "IsDebuggerPresent", "ptrace"),
}


def _shannon_entropy(blob: bytes) -> float:
    if not blob:
        return 0.0
    arr = np.frombuffer(blob, dtype=np.uint8)
    counts = np.bincount(arr, minlength=256).astype(np.float64)
    probs = counts[counts > 0] / len(arr)
    return round(float(-np.sum(probs * np.log2(probs))), 3)


def _read_cstr(data: bytes, offset: int, max_len: int = 256) -> str:
    if offset < 0 or offset >= len(data):
        return ""
    end = data.find(b"\x00", offset, min(len(data), offset + max_len))
    if end == -1:
        end = min(len(data), offset + max_len)
    return data[offset:end].decode("utf-8", errors="replace")


def _categorize_imports(names: list[str]) -> dict[str, list[str]]:
    cats: dict[str, list[str]] = {}
    for fn in names:
        low = fn.lower()
        for cat, needles in API_CATEGORIES.items():
            if any(n.lower() in low for n in needles):
                cats.setdefault(cat, []).append(fn)
    return {k: sorted(set(v))[:20] for k, v in cats.items()}


def _extract_strings_and_iocs(data: bytes) -> dict[str, Any]:
    raw_strings = [m.group(0).decode("ascii", "ignore") for m in ASCII_STR_RE.finditer(data)]
    urls = sorted({m.group(0).decode("ascii", "ignore") for m in URL_RE.finditer(data)})[:40]
    ips = sorted(
        {
            ip
            for m in IP_RE.finditer(data)
            if not (ip := m.group(0).decode("ascii", "ignore")).startswith(("0.", "127."))
        }
    )[:40]
    paths = sorted({m.group(0).decode("ascii", "ignore") for m in PATH_RE.finditer(data)})[:30]
    interesting = [
        s
        for s in raw_strings
        if any(
            k in s.lower()
            for k in (
                "http", "pass", "token", "key", "secret", "admin", "shell", "cmd",
                "socket", "cipher", "aes", "rsa", "cert", "config", "flag", "vault",
                "lib", ".so", ".dll", ".dylib", "/system/", "/data/",
            )
        )
    ]
    return {
        "total_ascii_strings": len(raw_strings),
        "sample_strings": list(dict.fromkeys(interesting + raw_strings))[:50],
        "urls": urls,
        "ips": ips,
        "paths": paths,
    }


# --- 1. ELF Parser ---

def _parse_elf(data: bytes) -> dict[str, Any]:
    if len(data) < 52:
        raise ValueError("Truncated ELF header")
    ei_class = data[4]  # 1=32-bit, 2=64-bit
    ei_data = data[5]   # 1=LE, 2=BE
    if ei_class not in (1, 2) or ei_data not in (1, 2):
        raise ValueError("Invalid ELF class/endianness")
    end = "<" if ei_data == 1 else ">"
    is64 = ei_class == 2

    if is64:
        if len(data) < 64:
            raise ValueError("Truncated ELF64 header")
        e_type, e_machine, _ver, e_entry, e_phoff, e_shoff, _flags, _ehsz, e_phent, e_phnum, e_shent, e_shnum, e_shstrndx = struct.unpack(
            f"{end}HHIQQQIHHHHHH", data[16:64]
        )
    else:
        e_type, e_machine, _ver, e_entry, e_phoff, e_shoff, _flags, _ehsz, e_phent, e_phnum, e_shent, e_shnum, e_shstrndx = struct.unpack(
            f"{end}HHIIIIIHHHHHH", data[16:52]
        )

    # Program headers (security hardening & segments)
    phdrs: list[dict[str, Any]] = []
    has_gnu_stack = False
    nx_enabled = True
    has_relro = False
    interp = ""
    pt_names = {1: "PT_LOAD", 2: "PT_DYNAMIC", 3: "PT_INTERP", 4: "PT_NOTE", 6: "PT_PHDR", 0x6474E551: "PT_GNU_STACK", 0x6474E552: "PT_GNU_RELRO"}
    if e_phoff and e_phnum and e_phent >= (56 if is64 else 32):
        for i in range(min(e_phnum, 64)):
            off = e_phoff + i * e_phent
            if off + e_phent > len(data):
                break
            if is64:
                p_type, p_flags, p_offset, p_vaddr, _paddr, p_filesz, p_memsz, _align = struct.unpack(f"{end}IIQQQQQQ", data[off : off + 56])
            else:
                p_type, p_offset, p_vaddr, _paddr, p_filesz, p_memsz, p_flags, _align = struct.unpack(f"{end}IIIIIIII", data[off : off + 32])
            flags_str = ("R" if p_flags & 4 else "-") + ("W" if p_flags & 2 else "-") + ("X" if p_flags & 1 else "-")
            phdrs.append({"type": pt_names.get(p_type, f"0x{p_type:x}"), "offset": hex(p_offset), "vaddr": hex(p_vaddr), "filesz": p_filesz, "memsz": p_memsz, "flags": flags_str})
            if p_type == 3 and p_offset + p_filesz <= len(data):
                interp = data[p_offset : p_offset + p_filesz].rstrip(b"\x00").decode("utf-8", errors="replace")
            if p_type == 0x6474E551:
                has_gnu_stack = True
                nx_enabled = not bool(p_flags & 1)
            if p_type == 0x6474E552:
                has_relro = True

    # Section headers
    raw_sections: list[tuple[int, int, int, int, int, int, int]] = []
    if e_shoff and e_shnum and e_shent >= (64 if is64 else 40):
        for i in range(min(e_shnum, 128)):
            off = e_shoff + i * e_shent
            if off + e_shent > len(data):
                break
            if is64:
                sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link = struct.unpack(f"{end}IIQQQQI", data[off : off + 44])
            else:
                sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link = struct.unpack(f"{end}IIIIIII", data[off : off + 28])
            raw_sections.append((sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link))

    shstr_off = raw_sections[e_shstrndx][4] if 0 <= e_shstrndx < len(raw_sections) else 0
    sections: list[dict[str, Any]] = []
    warnings: list[str] = []
    needed_libs: list[str] = []
    symbols: list[str] = []

    for sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link in raw_sections:
        name = _read_cstr(data, shstr_off + sh_name) if shstr_off else f"sec_{sh_name}"
        sec_blob = data[sh_offset : sh_offset + min(sh_size, 4 * 1024 * 1024)] if sh_type != 8 and sh_offset < len(data) else b""
        ent = _shannon_entropy(sec_blob)
        fl = ("W" if sh_flags & 1 else "-") + ("A" if sh_flags & 2 else "-") + ("X" if sh_flags & 4 else "-")
        is_rwx = bool((sh_flags & 1) and (sh_flags & 4))
        is_packed = bool(ent >= 7.2 and sh_size >= 512)
        if is_rwx:
            warnings.append(f"Section '{name}' is both Writable and Executable (WX).")
        if is_packed:
            warnings.append(f"Section '{name}' has high entropy ({ent}) — possible packing/encryption.")
        sections.append(
            {
                "name": name or "(null)",
                "offset": hex(sh_offset),
                "vaddr": hex(sh_addr),
                "size": sh_size,
                "flags": fl,
                "entropy": ent,
                "suspicious": is_rwx or is_packed,
            }
        )
        # Extract DT_NEEDED from SHT_DYNAMIC (6)
        if sh_type == 6 and 0 <= sh_link < len(raw_sections) and sh_offset < len(data):
            dynstr_off = raw_sections[sh_link][4]
            step = 16 if is64 else 8
            for p in range(sh_offset, min(sh_offset + sh_size, len(data)) - step + 1, step):
                d_tag, d_val = struct.unpack(f"{end}QQ" if is64 else f"{end}II", data[p : p + step])
                if d_tag == 0:
                    break
                if d_tag == 1:  # DT_NEEDED
                    lib = _read_cstr(data, dynstr_off + d_val)
                    if lib:
                        needed_libs.append(lib)
        # Extract symbols from SHT_SYMTAB (2) or SHT_DYNSYM (11)
        if sh_type in (2, 11) and 0 <= sh_link < len(raw_sections) and sh_offset < len(data):
            str_off = raw_sections[sh_link][4]
            step = 24 if is64 else 16
            for p in range(sh_offset, min(sh_offset + sh_size, len(data)) - step + 1, step):
                st_name = struct.unpack(f"{end}I", data[p : p + 4])[0]
                if st_name:
                    sym = _read_cstr(data, str_off + st_name)
                    if sym and len(symbols) < 120:
                        symbols.append(sym)

    is_pie = e_type == 3
    has_canary = any("__stack_chk_fail" in s for s in symbols) or (b"__stack_chk_fail" in data)
    if not nx_enabled:
        warnings.append("Executable stack detected (PT_GNU_STACK has X flag).")
    if not is_pie and e_type == 2:
        warnings.append("Non-PIE static executable (ET_EXEC).")

    return {
        "format": "ELF",
        "bits": 64 if is64 else 32,
        "endian": "Little-Endian" if ei_data == 1 else "Big-Endian",
        "arch": ELF_MACHINES.get(e_machine, f"Machine 0x{e_machine:x}"),
        "file_type": ELF_TYPES.get(e_type, f"Type {e_type}"),
        "entry_point": hex(e_entry),
        "interpreter": interp or None,
        "hardening": {
            "PIE": is_pie,
            "NX": nx_enabled,
            "GNU_STACK_Present": has_gnu_stack,
            "RELRO": has_relro,
            "Stack_Canary": has_canary,
        },
        "program_headers": phdrs,
        "sections": sections,
        "libraries": sorted(set(needed_libs)),
        "imports": sorted(set(symbols))[:80],
        "exports": [],
        "warnings": warnings,
    }


# --- 2. PE32 / PE32+ Parser ---

def _rva_to_off(rva: int, sec_table: list[dict[str, Any]]) -> int | None:
    for s in sec_table:
        va = s["_vaddr"]
        span = max(s["_vsize"], s["_raw_size"])
        if va <= rva < va + span:
            return s["_raw_ptr"] + (rva - va)
    return None


def _parse_pe(data: bytes) -> dict[str, Any]:
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("Not a valid DOS/PE file")
    pe_off = struct.unpack("<I", data[0x3C:0x40])[0]
    if pe_off + 24 > len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
        raise ValueError("Invalid PE signature offset")

    machine, num_sec, ts, _sym_ptr, _num_sym, opt_size, chars = struct.unpack("<HHIIIHH", data[pe_off + 4 : pe_off + 24])
    opt_off = pe_off + 24
    if opt_off + 2 > len(data):
        raise ValueError("Truncated PE optional header")
    opt_magic = struct.unpack("<H", data[opt_off : opt_off + 2])[0]
    is64 = opt_magic == 0x20B

    entry_rva = struct.unpack("<I", data[opt_off + 16 : opt_off + 20])[0] if opt_off + 20 <= len(data) else 0
    if is64 and opt_off + 112 <= len(data):
        img_base = struct.unpack("<Q", data[opt_off + 24 : opt_off + 32])[0]
        subsystem, dll_chars = struct.unpack("<HH", data[opt_off + 68 : opt_off + 72])
        dd_off = opt_off + 112
    elif not is64 and opt_off + 96 <= len(data):
        img_base = struct.unpack("<I", data[opt_off + 28 : opt_off + 32])[0]
        subsystem, dll_chars = struct.unpack("<HH", data[opt_off + 68 : opt_off + 72])
        dd_off = opt_off + 96
    else:
        img_base, subsystem, dll_chars, dd_off = 0, 0, 0, opt_off + opt_size

    # Data directories: 0=Export, 1=Import
    exp_rva, exp_sz = (struct.unpack("<II", data[dd_off : dd_off + 8]) if dd_off + 8 <= len(data) else (0, 0))
    imp_rva, imp_sz = (struct.unpack("<II", data[dd_off + 8 : dd_off + 16]) if dd_off + 16 <= len(data) else (0, 0))

    sec_off = opt_off + opt_size
    sections: list[dict[str, Any]] = []
    sec_meta: list[dict[str, Any]] = []
    warnings: list[str] = []
    max_raw_end = sec_off + num_sec * 40

    for i in range(min(num_sec, 96)):
        o = sec_off + i * 40
        if o + 40 > len(data):
            break
        sname = data[o : o + 8].rstrip(b"\x00").decode("ascii", errors="replace")
        vsize, vaddr, raw_sz, raw_ptr, _r1, _r2, _n1, _n2, s_chars = struct.unpack("<IIIIIIHHI", data[o + 8 : o + 40])
        sec_blob = data[raw_ptr : raw_ptr + raw_sz] if raw_ptr < len(data) else b""
        ent = _shannon_entropy(sec_blob)
        fl = ("R" if s_chars & 0x40000000 else "-") + ("W" if s_chars & 0x80000000 else "-") + ("X" if s_chars & 0x20000000 else "-")
        is_rwx = bool((s_chars & 0x80000000) and (s_chars & 0x20000000))
        is_packed = bool(ent >= 7.2 and raw_sz >= 512)
        if is_rwx:
            warnings.append(f"PE section '{sname}' is Writable + Executable (RWX).")
        if is_packed:
            warnings.append(f"PE section '{sname}' has high entropy ({ent}) — possible packer.")
        max_raw_end = max(max_raw_end, raw_ptr + raw_sz)
        sections.append({"name": sname, "offset": hex(raw_ptr), "vaddr": hex(vaddr), "size": raw_sz, "flags": fl, "entropy": ent, "suspicious": is_rwx or is_packed})
        sec_meta.append({"_vaddr": vaddr, "_vsize": vsize, "_raw_ptr": raw_ptr, "_raw_size": raw_sz})

    # Parse Import Directory Table
    libraries: list[str] = []
    imports: list[str] = []
    imphash_items: list[str] = []
    if imp_rva:
        imp_off = _rva_to_off(imp_rva, sec_meta)
        if imp_off is not None:
            for idx in range(64):
                o = imp_off + idx * 20
                if o + 20 > len(data):
                    break
                orig_first, _ts, _fwd, name_rva, first_thunk = struct.unpack("<IIIII", data[o : o + 20])
                if name_rva == 0 and first_thunk == 0:
                    break
                name_off = _rva_to_off(name_rva, sec_meta)
                dll = _read_cstr(data, name_off) if name_off is not None else ""
                if dll:
                    libraries.append(dll)
                thunk_rva = orig_first or first_thunk
                thunk_off = _rva_to_off(thunk_rva, sec_meta)
                if thunk_off is not None:
                    step = 8 if is64 else 4
                    ord_mask = (1 << 63) if is64 else (1 << 31)
                    for t in range(128):
                        to = thunk_off + t * step
                        if to + step > len(data):
                            break
                        val = struct.unpack("<Q" if is64 else "<I", data[to : to + step])[0]
                        if val == 0:
                            break
                        if val & ord_mask:
                            fn = f"ord_{val & 0xFFFF}"
                        else:
                            hint_off = _rva_to_off(int(val), sec_meta)
                            fn = _read_cstr(data, hint_off + 2) if hint_off is not None else ""
                        if fn:
                            imports.append(f"{dll}!{fn}" if dll else fn)
                            dll_base = dll.lower().removesuffix(".dll")
                            imphash_items.append(f"{dll_base}.{fn.lower()}")

    # Parse Export Directory Table
    exports: list[str] = []
    if exp_rva:
        exp_off = _rva_to_off(exp_rva, sec_meta)
        if exp_off is not None and exp_off + 40 <= len(data):
            num_names = struct.unpack("<I", data[exp_off + 24 : exp_off + 28])[0]
            names_rva = struct.unpack("<I", data[exp_off + 32 : exp_off + 36])[0]
            names_off = _rva_to_off(names_rva, sec_meta)
            if names_off is not None:
                for i in range(min(num_names, 100)):
                    no = names_off + i * 4
                    if no + 4 > len(data):
                        break
                    fn_rva = struct.unpack("<I", data[no : no + 4])[0]
                    fn_off = _rva_to_off(fn_rva, sec_meta)
                    if fn_off is not None:
                        exports.append(_read_cstr(data, fn_off))

    overlay_bytes = max(0, len(data) - max_raw_end)
    if overlay_bytes > 64:
        warnings.append(f"PE overlay detected: {overlay_bytes} trailing bytes after last section.")

    hardening = {
        "ASLR": bool(dll_chars & 0x0040),
        "HighEntropyVA": bool(dll_chars & 0x0020),
        "DEP_NX": bool(dll_chars & 0x0100),
        "CFG": bool(dll_chars & 0x4000),
        "No_SEH": bool(dll_chars & 0x0400),
    }
    if not hardening["ASLR"]:
        warnings.append("ASLR (DYNAMIC_BASE) is disabled.")
    if not hardening["DEP_NX"]:
        warnings.append("DEP/NX (NX_COMPAT) is disabled.")

    compile_utc = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else "1970-01-01T00:00:00Z"
    imphash = hashlib.md5(",".join(imphash_items).encode("ascii")).hexdigest() if imphash_items else None

    return {
        "format": "PE32+" if is64 else "PE32",
        "bits": 64 if is64 else 32,
        "endian": "Little-Endian",
        "arch": PE_MACHINES.get(machine, f"Machine 0x{machine:x}"),
        "file_type": "DLL" if (chars & 0x2000) else "EXE",
        "subsystem": PE_SUBSYSTEMS.get(subsystem, f"Subsystem {subsystem}"),
        "compile_time_utc": compile_utc,
        "entry_point": hex(img_base + entry_rva),
        "imphash": imphash,
        "overlay_bytes": overlay_bytes,
        "hardening": hardening,
        "sections": sections,
        "libraries": sorted(set(libraries)),
        "imports": imports[:100],
        "exports": exports[:80],
        "warnings": warnings,
    }


# --- 3. Mach-O / Universal Fat Parser ---

def _parse_macho(data: bytes) -> dict[str, Any]:
    if len(data) < 28:
        raise ValueError("Truncated Mach-O header")
    magic = struct.unpack(">I", data[:4])[0]
    slice_offset = 0
    fat_arches: list[str] = []

    # Universal Fat binary (0xCAFEBABE) — avoid Java class collision by checking nfat_arch <= 16
    if magic in (0xCAFEBABE, 0xBEBAFECA):
        end_f = ">" if magic == 0xCAFEBABE else "<"
        nfat = struct.unpack(f"{end_f}I", data[4:8])[0]
        if 1 <= nfat <= 16 and len(data) >= 8 + nfat * 20:
            for i in range(nfat):
                cputype, _sub, off, _sz, _align = struct.unpack(f"{end_f}IIIII", data[8 + i * 20 : 28 + i * 20])
                fat_arches.append(MACHO_CPUS.get(cputype, hex(cputype)))
                if i == 0:
                    slice_offset = off
            data = data[slice_offset:]
            magic = struct.unpack(">I", data[:4])[0]

    # Mach-O magic detection
    magic_map = {
        0xFEEDFACE: (">", False),
        0xCEFAEDFE: ("<", False),
        0xFEEDFACF: (">", True),
        0xCFFAEDFE: ("<", True),
    }
    if magic not in magic_map:
        raise ValueError("Unsupported Mach-O magic")
    end, is64 = magic_map[magic]
    hdr_sz = 32 if is64 else 28
    cputype, _cpusub, filetype, ncmds, sizeofcmds, flags = struct.unpack(f"{end}IIIIII", data[4:28])

    pos = hdr_sz
    sections: list[dict[str, Any]] = []
    libraries: list[str] = []
    warnings: list[str] = []
    has_codesig = False
    entry_off = 0
    encrypted_flag = False

    for _ in range(min(ncmds, 128)):
        if pos + 8 > len(data):
            break
        cmd, cmdsize = struct.unpack(f"{end}II", data[pos : pos + 8])
        if cmdsize < 8 or pos + cmdsize > len(data):
            break
        if cmd == 0x19 and cmdsize >= 72:  # LC_SEGMENT_64
            segname = data[pos + 8 : pos + 24].rstrip(b"\x00").decode("ascii", errors="replace")
            vmaddr, _vmsz, fileoff, filesize, _maxprot, initprot, nsects = struct.unpack(f"{end}QQQQIII", data[pos + 24 : pos + 68])
            fl = ("R" if initprot & 1 else "-") + ("W" if initprot & 2 else "-") + ("X" if initprot & 4 else "-")
            sec_pos = pos + 72
            if nsects == 0 and filesize > 0:
                blob = data[fileoff : fileoff + min(filesize, 4 * 1024 * 1024)]
                ent = _shannon_entropy(blob)
                sections.append({"name": segname, "offset": hex(fileoff), "vaddr": hex(vmaddr), "size": filesize, "flags": fl, "entropy": ent, "suspicious": ent >= 7.2})
            for _s in range(min(nsects, 64)):
                if sec_pos + 80 > pos + cmdsize:
                    break
                sectname = data[sec_pos : sec_pos + 16].rstrip(b"\x00").decode("ascii", errors="replace")
                s_addr, s_size, s_off = struct.unpack(f"{end}QQI", data[sec_pos + 32 : sec_pos + 52])
                blob = data[s_off : s_off + min(s_size, 4 * 1024 * 1024)] if s_off < len(data) else b""
                ent = _shannon_entropy(blob)
                is_rwx = bool((initprot & 2) and (initprot & 4))
                if is_rwx:
                    warnings.append(f"Mach-O segment '{segname}' is WX.")
                sections.append({"name": f"{segname}.{sectname}", "offset": hex(s_off), "vaddr": hex(s_addr), "size": s_size, "flags": fl, "entropy": ent, "suspicious": is_rwx or (ent >= 7.2 and s_size >= 512)})
                sec_pos += 80
        elif cmd in (0x0C, 0x80000018, 0x8000001F):  # LC_LOAD_DYLIB / WEAK / REEXPORT
            if cmdsize >= 24:
                name_off = struct.unpack(f"{end}I", data[pos + 8 : pos + 12])[0]
                if name_off < cmdsize:
                    libraries.append(_read_cstr(data, pos + name_off, cmdsize - name_off))
        elif cmd == 0x80000028 and cmdsize >= 16:  # LC_MAIN
            entry_off = struct.unpack(f"{end}Q", data[pos + 8 : pos + 16])[0]
        elif cmd == 0x1D:  # LC_CODE_SIGNATURE
            has_codesig = True
        elif cmd in (0x21, 0x2C) and cmdsize >= 20:  # LC_ENCRYPTION_INFO(_64)
            cryptid = struct.unpack(f"{end}I", data[pos + 16 : pos + 20])[0]
            encrypted_flag = cryptid != 0
        pos += cmdsize

    is_pie = bool(flags & 0x200000)
    nx_stack = not bool(flags & 0x20000)
    if not has_codesig:
        warnings.append("No LC_CODE_SIGNATURE load command present.")
    if not is_pie and filetype == 2:
        warnings.append("MH_PIE flag is not set.")

    return {
        "format": "Mach-O (Fat)" if fat_arches else "Mach-O",
        "bits": 64 if is64 else 32,
        "endian": "Little-Endian" if end == "<" else "Big-Endian",
        "arch": MACHO_CPUS.get(cputype, hex(cputype)),
        "fat_slices": fat_arches,
        "file_type": MACHO_FTYPES.get(filetype, f"Type {filetype}"),
        "entry_point": hex(entry_off),
        "hardening": {
            "PIE": is_pie,
            "NX_Stack": nx_stack,
            "Code_Signature": has_codesig,
            "FairPlay_Encrypted": encrypted_flag,
        },
        "sections": sections,
        "libraries": sorted(set(libraries)),
        "imports": [],
        "exports": [],
        "warnings": warnings,
    }


# --- 4. Android DEX Parser ---

def _parse_dex(data: bytes) -> dict[str, Any]:
    if len(data) < 112 or not data.startswith(b"dex\n"):
        raise ValueError("Truncated or invalid DEX header")
    version = data[4:7].decode("ascii", errors="replace")
    stored_adler = struct.unpack("<I", data[8:12])[0]
    calc_adler = zlib.adler32(data[12:]) & 0xFFFFFFFF
    stored_sha1 = data[12:32].hex()
    calc_sha1 = hashlib.sha1(data[32:]).hexdigest()
    file_size, hdr_size, _endian, _link_sz, _link_off, _map_off, str_cnt, str_off, type_cnt, _type_off, proto_cnt, _proto_off, field_cnt, _field_off, meth_cnt, _meth_off, cls_cnt, _cls_off = struct.unpack(
        "<18I", data[32:104]
    )

    warnings: list[str] = []
    if stored_adler != calc_adler:
        warnings.append(f"DEX Adler-32 checksum mismatch (header=0x{stored_adler:08x}, calc=0x{calc_adler:08x}).")
    if stored_sha1 != calc_sha1:
        warnings.append("DEX SHA-1 integrity digest mismatch (tampered or synthetic DEX).")

    return {
        "format": "Android DEX",
        "bits": 32,
        "endian": "Little-Endian",
        "arch": f"Dalvik Bytecode (v{version})",
        "file_type": "DEX",
        "entry_point": "N/A (Dalvik)",
        "dex_counts": {
            "strings": str_cnt,
            "types": type_cnt,
            "protos": proto_cnt,
            "fields": field_cnt,
            "methods": meth_cnt,
            "classes": cls_cnt,
            "declared_size": file_size,
        },
        "hardening": {
            "Adler32_Valid": stored_adler == calc_adler,
            "SHA1_Valid": stored_sha1 == calc_sha1,
        },
        "sections": [
            {"name": "header", "offset": "0x0", "vaddr": "0x0", "size": hdr_size, "flags": "R--", "entropy": _shannon_entropy(data[:hdr_size]), "suspicious": False},
            {"name": "dex_body", "offset": hex(hdr_size), "vaddr": "0x0", "size": max(0, len(data) - hdr_size), "flags": "R-X", "entropy": _shannon_entropy(data[hdr_size:]), "suspicious": _shannon_entropy(data[hdr_size:]) >= 7.5},
        ],
        "libraries": [],
        "imports": [],
        "exports": [],
        "warnings": warnings,
    }


def inspect_binary(file_path: str | Path) -> dict[str, Any]:
    """Auto-detect and statically inspect ELF, PE32/PE32+, Mach-O, or Android DEX binaries."""
    path = Path(file_path)
    t0 = time.perf_counter()
    data = path.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()

    if data.startswith(b"\x7fELF"):
        parsed = _parse_elf(data)
    elif data.startswith(b"MZ"):
        parsed = _parse_pe(data)
    elif len(data) >= 4 and struct.unpack(">I", data[:4])[0] in (0xFEEDFACE, 0xCEFAEDFE, 0xFEEDFACF, 0xCFFAEDFE, 0xCAFEBABE, 0xBEBAFECA):
        parsed = _parse_macho(data)
    elif data.startswith(b"dex\n"):
        parsed = _parse_dex(data)
    else:
        parsed = {
            "format": "Raw Binary",
            "bits": None,
            "endian": "Unknown",
            "arch": "Unidentified Binary Blob",
            "file_type": "RAW",
            "entry_point": "0x0",
            "hardening": {},
            "sections": [{"name": "raw_blob", "offset": "0x0", "vaddr": "0x0", "size": len(data), "flags": "---", "entropy": _shannon_entropy(data), "suspicious": _shannon_entropy(data) >= 7.5}],
            "libraries": [],
            "imports": [],
            "exports": [],
            "warnings": ["Unrecognized executable magic; showing generic entropy & IOC/string analysis."],
        }

    # Adreno 710 GPU block entropy for binaries >= 4 KB
    eng = get_gpu_engine()
    if len(data) >= 4096:
        gres = eng.compute_block_entropy(data)
        avg_h = round(float(np.mean(gres["metrics"][:, 0])), 3) if len(gres["metrics"]) else _shannon_entropy(data)
        max_h = round(float(np.max(gres["metrics"][:, 0])), 3) if len(gres["metrics"]) else avg_h
        gpu_backend = gres["backend"]
    else:
        avg_h = _shannon_entropy(data)
        max_h = avg_h
        gpu_backend = "CPU (<4KB)"

    str_iocs = _extract_strings_and_iocs(data)
    cap_map = _categorize_imports(parsed.get("imports", []) + str_iocs["sample_strings"][:30])

    # Defensive triage risk score (0-100)
    risk = 0
    risk += min(40, len(parsed.get("warnings", [])) * 14)
    risk += min(25, sum(1 for s in parsed.get("sections", []) if s.get("suspicious")) * 15)
    risk += min(20, (len(str_iocs["urls"]) + len(str_iocs["ips"])) * 5)
    if max_h >= 7.6:
        risk += 15
    risk = min(100, risk)

    return {
        **parsed,
        "file": str(path),
        "filename": path.name,
        "size_bytes": len(data),
        "sha256": sha256,
        "avg_entropy": avg_h,
        "max_block_entropy": max_h,
        "gpu_backend": gpu_backend,
        "api_capabilities": cap_map,
        "strings_and_iocs": str_iocs,
        "risk_score": risk,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


# --- Synthetic Spec-Compliant ELF64 / PE32+ / Mach-O Demo Samples ---

def generate_sample_binary(kind: str, out_dir: Path) -> Path:
    """Create a 100% valid, harmless, spec-compliant ELF64, PE32+, or Mach-O sample for static inspection."""
    out_dir.mkdir(parents=True, exist_ok=True)
    k = kind.lower().strip()

    if k == "elf":
        dest = out_dir / "sample_arm64_agent.elf"
        # Minimal valid ELF64 AArch64 PIE with .text, .rodata, .packed (high entropy), .shstrtab + PT_GNU_STACK + PT_GNU_RELRO
        rng = np.random.default_rng(1337)
        text_sec = b"\xfd\x7b\xbf\xa9\xfd\x03\x00\x91\xc0\x03\x5f\xd6" * 32
        rodata_sec = b"https://telemetry.dfir-lab.example/v1/check\x00198.51.100.42\x00__stack_chk_fail\x00/data/local/tmp/config.bin\x00"
        packed_sec = rng.integers(0, 256, size=2048, dtype=np.uint8).tobytes()
        shstr = b"\x00.text\x00.rodata\x00.packed_blob\x00.shstrtab\x00"

        eh_sz = 64
        ph_off = eh_sz
        ph_cnt = 3
        data_off = ph_off + ph_cnt * 56
        off_text = data_off
        off_ro = off_text + len(text_sec)
        off_pk = off_ro + len(rodata_sec)
        off_str = off_pk + len(packed_sec)
        sh_off = off_str + len(shstr)

        ehdr = (
            b"\x7fELF\x02\x01\x01" + b"\x00" * 9
            + struct.pack("<HHIQQQIHHHHHH", 3, 183, 1, 0x1000, ph_off, sh_off, 0, 64, 56, ph_cnt, 64, 5, 4)
        )
        ph1 = struct.pack("<IIQQQQQQ", 1, 5, off_text, 0x1000, 0x1000, len(text_sec), len(text_sec), 0x1000)  # PT_LOAD RX
        ph2 = struct.pack("<IIQQQQQQ", 0x6474E551, 6, 0, 0, 0, 0, 0, 16)  # PT_GNU_STACK RW (NX)
        ph3 = struct.pack("<IIQQQQQQ", 0x6474E552, 4, off_ro, 0x2000, 0x2000, len(rodata_sec), len(rodata_sec), 8)  # PT_GNU_RELRO

        def sh(name_i: int, stype: int, sflags: int, addr: int, off: int, sz: int) -> bytes:
            return struct.pack("<IIQQQQIIQQ", name_i, stype, sflags, addr, off, sz, 0, 0, 8, 0)

        sh0 = sh(0, 0, 0, 0, 0, 0)
        sh1 = sh(1, 1, 6, 0x1000, off_text, len(text_sec))        # .text AX
        sh2 = sh(7, 1, 2, 0x2000, off_ro, len(rodata_sec))        # .rodata A
        sh3 = sh(15, 1, 7, 0x3000, off_pk, len(packed_sec))       # .packed_blob WAX (triggers RWX + entropy alerts!)
        sh4 = sh(28, 3, 0, 0, off_str, len(shstr))                # .shstrtab
        dest.write_bytes(ehdr + ph1 + ph2 + ph3 + text_sec + rodata_sec + packed_sec + shstr + sh0 + sh1 + sh2 + sh3 + sh4)
        return dest

    if k == "pe":
        dest = out_dir / "sample_win64_inspector.exe"
        # Minimal valid PE32+ x86_64 with .text, .rdata (real Import Directory Table!), and .rsrc + overlay
        dos = bytearray(0x80)
        dos[:2] = b"MZ"
        struct.pack_into("<I", dos, 0x3C, 0x80)

        pe_sig = b"PE\x00\x00"
        ts = int(datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc).timestamp())
        coff = struct.pack("<HHIIIHH", 0x8664, 2, ts, 0, 0, 240, 0x0022)

        # Optional header (PE32+, 240 bytes: 112 fixed + 16*8 data dirs)
        opt = bytearray(240)
        struct.pack_into("<H", opt, 0, 0x20B)         # PE32+
        struct.pack_into("<I", opt, 16, 0x1000)       # EntryPoint RVA
        struct.pack_into("<Q", opt, 24, 0x140000000)  # ImageBase
        struct.pack_into("<II", opt, 32, 0x1000, 0x200)
        struct.pack_into("<HH", opt, 68, 3, 0x4160)   # CUI + ASLR|HighEntropy|DEP|CFG
        struct.pack_into("<I", opt, 108, 16)          # NumberOfRvaAndSizes
        struct.pack_into("<II", opt, 112 + 8, 0x2000, 60)  # Import Directory RVA=0x2000

        # Section headers (2 * 40 bytes) starting at 0x80 + 4 + 20 + 240 = 0x188, padded to 0x200
        sec1 = struct.pack("<8sIIIIIIHHI", b".text\x00\x00\x00", 0x200, 0x1000, 0x200, 0x200, 0, 0, 0, 0, 0x60000020)
        sec2 = struct.pack("<8sIIIIIIHHI", b".rdata\x00\x00", 0x400, 0x2000, 0x400, 0x400, 0, 0, 0, 0, 0x40000040)

        hdrs = bytes(dos) + pe_sig + coff + bytes(opt) + sec1 + sec2
        hdrs += b"\x00" * (0x200 - len(hdrs))

        # .text (0x200 bytes)
        text = b"\x90" * 16 + b"\xc3" + b"\x00" * (0x200 - 17)

        # .rdata at RVA 0x2000 (file 0x400): real Import Directory referencing KERNEL32.dll + WS2_32.dll
        rdata = bytearray(0x400)
        # Descriptor 0 (offset 0x00): KERNEL32.dll -> VirtualAlloc, LoadLibraryA
        struct.pack_into("<IIIII", rdata, 0x00, 0x2040, 0, 0, 0x2080, 0x2040)
        # Descriptor 1 (offset 0x14): WS2_32.dll -> WSAStartup, connect
        struct.pack_into("<IIIII", rdata, 0x14, 0x2060, 0, 0, 0x2090, 0x2060)
        # Descriptor 2 (null terminator at 0x28..0x3C)
        # Thunks for KERNEL32 at 0x40
        struct.pack_into("<QQQ", rdata, 0x40, 0x20A0, 0x20B4, 0)
        # Thunks for WS2_32 at 0x60
        struct.pack_into("<QQQ", rdata, 0x60, 0x20C8, 0x20DC, 0)
        rdata[0x80 : 0x80 + 13] = b"KERNEL32.dll\x00"
        rdata[0x90 : 0x90 + 11] = b"WS2_32.dll\x00"
        rdata[0xA0 : 0xA0 + 15] = b"\x00\x00VirtualAlloc\x00"
        rdata[0xB4 : 0xB4 + 15] = b"\x00\x00LoadLibraryA\x00"
        rdata[0xC8 : 0xC8 + 13] = b"\x00\x00WSAStartup\x00"
        rdata[0xDC : 0xDC + 10] = b"\x00\x00connect\x00"
        ioc_str = b"https://c2-lab.dfir.example/beacon\x00198.51.100.42\x00"
        rdata[0x120 : 0x120 + len(ioc_str)] = ioc_str

        overlay = b"DFIR_OVERLAY_MARKER:" + b"X" * 96
        dest.write_bytes(hdrs + text + bytes(rdata) + overlay)
        return dest

    # Default: Mach-O 64-bit ARM64
    dest = out_dir / "sample_macos_arm64.macho"
    # LC_SEGMENT_64 (__TEXT + 1 section __text) + LC_LOAD_DYLIB + LC_MAIN
    text_blob = b"\xc0\x03\x5f\xd6" * 64 + b"https://apple-lab.dfir.example/status\x00198.51.100.42\x00"
    dylib_path = b"/usr/lib/libSystem.B.dylib\x00"
    dylib_cmd_sz = ((24 + len(dylib_path) + 7) // 8) * 8
    lc_dylib = struct.pack("<IIIIII", 0x0C, dylib_cmd_sz, 24, 2, 0x00010000, 0x00010000) + dylib_path + b"\x00" * (dylib_cmd_sz - 24 - len(dylib_path))
    lc_main = struct.pack("<IIQQ", 0x80000028, 24, 0x200, 0)
    seg_cmd_sz = 72 + 80
    sizeofcmds = seg_cmd_sz + dylib_cmd_sz + 24
    file_off = 0x200
    hdr = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 3, sizeofcmds, 0x200000, 0)
    lc_seg = (
        struct.pack("<II16sQQQQIIII", 0x19, seg_cmd_sz, b"__TEXT", 0x100000000, 0x4000, file_off, len(text_blob), 5, 5, 1, 0)
        + struct.pack("<16s16sQQIIIIIIII", b"__text", b"__TEXT", 0x100000200, len(text_blob), file_off, 2, 0, 0, 0x80000400, 0, 0, 0)
    )
    prefix = hdr + lc_seg + lc_dylib + lc_main
    prefix += b"\x00" * (file_off - len(prefix))
    dest.write_bytes(prefix + text_blob)
    return dest
