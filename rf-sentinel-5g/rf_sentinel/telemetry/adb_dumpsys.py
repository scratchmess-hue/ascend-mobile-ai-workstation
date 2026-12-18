"""ADB Wireless Debugging dumpsys parser (telephony.registry + location) via linux-sh."""

from __future__ import annotations

import re
import subprocess
import time

from ..models import GnssFix, TelemetryFrame, clean_int, clean_num
from .common import enrich_cell


def _run_adb(args: list[str], timeout_s: float = 3.0) -> str | None:
    try:
        cmd = ["linux-sh", "-c", " ".join(["adb", *args])]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        if res.returncode != 0:
            return None
        out = res.stdout.strip()
        # linux-sh wraps output in JSON when invoked directly
        if out.startswith("{") and '"stdout"' in out:
            import json
            parsed = json.loads(out)
            return str(parsed.get("stdout") or "") if parsed.get("ok") else None
        return out
    except Exception:
        return None


def parse_dumpsys_cellinfo(text: str) -> list[dict]:
    """Parse Android `dumpsys telephony.registry` CellInfoNr / CellInfoLte / CellInfoWcdma / CellInfoGsm entries."""
    cells: list[dict] = []
    # Match CellInfoNr:{...} or CellInfoLte:{...} blocks cleanly
    pattern = re.compile(r"CellInfo(Nr|Lte|Wcdma|Gsm):\{(.+?)\}(?=\s*(?:CellInfo|$|\]|,))", re.DOTALL)
    for m in pattern.finditer(text):
        rat_raw = m.group(1).upper()
        block = m.group(2)
        rec: dict[str, object] = {
            "rat": "NR" if rat_raw == "NR" else rat_raw,
            "registered": "mRegistered=YES" in block or "registered=true" in block.lower(),
            "connection_status": "PRIMARY_SERVING" if "mCellConnectionStatus=1" in block else (
                "SECONDARY_SERVING" if "mCellConnectionStatus=2" in block else "NEIGHBOR"
            ),
        }
        kv_patterns = {
            "mcc": r"mMcc=([0-9]+)",
            "mnc": r"mMnc=([0-9]+)",
            "ci": r"(?:mCi|mNci|mCid)=([0-9]+)",
            "pci": r"(?:mPci|mPsc|mBsic)=([0-9]+)",
            "tac": r"(?:mTac|mLac)=([0-9]+)",
            "arfcn": r"(?:mEarfcn|mNrArfcn|mNrarfcn|mUarfcn|mArfcn)=([0-9]+)",
            "rsrp": r"(?:ssRsrp|rsrp)=([-0-9]+)",
            "rsrq": r"(?:ssRsrq|rsrq)=([-0-9]+)",
            "sinr": r"(?:ssSinr|rssnr)=([-0-9]+)",
            "rssi": r"rssi=([-0-9]+)",
            "cqi": r"cqi=([-0-9]+)",
            "timing_advance": r"(?:timingAdvance|ta)=([-0-9]+)",
            "bandwidth_khz": r"mBandwidth=([0-9]+)",
        }
        for k, pat in kv_patterns.items():
            km = re.search(pat, block)
            if km:
                rec[k] = km.group(1)
        cells.append(rec)
    return cells


def parse_dumpsys_location(text: str) -> GnssFix:
    """Extract latest GPS/Fused/Network fix from `dumpsys location`."""
    m = re.search(
        r"Location\[(\w+)\s+([-0-9.]+),([-0-9.]+)\s+hAcc=([0-9.]+).*?(?:alt=([-0-9.]+))?.*?(?:vel=([-0-9.]+))?",
        text,
    )
    if not m:
        return GnssFix(available=False)
    return GnssFix(
        available=True,
        lat=clean_num(m.group(2), -90.0, 90.0),
        lon=clean_num(m.group(3), -180.0, 180.0),
        accuracy_m=clean_num(m.group(4), 0.1, 50000.0),
        altitude_m=clean_num(m.group(5), -500.0, 20000.0) if m.group(5) else None,
        speed_mps=clean_num(m.group(6), 0.0, 500.0) if m.group(6) else None,
        provider=m.group(1),
        fix_time_ms=int(time.time() * 1000),
        location_source=f"adb_{m.group(1)}",
    )


class AdbDumpsysProvider:
    def __init__(self) -> None:
        self._seq = 0

    def is_available(self) -> bool:
        out = _run_adb(["devices"], timeout_s=2.0)
        if not out:
            return False
        lines = [ln.strip() for ln in out.splitlines()[1:] if ln.strip()]
        return any("\tdevice" in ln or " device" in ln for ln in lines)

    def fetch(self, active_threshold_dbm: float = -105.0) -> TelemetryFrame | None:
        if not self.is_available():
            return None
        tel_txt = _run_adb(["shell", "dumpsys", "telephony.registry"], timeout_s=4.0) or ""
        loc_txt = _run_adb(["shell", "dumpsys", "location"], timeout_s=4.0) or ""
        if not tel_txt and not loc_txt:
            return None

        self._seq += 1
        raw_cells = parse_dumpsys_cellinfo(tel_txt)
        cells = [enrich_cell(c, active_threshold_dbm=active_threshold_dbm) for c in raw_cells]
        loc = parse_dumpsys_location(loc_txt)

        op_m = re.search(r"mOperatorAlphaLong=([^\s,]+)", tel_txt)
        num_m = re.search(r"mOperatorNumeric=(\d{5,6})", tel_txt)
        op_num = num_m.group(1) if num_m else ""
        return TelemetryFrame(
            source="adb_dumpsys",
            hardware_verified=True,
            seq=self._seq,
            timestamp_ms=int(time.time() * 1000),
            operator_name=op_m.group(1) if op_m else "",
            mcc=op_num[:3] if len(op_num) >= 5 else "",
            mnc=op_num[3:] if len(op_num) >= 5 else "",
            rat_label=cells[0].rat if cells else "UNKNOWN",
            cells=cells,
            location=loc,
            permissions={"adb_shell": True},
        )
