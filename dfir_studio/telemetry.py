"""Snapdragon 7s Gen 2 (ARMv8.2 big.LITTLE) SoC telemetry, thermal sensors, and CPU affinity helpers."""

from __future__ import annotations

import glob
import os
import platform
import time
from contextlib import contextmanager
from typing import Any, Iterator

import psutil


LITTLE_CORES = {0, 1, 2, 3}  # Cortex-A55 @ up to 1.96 GHz
BIG_CORES = {4, 5, 6, 7}     # Cortex-A78 @ up to 2.40 GHz


def _read_text(path: str) -> str | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def read_cpu_clusters() -> dict[str, Any]:
    """Read current & max frequencies for Cortex-A55 (LITTLE) and Cortex-A78 (big) clusters."""
    cores: list[dict[str, Any]] = []
    for idx in range(os.cpu_count() or 8):
        base = f"/sys/devices/system/cpu/cpu{idx}/cpufreq"
        cur_khz = _read_text(f"{base}/scaling_cur_freq")
        max_khz = _read_text(f"{base}/cpuinfo_max_freq")
        cores.append(
            {
                "core": idx,
                "cluster": "big (Cortex-A78)" if idx in BIG_CORES else "LITTLE (Cortex-A55)",
                "cur_mhz": round(int(cur_khz) / 1000.0, 1) if cur_khz and cur_khz.isdigit() else None,
                "max_mhz": round(int(max_khz) / 1000.0, 1) if max_khz and max_khz.isdigit() else None,
            }
        )
    little_mhz = [c["cur_mhz"] for c in cores if c["core"] in LITTLE_CORES and c["cur_mhz"] is not None]
    big_mhz = [c["cur_mhz"] for c in cores if c["core"] in BIG_CORES and c["cur_mhz"] is not None]
    return {
        "cores": cores,
        "little_avg_mhz": round(sum(little_mhz) / len(little_mhz), 1) if little_mhz else None,
        "big_avg_mhz": round(sum(big_mhz) / len(big_mhz), 1) if big_mhz else None,
    }


def read_thermals() -> dict[str, Any]:
    """Read readable hardware thermal & BCL sensors from /sys/class/thermal."""
    zones: list[dict[str, Any]] = []
    for zdir in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        ztype = _read_text(f"{zdir}/type")
        ztemp = _read_text(f"{zdir}/temp")
        if not ztype or not ztemp:
            continue
        try:
            raw = int(ztemp)
        except ValueError:
            continue
        # Qualcomm thermal zones typically report millidegrees Celsius (e.g. 38500 -> 38.5 C)
        temp_c = round(raw / 1000.0, 1) if abs(raw) >= 1000 else float(raw)
        zones.append({"zone": os.path.basename(zdir), "name": ztype, "temp_c": temp_c, "raw": raw})

    cpu_temps = [z for z in zones if z["name"].startswith("cpu-") and 5.0 < z["temp_c"] < 120.0]
    gpu_temps = [z for z in zones if ("gpuss" in z["name"] or "gpu" in z["name"].lower()) and 5.0 < z["temp_c"] < 120.0]
    soc_temps = [z for z in zones if any(k in z["name"].lower() for k in ("aoss", "nspss", "ddr", "skin", "xo-therm", "battery")) and 5.0 < z["temp_c"] < 120.0]
    bcl_alerts = [z for z in zones if "bcl" in z["name"].lower()]

    return {
        "total_sensors": len(zones),
        "cpu_max_c": max((z["temp_c"] for z in cpu_temps), default=None),
        "cpu_avg_c": round(sum(z["temp_c"] for z in cpu_temps) / len(cpu_temps), 1) if cpu_temps else None,
        "gpu_max_c": max((z["temp_c"] for z in gpu_temps), default=None),
        "soc_highlights": (gpu_temps[:3] + cpu_temps[:4] + soc_temps[:4])[:10],
        "bcl_count": len(bcl_alerts),
    }


def snapshot_telemetry() -> dict[str, Any]:
    """Return a single JSON-serializable snapshot of SoC telemetry."""
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(".")
    return {
        "timestamp": time.time(),
        "arch": platform.machine(),
        "cpu_count": os.cpu_count() or 1,
        "cpu_clusters": read_cpu_clusters(),
        "thermals": read_thermals(),
        "memory": {
            "ram_total_gb": round(vm.total / (1024**3), 2),
            "ram_used_gb": round(vm.used / (1024**3), 2),
            "ram_available_gb": round(vm.available / (1024**3), 2),
            "ram_percent": vm.percent,
        },
        "storage": {
            "total_gb": round(disk.total / (1024**3), 1),
            "free_gb": round(disk.free / (1024**3), 1),
            "used_percent": disk.percent,
        },
    }


@contextmanager
def pin_cpu_cluster(cluster: str) -> Iterator[set[int]]:
    """Temporarily pin current process/thread affinity to 'big', 'little', or 'all'."""
    orig = os.sched_getaffinity(0)
    avail = set(orig)
    if cluster == "big":
        target = avail & BIG_CORES
    elif cluster == "little":
        target = avail & LITTLE_CORES
    else:
        target = avail
    try:
        if target:
            os.sched_setaffinity(0, target)
        yield target or orig
    finally:
        try:
            os.sched_setaffinity(0, orig)
        except OSError:
            pass
