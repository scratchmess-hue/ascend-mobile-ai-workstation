"""Unified crash-proof TelemetryManager with auto-discovery, failover & mode selection."""

from __future__ import annotations

from ..models import TelemetryFrame
from .adb_dumpsys import AdbDumpsysProvider
from .android_bridge import AndroidBridgeProvider
from .replay import DriveTestSimulator
from .sandbox_probe import SandboxHardwareProbe


class TelemetryManager:
    def __init__(
        self,
        bridge_url: str = "http://127.0.0.1:8799",
        mode: str = "auto",
        active_threshold_dbm: float = -105.0,
    ) -> None:
        self.mode = mode
        self.active_threshold_dbm = active_threshold_dbm
        self.bridge = AndroidBridgeProvider(base_url=bridge_url)
        self.adb = AdbDumpsysProvider()
        self.sandbox = SandboxHardwareProbe()
        self.simulator: DriveTestSimulator | None = None

    def set_mode(self, mode: str) -> None:
        valid = {"auto", "android_bridge", "adb", "sandbox", "simulation"}
        if mode not in valid:
            raise ValueError(f"Unsupported mode {mode!r}; expected one of {sorted(valid)}")
        self.mode = mode

    def status(self) -> dict[str, object]:
        bridge_ok = self.bridge.is_available()
        adb_ok = False
        if not bridge_ok:
            adb_ok = self.adb.is_available()
        return {
            "mode": self.mode,
            "android_bridge_online": bridge_ok,
            "adb_device_online": adb_ok,
            "sandbox_probe_online": True,
        }

    def sample(self, refresh: bool = False) -> TelemetryFrame:
        m = self.mode
        if m in ("auto", "android_bridge"):
            frame = self.bridge.fetch(active_threshold_dbm=self.active_threshold_dbm, refresh=refresh)
            if frame is not None:
                return frame
            if m == "android_bridge":
                fb = self.sandbox.fetch(active_threshold_dbm=self.active_threshold_dbm)
                fb.warnings.insert(0, "Android Bridge (:8799) unreachable; fell back to VSCodroid Sandbox Probe.")
                return fb

        if m in ("auto", "adb"):
            frame = self.adb.fetch(active_threshold_dbm=self.active_threshold_dbm)
            if frame is not None:
                return frame
            if m == "adb":
                fb = self.sandbox.fetch(active_threshold_dbm=self.active_threshold_dbm)
                fb.warnings.insert(0, "No paired ADB device attached; fell back to VSCodroid Sandbox Probe.")
                return fb

        if m == "simulation":
            if self.simulator is None:
                # Anchor simulated urban drive test to device's real detected IP city coordinates if available
                sb = self.sandbox.fetch(active_threshold_dbm=self.active_threshold_dbm)
                clat = sb.location.lat if sb.location.lat is not None else 27.7108
                clon = sb.location.lon if sb.location.lon is not None else 85.3251
                self.simulator = DriveTestSimulator(center_lat=clat, center_lon=clon)
            return self.simulator.next_frame(active_threshold_dbm=self.active_threshold_dbm)

        return self.sandbox.fetch(active_threshold_dbm=self.active_threshold_dbm)
