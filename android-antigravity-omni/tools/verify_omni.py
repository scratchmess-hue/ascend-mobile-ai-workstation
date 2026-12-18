"""Real Kotlin 2.3.10 K2 compiler + JUnit 5 verifier for Android Antigravity Omni."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT.parent
TC_KOTLIN = WORKSPACE / ".android_toolchain" / "kotlin"
TC_DEPS = WORKSPACE / ".android_toolchain" / "omni_deps"
ANDROID_JAR = WORKSPACE / ".android_toolchain" / "android-35.jar"
BUILD_OUT = ROOT / ".verify_build"


def compiler_cp() -> str:
    return ":".join(
        str(TC_KOTLIN / j)
        for j in (
            "kotlin-compiler-embeddable.jar",
            "kotlin-stdlib.jar",
            "kotlin-reflect.jar",
            "kotlinx-coroutines-core.jar",
            "annotations.jar",
        )
    )


def base_compile_jars() -> list[str]:
    jars = [
        str(ANDROID_JAR),
        str(TC_KOTLIN / "kotlin-stdlib.jar"),
        str(TC_KOTLIN / "kotlin-reflect.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-core.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-json.jar"),
        str(TC_KOTLIN / "kotlinx-coroutines-core.jar"),
    ]
    if TC_DEPS.exists():
        jars.extend(str(p) for p in sorted(TC_DEPS.glob("*.jar")))
    return jars


def _is_up_to_date(out_jar: Path, src_files: list[str], extra_cp: list[str] | None = None) -> bool:
    if not out_jar.exists():
        return False
    jar_mtime = out_jar.stat().st_mtime
    for f in src_files:
        if Path(f).stat().st_mtime > jar_mtime:
            return False
    for dep in (extra_cp or []):
        p = Path(dep)
        if p.exists() and p.stat().st_mtime > jar_mtime:
            return False
    return True


def compile_kotlin_module(
    name: str,
    src_dir: Path,
    extra_cp: list[str] | None = None,
    use_compose: bool = False,
) -> Path:
    kt_files = sorted(str(p) for p in src_dir.rglob("*.kt"))
    if not kt_files:
        raise RuntimeError(f"No .kt files found for {name} in {src_dir}")
    out_jar = BUILD_OUT / f"{name}.jar"
    out_jar.parent.mkdir(parents=True, exist_ok=True)
    if _is_up_to_date(out_jar, kt_files, extra_cp):
        print(f"[compile] {name} cached -> {out_jar.name}", flush=True)
        return out_jar
    cp = base_compile_jars() + (extra_cp or [])
    cmd = [
        "java",
        "-Xmx1024m",
        "-cp",
        compiler_cp(),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
        "-no-stdlib",
        "-no-reflect",
        "-jvm-target",
        "21",
        f"-Xplugin={TC_KOTLIN / 'kotlin-serialization-plugin.jar'}",
    ]
    if use_compose:
        cmd.append(f"-Xplugin={TC_KOTLIN / 'kotlin-compose-plugin.jar'}")
    cmd.extend(["-classpath", ":".join(cp), "-d", str(out_jar), *kt_files])
    print(f"[compile] {name} ({len(kt_files)} kt files)...", flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr)
        raise RuntimeError(f"Compilation failed for {name}")
    print(f"[compile] {name} OK -> {out_jar.name}", flush=True)
    return out_jar


def run_junit_tests(name: str, test_src_dir: Path, dep_jars: list[str]) -> None:
    kt_files = sorted(str(p) for p in test_src_dir.rglob("*.kt"))
    if not kt_files:
        return
    test_jar = BUILD_OUT / f"{name}-test.jar"
    junit_jar = str(TC_KOTLIN / "junit-console.jar")
    if not _is_up_to_date(test_jar, kt_files, dep_jars):
        cp = base_compile_jars() + dep_jars + [junit_jar]
        cmd = [
            "java",
            "-Xmx1024m",
            "-cp",
            compiler_cp(),
            "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
            "-no-stdlib",
            "-no-reflect",
            "-jvm-target",
            "21",
            f"-Xplugin={TC_KOTLIN / 'kotlin-serialization-plugin.jar'}",
            "-classpath",
            ":".join(cp),
            "-d",
            str(test_jar),
            *kt_files,
        ]
        print(f"[test-compile] {name} ({len(kt_files)} test files)...", flush=True)
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stdout)
            print(res.stderr)
            raise RuntimeError(f"Test compilation failed for {name}")
    else:
        print(f"[test-compile] {name} cached -> {test_jar.name}", flush=True)

    test_stub = WORKSPACE / ".android_toolchain" / "test_stubs" / "android-test-stubs.jar"
    run_cp = [str(test_jar)] + dep_jars + ([str(test_stub)] if test_stub.exists() else []) + [
        str(ANDROID_JAR),
        str(TC_KOTLIN / "kotlin-stdlib.jar"),
        str(TC_KOTLIN / "kotlin-reflect.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-core.jar"),
        str(TC_KOTLIN / "kotlinx-serialization-json.jar"),
        str(TC_KOTLIN / "kotlinx-coroutines-core.jar"),
    ]
    if TC_DEPS.exists():
        run_cp.extend(str(p) for p in sorted(TC_DEPS.glob("*.jar")))
    print(f"[junit] Running {name} tests...", flush=True)
    run_cmd = [
        "java",
        "-jar",
        junit_jar,
        "execute",
        "--class-path",
        ":".join(run_cp),
        "--scan-class-path",
        str(test_jar),
        "--details=summary",
    ]
    run_res = subprocess.run(run_cmd, capture_output=True, text=True)
    print(run_res.stdout)
    if run_res.returncode != 0:
        print(run_res.stderr)
        raise RuntimeError(f"JUnit tests failed for {name}")


def verify_protocols_and_no_todos() -> None:
    proto_dir = ROOT / "protocol"
    schemas = sorted(proto_dir.glob("*.json"))
    assert schemas, "No protocol schemas found"
    for s in schemas:
        json.loads(s.read_text(encoding="utf-8"))
        print(f"[schema] {s.name} valid JSON", flush=True)

    todo_hits: list[str] = []
    for ext in ("*.kt", "*.ts", "*.xml", "*.kts", "*.toml"):
        for f in ROOT.rglob(ext):
            if ".verify_build" in f.parts or "node_modules" in f.parts:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(text.splitlines(), 1):
                if "TODO(" in line or "FIXME" in line or "// TODO" in line:
                    todo_hits.append(f"{f.relative_to(ROOT)}:{idx}: {line.strip()}")
    if todo_hits:
        raise RuntimeError("Found forbidden TODO/FIXME markers:\n" + "\n".join(todo_hits))
    print("[hygiene] Zero TODO/FIXME markers verified.", flush=True)


def main() -> None:
    phase = sys.argv[1] if len(sys.argv) > 1 else "1"
    verify_protocols_and_no_todos()

    app = ROOT / "android-app"
    model_jar = compile_kotlin_module("core-model", app / "core/model/src/main/kotlin")
    run_junit_tests("core-model", app / "core/model/src/test/kotlin", [str(model_jar)])

    sec_jar = compile_kotlin_module(
        "core-security", app / "core/security/src/main/kotlin", [str(model_jar)]
    )
    run_junit_tests(
        "core-security", app / "core/security/src/test/kotlin", [str(model_jar), str(sec_jar)]
    )

    db_jar = compile_kotlin_module(
        "core-database", app / "core/database/src/main/kotlin", [str(model_jar)]
    )
    run_junit_tests(
        "core-database", app / "core/database/src/test/kotlin", [str(model_jar), str(db_jar)]
    )

    built = [str(model_jar), str(sec_jar), str(db_jar)]

    if int(phase) >= 2:
        dc_jar = compile_kotlin_module(
            "core-devicecontrol", app / "core/devicecontrol/src/main/kotlin", built
        )
        built.append(str(dc_jar))
        run_junit_tests("core-devicecontrol", app / "core/devicecontrol/src/test/kotlin", built)

    if int(phase) >= 3:
        brain_jar = compile_kotlin_module(
            "core-brain", app / "core/brain/src/main/kotlin", built
        )
        built.append(str(brain_jar))
        run_junit_tests("core-brain", app / "core/brain/src/test/kotlin", built)

        platform_jar = compile_kotlin_module(
            "feature-platform", app / "feature/platform/src/main/kotlin", built,
            use_compose=any("compose" in p.read_text(errors="ignore") for p in (app / "feature/platform/src/main/kotlin").rglob("*.kt"))
        )
        run_junit_tests("feature-platform", app / "feature/platform/src/test/kotlin", built + [str(platform_jar)])

    if int(phase) >= 4:
        rt_jar = compile_kotlin_module(
            "core-runtime", app / "core/runtime/src/main/kotlin", built
        )
        built.append(str(rt_jar))
        run_junit_tests("core-runtime", app / "core/runtime/src/test/kotlin", built)

    if int(phase) >= 5:
        ag_jar = compile_kotlin_module(
            "core-agent", app / "core/agent/src/main/kotlin", built
        )
        built.append(str(ag_jar))
        run_junit_tests("core-agent", app / "core/agent/src/test/kotlin", built)

    if int(phase) >= 6:
        ds_jar = compile_kotlin_module(
            "core-designsystem", app / "core/designsystem/src/main/kotlin", built, use_compose=True
        )
        built.append(str(ds_jar))

        orbit_jar = compile_kotlin_module(
            "feature-orbit", app / "feature/orbit/src/main/kotlin", built, use_compose=True
        )
        built.append(str(orbit_jar))

        artifacts_jar = compile_kotlin_module(
            "feature-artifacts", app / "feature/artifacts/src/main/kotlin", built, use_compose=True
        )
        built.append(str(artifacts_jar))

        preview_jar = compile_kotlin_module(
            "feature-preview", app / "feature/preview/src/main/kotlin", built, use_compose=True
        )
        built.append(str(preview_jar))

        # Include feature-platform (AppFunctions + Glance Widgets + Notifications + Assistant)
        built_with_platform = built + [str(BUILD_OUT / "feature-platform.jar")]
        compile_kotlin_module(
            "app-shell", app / "app/src/main/kotlin", built_with_platform, use_compose=True
        )

    print(f"=== PHASE {phase} VERIFICATION PASSED 100% ===")


if __name__ == "__main__":
    main()
