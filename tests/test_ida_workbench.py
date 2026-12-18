"""End-to-end verification for IDA Reverse Engineering Workbench, Polyglot Compilers, Decoders & MCP."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
sys.path.insert(0, str(WORKSPACE / "tools" / "ida-workbench"))

import re_engine  # noqa: E402

PC_ROOT = Path("/data/data/com.vscodroid/pc")
EXT_DIR = Path.home() / ".vscodroid" / "extensions"
MCP_SERVER = WORKSPACE / "tools" / "ida-workbench" / "mcp_server.mjs"
WEB_SERVER = WORKSPACE / "tools" / "ida-workbench" / "workbench_server.mjs"


def test_toolchains_and_tcbin_wrappers() -> None:
    manifest_path = PC_ROOT / "toolchain_manifest.json"
    assert manifest_path.is_file(), "toolchain_manifest.json missing"
    inv = re_engine.toolchain_inventory()
    for tool in ("rustc", "cargo", "go", "zig", "tcc", "nasm", "r2", "rizin", "gdb", "lldb", "jadx", "apktool", "procyon-decompiler", "wasmtime", "wat2wasm", "wasm2c", "yara", "binwalk", "upx", "patchelf", "qemu-x86_64", "ffmpeg", "protoc", "jq"):
        assert tool in inv["tools"], f"Missing tool: {tool}"

    # Verify Antigravity's direct shell PATH (tcbin) runs them without Permission denied
    for cmd in (
        ["clang", "--version"],
        ["rustc", "--version"],
        ["go", "version"],
        ["zig", "version"],
        ["r2", "-v"],
        ["nasm", "-v"],
        ["wasmtime", "--version"],
        ["qemu-x86_64", "--version"],
    ):
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        assert res.returncode == 0, f"{cmd} failed: {res.stdout}\n{res.stderr}"


def test_polyglot_compile_and_run_all_languages() -> None:
    cases = [
        ("c", '#include <stdio.h>\nint main(){printf("C_OK\\n");return 0;}', "C_OK"),
        ("tcc", '#include <stdio.h>\nint main(){printf("TCC_OK\\n");return 0;}', "TCC_OK"),
        ("cpp", '#include <iostream>\nint main(){std::cout<<"CPP_OK\\n";return 0;}', "CPP_OK"),
        ("rust", 'fn main(){println!("RUST_OK");}', "RUST_OK"),
        ("go", 'package main\nimport "fmt"\nfunc main(){fmt.Println("GO_OK")}', "GO_OK"),
        ("zig", 'const std=@import("std");\npub fn main()!void{std.debug.print("ZIG_OK\\n",.{});}', "ZIG_OK"),
        (
            "nasm_x86_64",
            'global _start\nsection .data\nmsg db "NASM_X64_OK",10\nsection .text\n_start:\nmov rax,1\nmov rdi,1\nmov rsi,msg\nmov rdx,12\nsyscall\nmov rax,60\nxor rdi,rdi\nsyscall',
            "NASM_X64_OK",
        ),
        (
            "wat",
            '(module (import "wasi_snapshot_preview1" "fd_write" (func $w (param i32 i32 i32 i32) (result i32))) (memory (export "memory") 1) (data (i32.const 8) "WASM_OK\\n") (func (export "_start") (i32.store (i32.const 0) (i32.const 8)) (i32.store (i32.const 4) (i32.const 8)) (drop (call $w (i32.const 1) (i32.const 0) (i32.const 1) (i32.const 200)))))',
            "WASM_OK",
        ),
        ("lua", 'print("LUA_OK")', "LUA_OK"),
        ("luajit", 'print("LUAJIT_OK")', "LUAJIT_OK"),
        ("java", 'public class Main{public static void main(String[] a){System.out.println("JAVA_OK");}}', "JAVA_OK"),
        ("kotlin", 'fun main(){println("KOTLIN_OK")}', "KOTLIN_OK"),
    ]
    for lang, code, expected in cases:
        res = re_engine.compile_and_run(lang, code)
        assert res["ok"], f"{lang} failed: {res}"
        assert expected in res["stdout"] or expected in res["stderr"], f"{lang} unexpected output: {res}"


def test_ida_analysis_disasm_decompile_cfg_hex_scan() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        c_code = r"""
#include <stdio.h>
__attribute__((noinline)) int secret_calc(int a, int b) {
    int acc = 0;
    for (int i = 0; i < b; i++) {
        if ((i & 1) == 0) acc += (a ^ 0x55);
        else acc += (b * 3) - i;
    }
    return acc;
}
int main(void) {
    printf("secret=%d\n", secret_calc(42, 7));
    return 0;
}
"""
        comp = re_engine.compile_and_run("c", c_code, keep_dir=td_path)
        assert comp["ok"]
        bin_path = Path(comp["binaryPath"])
        assert bin_path.is_file()

        # Verify pc-run helper works on compiled Android ELF
        pc_run = subprocess.run(["pc-run", str(bin_path)], capture_output=True, text=True, timeout=20)
        assert pc_run.returncode == 0
        assert "secret=" in pc_run.stdout

        an = re_engine.analyze_binary(bin_path)
        assert an["ok"] and an["functionCount"] >= 2
        fn_names = [f["name"] for f in an["functions"]]
        assert any("secret_calc" in n or "main" in n for n in fn_names), fn_names

        dis = re_engine.disassemble_function(bin_path, "sym.secret_calc")
        assert dis["ok"] and dis["text"].strip()

        dec = re_engine.decompile_function(bin_path, "sym.secret_calc")
        assert dec["ok"] and len(dec["code"]) > 10

        cfg = re_engine.get_cfg(bin_path, "sym.secret_calc")
        assert cfg["ok"] and len(cfg["blocks"]) >= 2

        hx = re_engine.hex_dump(bin_path, 0, 64)
        assert hx["ok"] and "7f 45 4c 46" in hx["rows"][0]["hex"]

        sc = re_engine.scan_signatures(bin_path)
        assert sc["ok"]


def test_decoders_asm_and_unicorn_emulation() -> None:
    # Protobuf raw without schema: field 1 varint 150, field 2 string "Antigravity"
    pb = re_engine.decode_payload("protobuf", "089601120b416e746967726176697479", "hex")
    assert pb["ok"] and pb["fields"][0]["uint"] == 150 and pb["fields"][1]["utf8"] == "Antigravity"

    # ASN.1 DER SEQUENCE { INTEGER 42, UTF8String "OK" }
    asn = re_engine.decode_payload("asn1", "300702012a0c024f4b", "hex")
    assert asn["ok"] and asn["tree"][0]["children"][0]["int"] == 42 and asn["tree"][0]["children"][1]["text"] == "OK"

    # CBOR & MessagePack
    import cbor2, umsgpack
    cb = re_engine.decode_payload("cbor", cbor2.dumps({"tool": "ida", "v": 2}).hex(), "hex")
    assert cb["ok"] and cb["decoded"]["tool"] == "ida"
    mp = re_engine.decode_payload("msgpack", umsgpack.packb({"arch": "arm64"}).hex(), "hex")
    assert mp["ok"] and mp["decoded"]["arch"] == "arm64"

    # XOR brute force
    cipher = bytes(b ^ 0x37 for b in b"FLAG{ANTIGRAVITY_RE}").hex()
    xr = re_engine.decode_payload("xor_bruteforce", cipher, "hex")
    assert xr["ok"] and any("FLAG{ANTIGRAVITY_RE}" in c["text"] for c in xr["candidates"])

    # Assemble + Disassemble + Emulate ARM64 via Unicorn
    asm = re_engine.assemble_code("arm64", "mov x0, 21\nadd x0, x0, x0")
    assert asm["ok"] and len(asm["hex"]) == 16
    dis = re_engine.disasm_bytes("arm64", asm["hex"])
    assert dis["ok"] and "add" in dis["text"].lower()
    emu = re_engine.emulate_unicorn("arm64", asm["hex"])
    assert emu["ok"] and int(emu["registers"]["X0"], 16) == 42


def test_vscode_extensions_mcp_and_ui_server() -> None:
    assert (EXT_DIR / "local.ida-workbench-1.0.0" / "extension.js").is_file()
    for prefix in ("golang.go-", "ziglang.vscode-zig-", "ms-vscode.hexeditor-", "rust-lang.rust-analyzer-"):
        assert any(EXT_DIR.glob(prefix + "*")), f"Missing VS Code extension {prefix}*"

    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "re_decode_payload", "arguments": {"mode": "protobuf", "data": "089601120b416e746967726176697479", "inputFormat": "hex"}}},
    ]
    out = subprocess.run(
        ["node", str(MCP_SERVER)],
        input="\n".join(json.dumps(m) for m in msgs) + "\n",
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout
    by_id = {r["id"]: r for r in (json.loads(line) for line in out.splitlines() if line.strip())}
    tools = {t["name"] for t in by_id[2]["result"]["tools"]}
    assert {"re_analyze_binary", "re_decompile", "re_cfg_graph", "re_unicorn_emulate", "polyglot_compile_run"} <= tools
    pb_res = json.loads(by_id[3]["result"]["content"][0]["text"])
    assert pb_res["fields"][1]["utf8"] == "Antigravity"

    # Spin up workbench HTTP UI briefly and verify HTTP 200 & zero external CDNs
    proc = subprocess.Popen(
        ["node", str(WEB_SERVER)],
        env=dict(os.environ, IDA_WORKBENCH_PORT="18794"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        for _ in range(25):
            try:
                with urllib.request.urlopen("http://127.0.0.1:18794/api/health", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                import time
                time.sleep(0.15)
        html = urllib.request.urlopen("http://127.0.0.1:18794/", timeout=3).read().decode("utf-8")
        assert "IDA // Polyglot Studio" in html
        assert not any(bad in html.lower() for bad in ('src="http', "src='http", 'href="http', "href='http"))
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_quantum_aiml_proot_and_adb() -> None:
    sys.path.insert(0, str(WORKSPACE / "tools" / "ida-workbench"))
    import quantum_ml_lab  # noqa: E402
    import proot_linux  # noqa: E402

    # 1. Quantum simulator: Bell entanglement entropy = 1.0, Grover target, VQE, noisy density matrix, OpenQASM
    bell = quantum_ml_lab.run_quantum_algorithm("bell", shots=256)
    assert bell["ok"] and abs(bell["entanglementEntropyBits"] - 1.0) < 1e-4

    bv = quantum_ml_lab.run_quantum_algorithm("bernstein_vazirani", target="1011", shots=128)
    assert bv["ok"] and next(iter(bv["counts"])).startswith("1011")

    grover = quantum_ml_lab.run_quantum_algorithm("grover", target="101", shots=256)
    assert grover["ok"] and next(iter(grover["counts"])) == "101"

    vqe = quantum_ml_lab.run_quantum_algorithm("vqe")
    assert vqe["ok"] and abs(vqe["vqeEnergy"] - (-1.5)) < 0.15

    qasm = quantum_ml_lab.parse_qasm('OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[2];\ncreg c[2];\nh q[0];\ncx q[0],q[1];\n').run(shots=128, depolarizing_noise=0.02)
    assert qasm["ok"] and qasm["entanglementEntropyBits"] > 0.0

    # 2. AI/ML stack: NEON MLP + native PyTorch + ONNX Runtime + TFLite + llama-cli
    inv = quantum_ml_lab.ai_ml_inventory()
    assert inv["ok"] and inv["venvModules"]["tinygrad"] and inv["venvModules"]["openqasm3"]
    assert "ERR" not in str(inv["nativeAndroidAiModules"].get("torch", "ERR"))
    assert "ERR" not in str(inv["nativeAndroidAiModules"].get("onnxruntime", "ERR"))
    assert inv["llamaCpp"]

    mlp = quantum_ml_lab.ml_train_demo("mlp_xor", epochs=500)
    assert mlp["ok"] and mlp["accuracy"] == 1.0

    pt = quantum_ml_lab.ml_train_demo("pytorch_cnn")
    assert pt["ok"] and pt["accuracy"] >= 0.7

    # 3. PRoot Linux FHS & ADB availability
    st = proot_linux.system_agent_status()
    assert st["prootInstalled"] and st["adbAvailable"]
    pr = proot_linux.run_in_proot("ls /usr/bin/r2 /workspace/GEMINI.md && pwd")
    assert pr["ok"] and "/workspace" in pr["stdout"], pr

