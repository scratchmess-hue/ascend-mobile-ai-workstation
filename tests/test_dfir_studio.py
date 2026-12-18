"""End-to-end verification tests for Pocket DFIR Studio (Adreno 710 GPU + ARMv8 CPU)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from dfir_studio.android_triage import analyze_apk_archive
from dfir_studio.app import app
from dfir_studio.carver import analyze_binary_image
from dfir_studio.gpu_engine import get_gpu_engine
from dfir_studio.image_forensics import analyze_image
from dfir_studio.sample_case import generate_demo_case
from dfir_studio.sqlite_forensics import analyze_sqlite_database


def test_adreno_gpu_engine_available() -> None:
    eng = get_gpu_engine()
    assert eng.available is True
    assert "Adreno" in eng.info["renderer"]


def test_full_dfir_pipeline(tmp_path: Path) -> None:
    case = generate_demo_case(tmp_path / "case")
    files = case["files"]

    # 1. GPU entropy + file carving + CPU comparison
    carve = analyze_binary_image(files["disk_image"], carve_out_dir=tmp_path / "carved", run_cpu_compare=True)
    assert carve["carving"]["total_carved"] >= 4
    carved_types = {a["type"] for a in carve["carving"]["artifacts"]}
    assert {"PDF", "PNG", "SQLITE3", "ZIP_APK"}.issubset(carved_types)
    assert len(carve["hidden_containers"]) >= 1
    assert any(h["in_unallocated_space"] for h in carve["hidden_containers"])
    assert carve["benchmark"]["max_entropy_diff"] < 1e-4

    # 2. GPU image forensics: LSB stego + splice detection + trailing bytes
    img = analyze_image(files["suspect_photo"], include_preview_uris=True)
    assert img["steganography"]["stego_detected"] is True
    assert "VAULT_OFFSET=0x700000" in (img["steganography"]["extracted_lsb_payload"] or "")
    assert img["splice_analysis"]["anomalous_tile_count"] >= 1
    assert any(c["chunk"] == "TRAILING_AFTER_IEND" for c in img["metadata_chunks"])
    assert img["previews"]["lsb_plane_uri"].startswith("data:image/png;base64,")

    # 3. SQLite B-tree / freelist / WAL deleted-record recovery
    sql = analyze_sqlite_database(files["sqlite_db"])
    assert sql["recovered_deleted_count"] >= 4
    recovered_blob = "\n".join(r["text"] for r in sql["recovered_deleted"])
    assert "DELETED_SECRET" in recovered_blob or "DELETED_FREELIST_PAYLOAD" in recovered_blob

    # 4. Android APK static + GPU entropy triage
    apk = analyze_apk_archive(files["sample_apk"])
    assert "android.permission.READ_SMS" in apk["permissions"]
    assert any("198.51.100.42" in u for u in apk["iocs"]["urls"])
    assert any(e["packed_suspect"] for e in apk["native_libs"])
    assert apk["risk_score"] >= 50


def test_fastapi_endpoints() -> None:
    client = TestClient(app)
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "ALT Gemini" in r_home.text

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    assert r_status.json()["gpu"]["available"] is True

    r_demo = client.post("/api/demo/run?cpu_compare=false")
    assert r_demo.status_code == 200
    data = r_demo.json()
    assert len(data["timeline"]) >= 5


def test_studio_editor_and_packet_crafter_endpoints() -> None:
    client = TestClient(app)
    assert client.post("/api/demo/run?cpu_compare=false").status_code == 200

    # 1. GPU Image Editor: pixelate + strip metadata + scrub LSB
    r_img = client.post(
        "/api/editor/image",
        json={
            "brightness": 0.1,
            "contrast": 1.2,
            "sharpen": 0.5,
            "redact_mode": "pixelate",
            "redact_box": [190, 75, 84, 74],
            "strip_metadata": True,
            "lsb_action": "scrub",
        },
    )
    assert r_img.status_code == 200
    ed = r_img.json()
    assert ed["source_sha256"] != ed["derived_sha256"]
    assert ed["recheck"]["steganography"]["extracted_lsb_payload"] is None
    assert ed["recheck"]["metadata_chunks"] == []

    # 2. GPU Image Editor: embed custom LSB payload and verify round-trip detection
    r_emb = client.post(
        "/api/editor/image",
        json={"lsb_action": "embed", "lsb_payload": "LAB_WATERMARK_2026"},
    )
    assert r_emb.status_code == 200
    assert r_emb.json()["recheck"]["steganography"]["extracted_lsb_payload"] == "LAB_WATERMARK_2026"

    # 3. Binary Hex Viewer & Non-Destructive Byte Patcher
    r_hex = client.get("/api/editor/hex?offset=1703936&length=64")
    assert r_hex.status_code == 200
    assert "%PDF" in r_hex.json()["rows"][0]["ascii"]

    r_patch = client.post(
        "/api/editor/hex/patch",
        json={"offset": "0x1a0000", "ascii_text": "REDACTED"},
    )
    assert r_patch.status_code == 200
    pdat = r_patch.json()
    assert pdat["bytes_modified"] == 8
    assert pdat["source_sha256"] != pdat["derived_sha256"]
    assert "REDACTED" in pdat["hex_view"]["rows"][0]["ascii"]

    # 4. SQLite Working-Copy Editor: VACUUM purges deleted freelist slack
    r_vac = client.post("/api/editor/sqlite", json={"operation": "vacuum"})
    assert r_vac.status_code == 200
    assert r_vac.json()["forensic_report"]["recovered_deleted_count"] == 0

    # 5. Case Notes & Markdown Report Export
    assert client.post("/api/editor/journal", json={"notes": "Verified GPU redaction + PCAP."}).status_code == 200
    r_md = client.get("/api/editor/report.md")
    assert r_md.status_code == 200
    assert "Verified GPU redaction + PCAP." in r_md.text

    # 6. Packet Crafter & PCAP Threat-Hunting + Anonymizer
    r_craft = client.post(
        "/api/pcap/craft",
        json={
            "protocol": "DNS",
            "src_ip": "192.168.1.50",
            "dst_ip": "8.8.8.8",
            "dst_port": 53,
            "dns_query": "a9f8e7d6c5b4a3928170ffeeddccbbaa1234.exfil.test",
            "repeat": 1,
            "clear_buffer": True,
            "save_pcap": True,
        },
    )
    assert r_craft.status_code == 200
    assert r_craft.json()["analysis"]["total_packets"] == 1
    assert len(r_craft.json()["analysis"]["dns_tunnel_alerts"]) == 1

    r_scen = client.post("/api/pcap/scenario?scenario=beacon_and_dns_tunnel")
    assert r_scen.status_code == 200
    scen = r_scen.json()["analysis"]
    assert len(scen["beacon_alerts"]) >= 1
    assert len(scen["dns_tunnel_alerts"]) >= 5

    r_anon = client.post("/api/pcap/anonymize", json={"replace_src_ip": "10.9.9.1", "replace_dst_ip": "10.9.9.2"})
    assert r_anon.status_code == 200
    assert r_anon.json()["packets_rewritten"] == scen["total_packets"]
    assert r_anon.json()["analysis"]["packets"][0]["src"].startswith("10.9.9.1")


def test_metadata_studio_radio_5g_and_offline_ai() -> None:
    client = TestClient(app)

    # 1. Dedicated Metadata Editor Studio (Lossless JPEG EXIF + GPS edit & GPS-only strip)
    r_samp = client.post("/api/metadata/sample?kind=jpeg")
    assert r_samp.status_code == 200
    meta = r_samp.json()
    assert meta["format"] == "JPEG"
    assert meta["fields"]["Make"] == "Motorola"
    assert abs(meta["gps"]["latitude"] - 27.7172) < 0.01

    # Strip GPS ONLY while preserving Make/Model
    r_strip_gps = client.post("/api/metadata/edit", json={"strip_gps_only": True})
    assert r_strip_gps.status_code == 200
    res_gps = r_strip_gps.json()
    assert res_gps["after"]["gps"]["latitude"] is None
    assert res_gps["after"]["fields"]["Make"] == "Motorola"

    # Edit custom EXIF fields
    r_edit = client.post(
        "/api/metadata/edit",
        json={"fields": {"Make": "Motorola", "Artist": "Verified DFIR Lab", "Comment": "Sanitized Copy"}},
    )
    assert r_edit.status_code == 200
    assert r_edit.json()["after"]["fields"]["Artist"] == "Verified DFIR Lab"

    # 2. Live 2G-5G & eSIM Radio Lab + 3GPP 5G NR PHY DSP + Bugreport Parser
    r_radio = client.get("/api/radio/state")
    assert r_radio.status_code == 200
    rd = r_radio.json()
    assert len(rd["slots"]) >= 2
    assert "baseband" in rd

    r_nr = client.post(
        "/api/radio/nr-sim",
        json={"scs_khz": 30, "bandwidth_mhz": 100, "modulation": "64QAM", "snr_db": 26, "multipath_taps": 2},
    )
    assert r_nr.status_code == 200
    nr = r_nr.json()
    assert nr["est_throughput_mbps"] > 50.0
    assert len(nr["iq_points"]) >= 100
    assert len(nr["psd_db"]) >= 64

    # Synthetic Android bugreport radio snippet parse
    mock_dump = (
        b"CellInfoNr:{mCellIdentity=CellIdentityNr:{pci=412 nrarfcn=632628 mcc=429 mnc=01} ssRsrp=-84 ssRsrq=-9 ssSinr=18}\n"
        b"CellInfoGsm:{pci=0 ci=12345}\n"
        b"EuiccManager: active eSIM slot=1\n"
    )
    r_br = client.post("/api/radio/bugreport", headers={"X-Filename": "mock_bugreport.txt"}, content=mock_dump)
    assert r_br.status_code == 200
    br = r_br.json()
    assert len(br["nr_5g_cells"]) == 1
    assert len(br["gsm_2g_cells"]) == 1
    assert len(br["security_flags"]) >= 1

    # 3. Offline Local AI Helper (Java 25 NEON GGUF load + chat + unload)
    r_mk = client.post("/api/ai/selftest-model")
    assert r_mk.status_code == 200
    fname = r_mk.json()["created"]

    r_load = client.post("/api/ai/load", json={"filename": fname})
    assert r_load.status_code == 200
    assert r_load.json()["loaded"] is True
    assert r_load.json()["meta"]["simd_lanes"] >= 4

    r_chat = client.post("/api/ai/chat", json={"prompt": "hello dfir 5g", "max_tokens": 12, "temperature": 0.2})
    assert r_chat.status_code == 200
    assert r_chat.json()["status"] == "ok"
    assert r_chat.json()["generated_tokens"] >= 1

    assert client.post("/api/ai/unload").status_code == 200


def test_pcap_tls_ja3_tcp_streams_and_crypto_decoder() -> None:
    client = TestClient(app)

    # 1. Upgraded PCAP scenario: TLS SNI/JA3 + HTTP sessions + TCP stream reassembly + flow summary
    r_sc = client.post("/api/pcap/scenario?scenario=beacon_and_dns_tunnel")
    assert r_sc.status_code == 200
    a = r_sc.json()["analysis"]
    assert len(a["tls_sessions"]) >= 3
    assert any(t["sni"] == "sync-relay.darkrelay.example" and len(t["ja3_hash"]) == 32 for t in a["tls_sessions"])
    assert len(a["http_messages"]) >= 2
    assert any(m["kind"] == "response" and m["method_or_status"] == "200" for m in a["http_messages"])
    assert len(a["tcp_streams"]) >= 2
    assert any("cadence_sec" in s["ascii_preview"] for s in a["tcp_streams"])
    assert len(a["flow_summary"]) >= 3

    # 2. Hardware-accelerated AES-256-GCM + ChaCha20-Poly1305 roundtrip
    for alg in ("aes-256-gcm", "chacha20-poly1305"):
        r_enc = client.post("/api/crypto/encrypt", json={"plaintext": "Authorized DFIR test!", "passphrase": "secret-pass", "algorithm": alg})
        assert r_enc.status_code == 200
        env = r_enc.json()["envelope_b64"]
        r_dec = client.post("/api/crypto/decrypt", json={"envelope_b64": env, "passphrase": "secret-pass"})
        assert r_dec.status_code == 200
        assert r_dec.json()["plaintext_utf8"] == "Authorized DFIR test!"

    # 3. CyberChef-style decoder & JWT inspector
    r_b64 = client.post("/api/crypto/decode", json={"operation": "b64_decode", "text": "UG9ja2V0IERGSVIgU3R1ZGlv"})
    assert r_b64.status_code == 200
    assert r_b64.json()["output_text"] == "Pocket DFIR Studio"

    r_xor = client.post("/api/crypto/decode", json={"operation": "xor_known_key", "text": "HELLO", "key": "0x20"})
    assert r_xor.status_code == 200
    assert r_xor.json()["output_text"] == "hello"

    r_hash = client.post("/api/crypto/decode", json={"operation": "multi_hash", "text": "abc"})
    assert r_hash.status_code == 200
    assert len(r_hash.json()["hashes"]["sha256"]) == 64

    r_jwt = client.post(
        "/api/crypto/jwt",
        json={"token": "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJ0ZXN0IiwiZXhwIjoxMDAwMDAwMDAwfQ."},
    )
    assert r_jwt.status_code == 200
    assert len(r_jwt.json()["warnings"]) >= 2  # alg=none + expired


def test_binary_inspector_esim_5g_correlator_and_hybrid_copilot() -> None:
    client = TestClient(app)

    # 1. Static Binary Inspector: ELF64, PE32+ (with Imports & Imphash), Mach-O ARM64
    r_elf = client.post("/api/binary/sample?kind=elf")
    assert r_elf.status_code == 200
    elf = r_elf.json()
    assert elf["format"] == "ELF"
    assert elf["arch"] == "AArch64 (ARM64)"
    assert elf["hardening"]["PIE"] is True
    assert elf["hardening"]["NX"] is True
    assert any(s["suspicious"] for s in elf["sections"])

    r_pe = client.post("/api/binary/sample?kind=pe")
    assert r_pe.status_code == 200
    pe = r_pe.json()
    assert pe["format"] == "PE32+"
    assert "KERNEL32.dll" in pe["libraries"]
    assert "WS2_32.dll" in pe["libraries"]
    assert pe["imphash"] is not None and len(pe["imphash"]) == 32
    assert pe["overlay_bytes"] > 64

    r_macho = client.post("/api/binary/sample?kind=macho")
    assert r_macho.status_code == 200
    mo = r_macho.json()
    assert mo["format"] == "Mach-O"
    assert mo["arch"] == "ARM64"
    assert "/usr/lib/libSystem.B.dylib" in mo["libraries"]

    # 2. 5G NR-ARFCN Decoder + GSMA SGP.22 eSIM LPA & ISO-7064 Mod-97-10 EID Validation
    r_arfcn = client.get("/api/radio/arfcn?nrarfcn=632628")
    assert r_arfcn.status_code == 200
    ar = r_arfcn.json()
    assert abs(ar["frequency_mhz"] - 3489.42) < 0.05
    assert any(b["band"] == "n78" for b in ar["matching_bands"])

    r_esim = client.post(
        "/api/radio/esim",
        json={
            "activation_code": "LPA:1$smdp.gsma-lab.example$MATCH-2026-5G-TEST$1.3.6.1.4.1.31746$0",
            "eid": "89033023426200000000005432109832",
        },
    )
    assert r_esim.status_code == 200
    es = r_esim.json()
    assert es["activation"]["smdp_plus_address"] == "smdp.gsma-lab.example"
    assert es["eid_analysis"]["mod97_checksum_valid"] is True
    assert "Thales" in es["eid_analysis"]["eum_vendor"]

    # Bad EID check digit must be flagged
    r_bad_eid = client.post("/api/radio/esim", json={"eid": "89033023426200000000005432109899"})
    assert r_bad_eid.status_code == 200
    assert r_bad_eid.json()["eid_analysis"]["mod97_checksum_valid"] is False

    r_aud = client.get("/api/radio/audit")
    assert r_aud.status_code == 200
    assert r_aud.json()["total_checks"] >= 3

    # 3. Hybrid Offline AI Copilot (Tool Execution + Cross-Artifact IOC Correlation + Reports)
    r_cop_demo = client.post("/api/ai/copilot", json={"prompt": "run demo"})
    assert r_cop_demo.status_code == 200
    assert r_cop_demo.json()["status"] == "ok"
    assert any(a["action"] == "run_demo" for a in r_cop_demo.json()["actions_executed"])

    r_cop_pcap = client.post("/api/ai/copilot", json={"prompt": "pcap scenario"})
    assert r_cop_pcap.status_code == 200

    r_cop_pe = client.post("/api/ai/copilot", json={"prompt": "inspect pe"})
    assert r_cop_pe.status_code == 200

    r_corr = client.get("/api/case/correlate")
    assert r_corr.status_code == 200
    corr = r_corr.json()
    linked_indicators = {c["indicator"] for c in corr["correlated_links"]}
    assert "0x700000" in linked_indicators
    assert "198.51.100.42" in linked_indicators

    r_cop_b64 = client.post("/api/ai/copilot", json={"prompt": "decode b64 UG9ja2V0IERGSVIgU3R1ZGlv"})
    assert r_cop_b64.status_code == 200
    assert "Pocket DFIR Studio" in r_cop_b64.json()["text"]

    r_cop_arfcn = client.post("/api/ai/copilot", json={"prompt": "arfcn 632628"})
    assert r_cop_arfcn.status_code == 200
    assert "3489.42" in r_cop_arfcn.json()["text"]

    # 4. Full-Case HTML, JSON & Markdown Reports + Workspace Vault
    r_html = client.get("/api/editor/report.html")
    assert r_html.status_code == 200
    assert "Cross-Artifact IOC Correlations" in r_html.text

    r_json = client.get("/api/editor/report.json")
    assert r_json.status_code == 200
    assert "correlation" in r_json.json()

    r_vault = client.get("/api/case/vault")
    assert r_vault.status_code == 200
    assert r_vault.json()["total_files"] >= 4

    # 5. YARA Rule Scanner, Forensic Diff, Interactive Terminal (altsh) & APK Download
    r_yara = client.post("/api/yara/scan", json={"custom_pattern": "SQLite"})
    assert r_yara.status_code == 200
    assert r_yara.json()["matched_rules"] >= 2

    r_term = client.post("/api/terminal/exec", json={"command": "arfcn 632628"})
    assert r_term.status_code == 200
    assert "3489.42" in r_term.json()["output"]

    r_pb = client.get("/api/playbook")
    assert r_pb.status_code == 200
    assert len(r_pb.json()["triage_checklist"]) >= 5

    r_apk = client.get("/download/Antigravity-IDE-v1.0.0.apk")
    assert r_apk.status_code == 200
    assert r_apk.content[:2] == b"PK"





