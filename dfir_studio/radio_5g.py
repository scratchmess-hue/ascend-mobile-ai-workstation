"""Live 2G-5G & eSIM Radio Telemetry, Cellular Network Profiler, 5G NR PHY DSP Lab & Android Bugreport Parser."""

from __future__ import annotations

import math
import re
import socket
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import psutil

from dfir_studio.telemetry import snapshot_telemetry


# Rolling handover log (detects live RAT / carrier / rmnet IP transitions while polling)
_HANDOVER_LOG: list[dict[str, Any]] = []
_LAST_SIG: tuple[str, str, str] | None = None


def _getprop(name: str) -> str:
    try:
        out = subprocess.check_output(["getprop", name], text=True, timeout=2, stderr=subprocess.DEVNULL)
        return out.strip()
    except Exception:
        return ""


def _decode_rat_generation(rat: str) -> str:
    r = rat.upper()
    if "NR" in r or "5G" in r:
        return "5G NR"
    if "LTE" in r or "IWLAN" in r:
        return "4G LTE"
    if any(k in r for k in ("HSDPA", "HSUPA", "HSPA", "UMTS", "EVDO", "TDSCDMA")):
        return "3G"
    if any(k in r for k in ("EDGE", "GPRS", "GSM", "CDMA", "1XRTT")):
        return "2G"
    return "Idle / Unknown"


def read_live_radio_state() -> dict[str, Any]:
    """Read live cellular, DSDS, eSIM, modem firmware, and rmnet_data* bearer state within Android 16 sandbox."""
    global _LAST_SIG
    net_types = [x.strip() for x in _getprop("gsm.network.type").split(",")]
    operators = [x.strip() for x in _getprop("gsm.operator.alpha").split(",")]
    baseband = _getprop("gsm.version.baseband")
    multisim = _getprop("persist.radio.multisim.config")
    esim_slot = _getprop("ro.telephony.esim_slot_id")
    esim_ui = _getprop("esim.enable_esim_system_ui_by_default")
    vonr_0 = _getprop("persist.radio.is_vonr_enabled_0")
    airplane = _getprop("persist.radio.airplane_mode_on")
    def_net = _getprop("ro.telephony.default_network")
    ecclist = _getprop("ril.ecclist")

    # Active cellular rmnet_data* & wlan* interfaces
    bearers: list[dict[str, Any]] = []
    primary_cell_ip = ""
    for ifname, addrs in psutil.net_if_addrs().items():
        if ifname.startswith(("rmnet", "wlan", "ccmni", "v4-rmnet")):
            ips = [{"family": a.family.name, "address": a.address} for a in addrs if a.family.name in ("AF_INET", "AF_INET6")]
            if ips:
                bearers.append({"interface": ifname, "type": "Cellular (rmnet)" if "rmnet" in ifname else "Wi-Fi", "addresses": ips})
                if "rmnet" in ifname and not primary_cell_ip:
                    for ip in ips:
                        if ip["family"] == "AF_INET":
                            primary_cell_ip = ip["address"]

    slots = []
    for idx in range(max(len(net_types), len(operators), 2)):
        op = operators[idx] if idx < len(operators) else ""
        rat = net_types[idx] if idx < len(net_types) else "Unknown"
        is_esim = str(idx) == esim_slot
        slots.append(
            {
                "slot": idx,
                "kind": "eSIM (eUICC)" if is_esim else "Physical SIM",
                "operator": op or "(Empty / Standby)",
                "rat": rat or "Unknown",
                "generation": _decode_rat_generation(rat),
            }
        )

    sig = (slots[0]["rat"], slots[0]["operator"], primary_cell_ip)
    if _LAST_SIG != sig:
        _HANDOVER_LOG.insert(
            0,
            {
                "timestamp": time.strftime("%H:%M:%S"),
                "rat": slots[0]["rat"],
                "generation": slots[0]["generation"],
                "operator": slots[0]["operator"],
                "bearer_ip": primary_cell_ip or "none",
                "event": "Initial Radio Snapshot" if _LAST_SIG is None else f"Transition: {_LAST_SIG[0]} -> {sig[0]}",
            },
        )
        del _HANDOVER_LOG[30:]
        _LAST_SIG = sig

    return {
        "timestamp": time.time(),
        "baseband": baseband,
        "multisim_mode": multisim or "single",
        "default_network_mask": def_net,
        "esim_slot_id": esim_slot,
        "esim_ui_enabled": esim_ui == "true",
        "vonr_enabled_slot0": vonr_0 == "true",
        "airplane_mode": airplane == "1",
        "emergency_numbers": ecclist,
        "slots": slots,
        "bearers": bearers,
        "cgnat_detected": primary_cell_ip.startswith(("10.", "100.64.", "172.")),
        "handover_log": _HANDOVER_LOG[:15],
        "telemetry": snapshot_telemetry(),
    }


def run_live_network_probe(host: str = "1.1.1.1", port: int = 443, count: int = 8) -> dict[str, Any]:
    """Measure live cellular/Wi-Fi TCP connect RTT, RFC-3550 jitter, packet loss & DNS resolution."""
    count = max(3, min(count, 20))
    rtts: list[float] = []
    failures = 0
    resolved_ip = host

    t_dns = time.perf_counter()
    try:
        resolved_ip = socket.gethostbyname(host)
        dns_ms = round((time.perf_counter() - t_dns) * 1000.0, 2)
    except OSError as exc:
        return {"host": host, "port": port, "error": f"DNS resolution failed: {exc}", "radio": read_live_radio_state()}

    for _ in range(count):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(2.5)
        t0 = time.perf_counter()
        try:
            s.connect((resolved_ip, port))
            rtts.append((time.perf_counter() - t0) * 1000.0)
        except OSError:
            failures += 1
        finally:
            s.close()
        time.sleep(0.06)

    if not rtts:
        return {
            "host": host,
            "resolved_ip": resolved_ip,
            "port": port,
            "dns_ms": dns_ms,
            "loss_pct": 100.0,
            "samples_ms": [],
            "error": "All TCP probes timed out (offline or blocked).",
            "radio": read_live_radio_state(),
        }

    arr = np.array(rtts, dtype=np.float64)
    jitter = float(np.mean(np.abs(np.diff(arr)))) if len(arr) > 1 else 0.0
    return {
        "host": host,
        "resolved_ip": resolved_ip,
        "port": port,
        "dns_ms": dns_ms,
        "probes_sent": count,
        "probes_ok": len(rtts),
        "loss_pct": round((failures / count) * 100.0, 1),
        "min_ms": round(float(np.min(arr)), 2),
        "avg_ms": round(float(np.mean(arr)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "max_ms": round(float(np.max(arr)), 2),
        "jitter_ms": round(jitter, 2),
        "samples_ms": [round(float(x), 2) for x in rtts],
        "radio": read_live_radio_state(),
    }


# --- 3GPP 5G NR PHY-Layer OFDM + QAM + Multipath DSP Simulator ---

def _qam_constellation(order: int) -> np.ndarray:
    m = int(math.isqrt(order))
    axis = np.arange(-(m - 1), m, 2, dtype=np.float32)
    grid = (axis[:, None] + 1j * axis[None, :]).reshape(-1)
    # Normalize average symbol power to 1.0
    return (grid / np.sqrt(np.mean(np.abs(grid) ** 2))).astype(np.complex64)


def simulate_5g_nr_phy(
    *,
    scs_khz: int = 30,         # 15 (mu=0), 30 (mu=1), 60 (mu=2)
    bandwidth_mhz: int = 100,  # 20, 40, 100 MHz
    modulation: str = "64QAM", # QPSK | 16QAM | 64QAM | 256QAM
    snr_db: float = 22.0,
    multipath_taps: int = 3,
    n_symbols: int = 14,       # 1 NR slot = 14 OFDM symbols
) -> dict[str, Any]:
    """Simulate a 3GPP 5G NR OFDM slot with QAM modulation, AWGN + multipath fading, zero-forcing equalization,
    EVM%, BER, estimated NR peak throughput, IQ constellation, and FFT PSD spectrum."""
    t0 = time.perf_counter()
    mod_map = {"QPSK": 4, "16QAM": 16, "64QAM": 64, "256QAM": 256}
    order = mod_map.get(modulation.upper(), 64)
    bits_per_sym = int(math.log2(order))
    const = _qam_constellation(order)

    # 3GPP TS 38.101 approximate PRB count for FR1
    prb_table = {
        (15, 20): 106, (15, 40): 216, (15, 50): 270,
        (30, 20): 51, (30, 40): 106, (30, 100): 273,
        (60, 20): 24, (60, 40): 51, (60, 100): 135,
    }
    n_prb = prb_table.get((scs_khz, bandwidth_mhz), 106)
    n_sc_active = min(n_prb * 12, 600)  # Active subcarriers simulated in FFT grid
    fft_size = 1024
    cp_len = 72
    mu = {15: 0, 30: 1, 60: 2}.get(scs_khz, 1)

    rng = np.random.default_rng(int(snr_db * 100) + order + scs_khz)
    tx_idx = rng.integers(0, order, size=(n_symbols, n_sc_active))
    tx_syms = const[tx_idx]

    # Map active subcarriers symmetrically around DC into 1024-pt OFDM grid
    grid = np.zeros((n_symbols, fft_size), dtype=np.complex64)
    half = n_sc_active // 2
    grid[:, 1 : 1 + half] = tx_syms[:, half:]
    grid[:, fft_size - half :] = tx_syms[:, :half]

    # IFFT + Cyclic Prefix
    td = np.fft.ifft(grid, axis=1) * math.sqrt(fft_size)
    td_cp = np.concatenate([td[:, -cp_len:], td], axis=1)
    tx_stream = td_cp.reshape(-1)

    # Multipath tapped delay line channel (exponential power delay profile)
    n_taps = max(1, min(multipath_taps, 6))
    tap_pows = np.exp(-0.8 * np.arange(n_taps))
    tap_pows /= np.sum(tap_pows)
    h_taps = np.sqrt(tap_pows / 2.0) * (rng.standard_normal(n_taps) + 1j * rng.standard_normal(n_taps))
    if n_taps == 1:
        h_taps = np.array([1.0 + 0j], dtype=np.complex64)
    rx_faded = np.convolve(tx_stream, h_taps, mode="same")

    # Add calibrated AWGN for requested SNR (dB)
    sig_pow = float(np.mean(np.abs(rx_faded) ** 2))
    noise_pow = sig_pow / (10.0 ** (snr_db / 10.0))
    noise = np.sqrt(noise_pow / 2.0) * (rng.standard_normal(rx_faded.shape) + 1j * rng.standard_normal(rx_faded.shape))
    rx_stream = rx_faded + noise

    # Remove CP + FFT
    rx_mat = rx_stream.reshape(n_symbols, fft_size + cp_len)[:, cp_len:]
    rx_freq = np.fft.fft(rx_mat, axis=1) / math.sqrt(fft_size)

    # Zero-forcing channel equalization using known channel frequency response
    h_freq = np.fft.fft(h_taps, n=fft_size)
    h_freq = np.where(np.abs(h_freq) < 0.08, 0.08 + 0j, h_freq)
    eq_freq = rx_freq / h_freq[None, :]

    rx_syms = np.concatenate([eq_freq[:, fft_size - half :], eq_freq[:, 1 : 1 + half]], axis=1)

    # Compute EVM% and symbol/bit error rate
    err = rx_syms - tx_syms
    evm_pct = float(np.sqrt(np.mean(np.abs(err) ** 2) / np.mean(np.abs(tx_syms) ** 2)) * 100.0)

    # Nearest-neighbor hard demapper on active symbols (sample up to 4096 symbols for instant UI)
    flat_rx = rx_syms.reshape(-1)
    flat_tx_idx = tx_idx.reshape(-1)
    dists = np.abs(flat_rx[:, None] - const[None, :])
    dec_idx = np.argmin(dists, axis=1)
    sym_errors = int(np.sum(dec_idx != flat_tx_idx))
    ser = sym_errors / max(len(flat_tx_idx), 1)
    est_ber = ser / bits_per_sym

    # 3GPP TS 38.306 approximate single-layer FR1 throughput (Mbps)
    slot_duration_s = 1e-3 / (2**mu)
    eff_code_rate = max(0.0, 1.0 - min(ser * 2.5, 1.0)) * 0.85
    peak_mbps = (n_prb * 12 * n_symbols * bits_per_sym * eff_code_rate * (1.0 - 0.14)) / (slot_duration_s * 1e6)

    # Downsampled IQ points & PSD spectrum for interactive mobile Canvas
    sample_iq = flat_rx[:320]
    psd_db = 10.0 * np.log10(np.mean(np.abs(np.fft.fftshift(rx_freq, axes=1)) ** 2, axis=0) + 1e-9)
    psd_step = max(1, fft_size // 128)
    psd_bins = [round(float(np.mean(psd_db[i : i + psd_step])), 2) for i in range(0, fft_size, psd_step)]

    return {
        "numerology_mu": mu,
        "scs_khz": scs_khz,
        "bandwidth_mhz": bandwidth_mhz,
        "prb_count": n_prb,
        "fft_size": fft_size,
        "modulation": modulation.upper(),
        "bits_per_symbol": bits_per_sym,
        "snr_db": snr_db,
        "multipath_taps": n_taps,
        "evm_pct": round(evm_pct, 2),
        "ser": round(ser, 5),
        "est_ber": round(est_ber, 5),
        "est_throughput_mbps": round(peak_mbps, 1),
        "iq_points": [[round(float(z.real), 3), round(float(z.imag), 3)] for z in sample_iq],
        "psd_db": psd_bins,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


# --- Android Bugreport Radio / CellInfo / eSIM / 2G-Downgrade Parser ---

CELL_NR_RE = re.compile(r"CellInfoNr:\{[^\n]{0,450}\}")
CELL_LTE_RE = re.compile(r"CellInfoLte:\{[^\n]{0,450}\}")
CELL_GSM_RE = re.compile(r"CellInfoGsm:\{[^\n]{0,350}\}")
SIGNAL_KV_RE = re.compile(r"\b(ssRsrp|ssRsrq|ssSinr|rsrp|rsrq|rssnr|pci|nrarfcn|earfcn|ci|tac|mMcc|mMnc|mcc|mnc)\s*=\s*(-?\d+)")


def parse_bugreport_radio(file_path: str | Path) -> dict[str, Any]:
    """Parse an Android bugreport ZIP or dumpsys telephony text for 5G NR/LTE/GSM towers & security alerts."""
    path = Path(file_path)
    t0 = time.perf_counter()
    text_chunks: list[str] = []

    if path.suffix.lower() == ".zip" or zipfile.is_zipfile(path):
        with zipfile.ZipFile(path, "r") as zf:
            for name in zf.namelist():
                if name.endswith(".txt") and ("bugreport" in name.lower() or "telephony" in name.lower() or "dumpstate" in name.lower()):
                    data = zf.read(name)
                    # Only scan lines mentioning CellInfo, ServiceState, Euicc, or Cipher to stay fast on huge bugreports
                    for line in data.decode("utf-8", errors="ignore").splitlines():
                        if any(k in line for k in ("CellInfoNr", "CellInfoLte", "CellInfoGsm", "Euicc", "null cipher", "UNENCRYPTED", "mNrState", "ServiceState")):
                            text_chunks.append(line)
    else:
        text_chunks = path.read_text(encoding="utf-8", errors="ignore").splitlines()

    joined = "\n".join(text_chunks)
    nr_cells = [dict(SIGNAL_KV_RE.findall(m.group(0))) for m in CELL_NR_RE.finditer(joined)]
    lte_cells = [dict(SIGNAL_KV_RE.findall(m.group(0))) for m in CELL_LTE_RE.finditer(joined)]
    gsm_cells = [dict(SIGNAL_KV_RE.findall(m.group(0))) for m in CELL_GSM_RE.finditer(joined)]

    security_flags = []
    if gsm_cells:
        security_flags.append({"severity": "warning", "detail": f"Detected {len(gsm_cells)} 2G GSM CellInfo entries (check for unintended 2G downgrade)."})
    if re.search(r"null\s*cipher|UNENCRYPTED|EEA0|GEA0", joined, re.IGNORECASE):
        security_flags.append({"severity": "critical", "detail": "Possible null-cipher / unencrypted cellular signaling indicator found in dump."})

    esim_lines = [ln.strip()[:160] for ln in text_chunks if "Euicc" in ln][:15]
    return {
        "filename": path.name,
        "nr_5g_cells": nr_cells[:20],
        "lte_4g_cells": lte_cells[:20],
        "gsm_2g_cells": gsm_cells[:20],
        "esim_lines": esim_lines,
        "security_flags": security_flags,
        "matched_lines": len(text_chunks),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


# --- GSMA SGP.22 eSIM (eUICC) LPA Activation Code & EID Validator ---

KNOWN_EUM_PREFIXES = {
    "89033023": "Thales / Gemalto eUICC",
    "89049032": "Giesecke+Devrient (G+D) eUICC",
    "89044045": "IDEMIA (Oberthur) eUICC",
    "89088010": "STMicroelectronics / Qualcomm iSIM",
    "89001012": "GSMA Test / Lab eUICC",
}


def inspect_esim_profile(activation_code: str = "", eid: str = "", probe_tls: bool = False) -> dict[str, Any]:
    """Parse GSMA SGP.22 LPA activation strings, validate 32-digit eUICC EID (ISO-7064 Mod-97-10),
    and optionally inspect SM-DP+ TLS certificate posture (read-only)."""
    result: dict[str, Any] = {"activation": None, "eid_analysis": None, "smdp_tls": None, "warnings": []}

    code = activation_code.strip()
    if code:
        parts = code.split("$")
        if len(parts) < 3 or not parts[0].upper().startswith("LPA:1"):
            raise ValueError("Invalid GSMA SGP.22 LPA string (expected LPA:1$<SM-DP+>$<MatchingID>[$<OID>[$<ConfirmReq>]])")
        smdp_addr = parts[1].strip()
        matching_id = parts[2].strip()
        oid = parts[3].strip() if len(parts) > 3 and parts[3].strip() else None
        confirm_req = parts[4].strip() == "1" if len(parts) > 4 else False

        if not smdp_addr or "." not in smdp_addr:
            result["warnings"].append("SM-DP+ address does not look like a valid FQDN.")
        if re.match(r"^\d+\.\d+\.\d+\.\d+$", smdp_addr):
            result["warnings"].append("SM-DP+ uses a raw IPv4 literal instead of a GSMA PKI FQDN.")
        if not matching_id:
            result["warnings"].append("Empty Matching ID (requires SM-DS discovery or default profile).")

        result["activation"] = {
            "spec": "GSMA SGP.22 v2.x LPA Activation Code",
            "format_version": parts[0],
            "smdp_plus_address": smdp_addr,
            "matching_id": matching_id,
            "smdp_oid": oid,
            "confirmation_code_required": confirm_req,
            "es9_plus_endpoint": f"https://{smdp_addr}/gsma/rsp2/es9plus/initiateAuthentication",
        }

        if probe_tls and smdp_addr and not smdp_addr.endswith(".example"):
            import ssl
            t0 = time.perf_counter()
            try:
                ctx = ssl.create_default_context()
                with socket.create_connection((smdp_addr, 443), timeout=3.5) as sock:
                    with ctx.wrap_socket(sock, server_hostname=smdp_addr) as ssock:
                        cert = ssock.getpeercert() or {}
                        result["smdp_tls"] = {
                            "reachable": True,
                            "tls_version": ssock.version(),
                            "cipher": ssock.cipher()[0] if ssock.cipher() else None,
                            "subject": dict(x[0] for x in cert.get("subject", ())),
                            "issuer": dict(x[0] for x in cert.get("issuer", ())),
                            "not_after": cert.get("notAfter"),
                            "rtt_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                        }
            except Exception as exc:
                result["smdp_tls"] = {"reachable": False, "error": str(exc)}

    eid_clean = "".join(ch for ch in eid if ch.isdigit())
    if eid_clean:
        valid_len = len(eid_clean) == 32
        mod97_ok = valid_len and (int(eid_clean) % 97 == 1)
        prefix8 = eid_clean[:8]
        if not valid_len:
            result["warnings"].append(f"EID must be exactly 32 decimal digits (got {len(eid_clean)}).")
        elif not mod97_ok:
            result["warnings"].append("EID failed ISO/IEC 7064 Mod-97-10 check-digit verification (eid % 97 != 1).")
        if valid_len and not eid_clean.startswith("89"):
            result["warnings"].append("EID does not begin with ITU-T Major Industry Identifier '89' (Telecom).")

        result["eid_analysis"] = {
            "eid": eid_clean,
            "length": len(eid_clean),
            "valid_length": valid_len,
            "mod97_checksum_valid": mod97_ok,
            "mii": eid_clean[:2],
            "country_code": eid_clean[2:5] if len(eid_clean) >= 5 else "",
            "eum_prefix": prefix8,
            "eum_vendor": KNOWN_EUM_PREFIXES.get(prefix8, "Registered GSMA EUM"),
            "platform_id": eid_clean[8:13] if len(eid_clean) >= 13 else "",
            "check_digits": eid_clean[-2:] if len(eid_clean) >= 2 else "",
        }

    if not code and not eid_clean:
        raise ValueError("Provide an LPA activation code and/or a 32-digit eUICC EID.")

    return result


# --- 3GPP TS 38.104 5G NR-ARFCN Frequency, Band & Link-Budget Decoder ---

NR_BANDS: list[tuple[str, str, float, float]] = [
    ("n71", "FDD", 617.0, 652.0),
    ("n28", "FDD", 758.0, 803.0),
    ("n20", "FDD", 791.0, 821.0),
    ("n5", "FDD", 869.0, 894.0),
    ("n8", "FDD", 925.0, 960.0),
    ("n3", "FDD", 1805.0, 1880.0),
    ("n1", "FDD", 2110.0, 2170.0),
    ("n66", "FDD", 2110.0, 2200.0),
    ("n40", "TDD", 2300.0, 2400.0),
    ("n41", "TDD", 2496.0, 2690.0),
    ("n7", "FDD", 2620.0, 2690.0),
    ("n78", "TDD", 3300.0, 3800.0),
    ("n77", "TDD", 3300.0, 4200.0),
    ("n79", "TDD", 4400.0, 5000.0),
    ("n258", "TDD (mmWave)", 24250.0, 27500.0),
    ("n257", "TDD (mmWave)", 26500.0, 29500.0),
    ("n261", "TDD (mmWave)", 27500.0, 28350.0),
    ("n260", "TDD (mmWave)", 37000.0, 40000.0),
]


def decode_nr_arfcn(nrarfcn: int) -> dict[str, Any]:
    """Decode a 3GPP TS 38.104 NR-ARFCN to exact carrier frequency (MHz), FR1/FR2 band(s), and FSPL."""
    if nrarfcn < 0 or nrarfcn > 3279165:
        raise ValueError("NR-ARFCN must be between 0 and 3279165 (3GPP TS 38.104)")
    if nrarfcn <= 599999:
        freq_mhz = 0.005 * nrarfcn
        raster_khz = 5.0
        fr = "FR1 (Sub-3 GHz)"
    elif nrarfcn <= 2016666:
        freq_mhz = 3000.0 + 0.015 * (nrarfcn - 600000)
        raster_khz = 15.0
        fr = "FR1 (Mid-Band C-Band)"
    else:
        freq_mhz = 24250.08 + 0.060 * (nrarfcn - 2016667)
        raster_khz = 60.0
        fr = "FR2 (mmWave)"

    matched = [{"band": b, "duplex": d, "range_mhz": f"{lo:.0f}-{hi:.0f}"} for b, d, lo, hi in NR_BANDS if lo <= freq_mhz <= hi]
    # Free-Space Path Loss (dB) = 32.44 + 20*log10(d_km) + 20*log10(f_MHz)
    fspl_100m = round(32.44 + 20.0 * math.log10(0.1) + 20.0 * math.log10(max(freq_mhz, 1.0)), 2)
    fspl_1km = round(32.44 + 20.0 * math.log10(max(freq_mhz, 1.0)), 2)
    return {
        "nrarfcn": nrarfcn,
        "frequency_mhz": round(freq_mhz, 3),
        "frequency_ghz": round(freq_mhz / 1000.0, 4),
        "frequency_range": fr,
        "global_raster_khz": raster_khz,
        "matching_bands": matched,
        "fspl_100m_db": fspl_100m,
        "fspl_1km_db": fspl_1km,
    }


def audit_5g_posture(live_state: dict[str, Any], bugreport: dict[str, Any] | None = None) -> dict[str, Any]:
    """Produce a concise defensive 5G/eSIM security posture audit from live radio state and optional bugreport."""
    checks: list[dict[str, str]] = []
    s0 = (live_state.get("slots") or [{}])[0]
    gen = s0.get("generation", "Unknown")
    if gen == "5G NR":
        checks.append({"status": "pass", "check": "Active RAT", "detail": f"Connected on 5G NR ({s0.get('rat')}) with SUCI/5G-AKA protection."})
    elif gen == "4G LTE":
        checks.append({"status": "info", "check": "Active RAT", "detail": f"Connected on 4G LTE ({s0.get('rat')}); 5G NR NSA/SA not currently active."})
    elif gen == "2G":
        checks.append({"status": "critical", "check": "2G Downgrade Risk", "detail": f"Device is currently on 2G ({s0.get('rat')}) — legacy ciphering risk."})
    else:
        checks.append({"status": "info", "check": "Active RAT", "detail": f"Slot 0 state: {gen} ({s0.get('rat')})."})

    checks.append(
        {
            "status": "pass" if live_state.get("esim_ui_enabled") else "info",
            "check": "eSIM / eUICC Subsystem",
            "detail": f"DSDS={live_state.get('multisim_mode')}, eSIM slot={live_state.get('esim_slot_id') or 'N/A'}, UI={live_state.get('esim_ui_enabled')}.",
        }
    )
    checks.append(
        {
            "status": "pass" if live_state.get("vonr_enabled_slot0") else "info",
            "check": "Voice over NR (VoNR)",
            "detail": "VoNR enabled on Slot 0 (avoids CSFB/EPS fallback during voice calls)." if live_state.get("vonr_enabled_slot0") else "VoNR disabled or carrier-managed (uses VoLTE/EPS fallback).",
        }
    )
    if live_state.get("cgnat_detected"):
        checks.append({"status": "pass", "check": "Carrier NAT Isolation", "detail": "Cellular rmnet bearer uses RFC1918/CGNAT private addressing (blocks unsolicited inbound scans)."})
    if bugreport and bugreport.get("security_flags"):
        for sf in bugreport["security_flags"]:
            checks.append({"status": sf.get("severity", "warning"), "check": "Bugreport Radio Alert", "detail": sf.get("detail", "")})
    return {"checks": checks, "total_checks": len(checks)}
