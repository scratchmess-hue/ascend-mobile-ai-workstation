# RF Sentinel 5G

**Hardware-Integrated Cellular Tracing, 5G NR DSP Filtering, Tower Multilateration & Radio Engineering Workbench**

RF Sentinel 5G transforms a basic mock cell-tower tracker into a complete, crash-proof, hardware-capable 5G NR / LTE / WCDMA / GSM radio engineering suite designed for Android VSCodroid (`aarch64`) and Linux workstations.

## What Was Fixed From the Original Script
1. **Syntax & Logic Bugs Eliminated:** Fixed `self signals`, `def trace_cell tower()`, and the inverted dBm threshold (`signal.strength < -70` was treating weaker `-75 dBm` signals as stronger than `-70 dBm` — corrected to `rsrp_dbm >= threshold_dbm`).
2. **Real Hardware Telemetry (Zero `pywhatkit` Mock):** Replaced invalid `pywhatkit` calls with a 4-tier hardware telemetry cascade (`AndroidBridgeProvider` + `AdbDumpsysProvider` + `SandboxHardwareProbe` + `DriveTestSimulator`).
3. **True Geographic Tracking & Multilateration:** Added 2D Trajectory Kalman smoothing, WGS84 Haversine/bearing kinematics, Timing-Advance distance rings, and Levenberg-Marquardt RSRP+TA tower localization.
4. **Crash-Proof Headless Visualization:** Replaced blocking `plt.show()` with a live FastAPI + WebSocket Canvas Geo-Map & Oscilloscope UI plus zero-dependency SVG, GeoJSON, KML, CSV, and HTML exports.

## Hardware Telemetry Modes
| Mode | Data Exposed | Requirement |
| --- | --- | --- |
| **Android Bridge APK (`:8799`)** | Full 5G NR (`CellInfoNr`), LTE (`CellInfoLte`), Neighbor PCIs, RSRP/RSRQ/SINR/CSI-RSRP/CQI/TA, `TelephonyDisplayInfo` (`5G_NSA`/`5G_NR_ADV`/`LTE_CA`), Multi-SIM, and GNSS GPS + Satellite Skyplot | Install `android_bridge/dist/RF-Sentinel-Bridge-v1.0.0.apk` and grant Fine Location + Phone State |
| **Wireless ADB Dumpsys** | `dumpsys telephony.registry` + `dumpsys location` | Pair Wireless Debugging (`adb pair` / `adb connect`) |
| **VSCodroid Sandbox Probe** | Always-on live Qualcomm modem properties (`getprop`), PLMN/MCC/MNC, baseband, RAT, `rmnet_data*` cellular PDN interfaces, RTT probe, and carrier ASN/IP geolocation | Works out of the box with zero extra permissions |
| **3GPP TR 38.901 Drive-Test Sim** | Multi-site 5G NR `n78` + LTE `B3`/`B40` figure-8 drive test with sector patterns, shadowing, Rayleigh fading, TA, and A3 handovers | Works offline anywhere (explicitly marked simulated) |

## Quickstart
```bash
# Run from rf-sentinel-5g/ using the workspace Python 3.14 interpreter
PY=/data/user/0/com.vscodroid/files/projects/.venv/bin/python

# 1. Start the Live Web Workbench & Geo-Map (http://127.0.0.1:8798)
$PY -m rf_sentinel.cli server

# 2. Probe live device hardware telemetry from CLI
$PY -m rf_sentinel.cli probe --mode auto --samples 3

# 3. Run fixed drop-in tracer & generate HTML + GeoJSON reports
$PY legacy_cell_tracer_fixed.py --mode auto --samples 5

# 4. Run 5G NR / LTE engineering calculations
$PY -m rf_sentinel.cli calc --freq-mhz 3500 --bw-mhz 100 --nrarfcn 633334 --ci 167940097

# 5. Rebuild & sign the Android Telemetry Bridge APK on device
$PY android_bridge/build_bridge_apk.py
```

## Radio Engineering & 5G Toolkit Modules
- **3GPP Band & Identity Resolver (`rf_sentinel/bands_3gpp.py`)**: TS 38.101 FR1/FR2 NR-ARFCN <-> MHz (`n1..n261`), TS 36.101 LTE EARFCN (`B1..B71`), WCDMA/GSM ARFCN, 28-bit eCI (`eNodeB + Sector`), 36-bit NCI (`gNodeB + Cell`).
- **RF DSP & Handover Analyzer (`rf_sentinel/dsp.py`)**: 2-state Adaptive Kalman Filter (level + dB/s slope + 3-sigma anomaly flagging), Hampel MAD spike filter, Savitzky-Golay polynomial smoother, shadowing vs fast-fading decomposer, Doppler & Clarke coherence time, 3GPP Event A3 / Handover / Ping-Pong detector.
- **5G/RF Engineering Suite (`rf_sentinel/rf_engineering.py`)**: Complete link budget & MAPL, 3GPP TR 38.901 `UMa`/`UMi`/`RMa` LOS & NLOS pathloss + range inversion, TS 38.306 5G NR peak throughput + Shannon capacity, Timing Advance distance (`LTE` & `NR` SCS-scaled), 1st Fresnel zone + k=4/3 earth bulge, PCI collision / Mod-3 / Mod-30 conflict audit, ICNIRP 2020 RF exposure, and RF unit converter.
- **Geodesy & Tower Localization (`rf_sentinel/geo.py`)**: WGS84 geodesy, 2D Trajectory Kalman filter, and damped Levenberg-Marquardt RSRP+TA multilateration.

## Publishing to a Remote Git Repository
This directory is initialized as a clean standalone Git repository (`main`). To push to GitHub/GitLab:
```bash
git remote add origin <YOUR_REPO_URL>
git push -u origin main
```
