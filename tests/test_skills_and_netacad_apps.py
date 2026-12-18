import subprocess
import zipfile
from pathlib import Path

WORKSPACE = Path("/data/user/0/com.vscodroid/files/projects")
TOOLCHAIN = WORKSPACE / ".android_toolchain"


def _verify_apk_signature(apk_path: Path) -> None:
    assert apk_path.exists(), f"Missing APK: {apk_path}"
    assert apk_path.stat().st_size > 20_000, f"APK unexpectedly small: {apk_path}"
    apksig_jar = TOOLCHAIN / "apksig.jar"
    probe_dir = WORKSPACE / "netacad-ciscou-pro" / "build" / "sig_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe_java = probe_dir / "SigVerifyProbe.java"
    probe_java.write_text(
        """
import com.android.apksig.ApkVerifier;
import java.io.File;
public class SigVerifyProbe {
    public static void main(String[] args) throws Exception {
        ApkVerifier.Result res = new ApkVerifier.Builder(new File(args[0]))
            .setMinCheckedPlatformVersion(28).build().verify();
        if (!res.isVerified() || !res.isVerifiedUsingV3Scheme() || !res.getErrors().isEmpty() || !res.getWarnings().isEmpty()) {
            System.err.println("SIG_FAIL verified=" + res.isVerified() + " v3=" + res.isVerifiedUsingV3Scheme() + " errors=" + res.getErrors());
            System.exit(1);
        }
        System.out.println("SIG_VERIFIED_V2_V3");
    }
}
""".strip()
    )
    subprocess.run(["javac", "-cp", str(apksig_jar), "-d", str(probe_dir), str(probe_java)], check=True)
    res = subprocess.run(
        ["java", "-cp", f"{probe_dir}:{apksig_jar}", "SigVerifyProbe", str(apk_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "SIG_VERIFIED_V2_V3" in res.stdout


def _check_zip_alignment_and_contents(apk_path: Path, required_entries: list[str]) -> None:
    with zipfile.ZipFile(apk_path, "r") as zf:
        names = set(zf.namelist())
        for req in required_entries:
            assert req in names, f"{apk_path.name} missing entry: {req}"
        info = zf.getinfo("resources.arsc")
        assert info.compress_type == zipfile.ZIP_STORED, "resources.arsc must be STORED"
        # Verify 4-byte alignment of resources.arsc data start
        raw = apk_path.read_bytes()
        lho = info.header_offset
        fn_len = int.from_bytes(raw[lho + 26 : lho + 28], "little")
        ex_len = int.from_bytes(raw[lho + 28 : lho + 30], "little")
        data_off = lho + 30 + fn_len + ex_len
        assert data_off % 4 == 0, f"resources.arsc offset {data_off} not 4-byte aligned"

        manifest = zf.read("AndroidManifest.xml")
        manifest_text = manifest.decode("utf-16le", errors="ignore")
        assert ":incognito" in manifest_text, "Missing :incognito isolated process in binary manifest"
        assert "IncognitoLabActivity" in manifest_text, "Missing IncognitoLabActivity in binary manifest"
        assert "MainActivity" in manifest_text, "Missing MainActivity in binary manifest"


def test_cloud_skills_apk_and_compliance():
    root = WORKSPACE / "cloud-skills-studio"
    apk = root / "dist" / "Cloud-Skills-Lab-Studio-v1.1.0.apk"
    _verify_apk_signature(apk)
    _check_zip_alignment_and_contents(
        apk,
        [
            "AndroidManifest.xml",
            "classes.dex",
            "resources.arsc",
            "res/mipmap-xxxhdpi/ic_launcher.png",
            "assets/skills_bridge.js",
        ],
    )
    for rel in [
        "settings.gradle.kts",
        "build.gradle.kts",
        "app/build.gradle.kts",
        "app/proguard-rules.pro",
        "app/src/main/AndroidManifest.xml",
        "app/src/main/res/values/strings.xml",
        "app/src/main/res/xml/network_security_config.xml",
        "PRIVACY_POLICY.md",
        "PLAY_STORE_AUDIT.md",
    ]:
        assert (root / rel).exists(), f"Missing Play Store / Gradle file: {rel}"


def test_netacad_pro_apk_and_compliance():
    root = WORKSPACE / "netacad-ciscou-pro"
    apk = root / "dist" / "NetAcad-CiscoU-Pro-v1.1.0.apk"
    _verify_apk_signature(apk)
    _check_zip_alignment_and_contents(
        apk,
        [
            "AndroidManifest.xml",
            "classes.dex",
            "resources.arsc",
            "res/mipmap-xxxhdpi/ic_launcher.png",
            "assets/netacad_bridge.js",
            "assets/packet_studio.html",
            "assets/packet_engine.js",
        ],
    )
    for rel in [
        "settings.gradle.kts",
        "build.gradle.kts",
        "app/build.gradle.kts",
        "app/proguard-rules.pro",
        "app/src/main/AndroidManifest.xml",
        "app/src/main/res/values/strings.xml",
        "app/src/main/res/xml/network_security_config.xml",
        "PRIVACY_POLICY.md",
        "PLAY_STORE_AUDIT.md",
    ]:
        assert (root / rel).exists(), f"Missing Play Store / Gradle file: {rel}"


def test_packet_engine_and_bridges_via_node():
    res = subprocess.run(
        ["node", str(WORKSPACE / "tests" / "test_packet_engine.mjs")],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "ALL_PACKET_ENGINE_AND_BRIDGE_TESTS_PASSED" in res.stdout


def test_subnet_calculator_java_logic():
    classes_dir = WORKSPACE / "netacad-ciscou-pro" / "build" / "classes"
    android_jar = TOOLCHAIN / "android-35.jar"
    probe_dir = WORKSPACE / "netacad-ciscou-pro" / "build" / "unit_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe_java = probe_dir / "SubnetProbe.java"
    probe_java.write_text(
        """
import com.netacad.ciscoupro.SubnetCalculatorDialog;
public class SubnetProbe {
    public static void main(String[] args) {
        String out = SubnetCalculatorDialog.computeCidr("192.168.10.42/26");
        if (!out.contains("192.168.10.0/26") || !out.contains("255.255.255.192")
            || !out.contains("192.168.10.63") || !out.contains("62 host(s)")) {
            System.err.println("Unexpected CIDR output:\\n" + out);
            System.exit(1);
        }
        System.out.println("SUBNET_PROBE_OK");
    }
}
""".strip()
    )
    subprocess.run(
        ["javac", "-cp", f"{classes_dir}:{android_jar}", "-d", str(probe_dir), str(probe_java)],
        check=True,
    )
    res = subprocess.run(
        ["java", "-cp", f"{probe_dir}:{classes_dir}:{android_jar}", "SubnetProbe"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "SUBNET_PROBE_OK" in res.stdout
