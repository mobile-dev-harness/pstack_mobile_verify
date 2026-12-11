"""Device Controller: system-level mocks for Android emulators/devices and iOS Simulators."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from pmv.sdk import find_tool, run_cmd


class UnsupportedPlatformCapabilityError(RuntimeError):
    """Raised explicitly when a platform simulator cannot natively mock a system property."""


def _adb() -> str:
    path = find_tool("adb", ("platform-tools/adb",))
    if not path:
        raise RuntimeError("`adb` not found.")
    return path


def _xcrun() -> str:
    path = find_tool("xcrun")
    if not path:
        raise RuntimeError("`xcrun` not found (macOS Xcode required for iOS Simulator).")
    return path


class AndroidDeviceController:
    """System-level mock & environment controller for an Android device or emulator."""

    def __init__(self, serial: str):
        self.serial = serial
        self.adb = _adb()

    def _sh(self, *args: str, check: bool = True, timeout: int = 30) -> str:
        res = run_cmd([self.adb, "-s", self.serial, "shell", *args], check=check, timeout=timeout)
        return (res.stdout + res.stderr).strip()

    def _emu(self, *args: str, check: bool = True, timeout: int = 20) -> str:
        res = run_cmd([self.adb, "-s", self.serial, "emu", *args], check=check, timeout=timeout)
        return (res.stdout + res.stderr).strip()

    def set_network(self, mode: str, *, speed: Optional[str] = None, delay: Optional[str] = None) -> dict:
        """Toggle offline/online or throttle emulator network speed/latency."""
        if mode == "offline":
            self._sh("svc", "wifi", "disable", check=False)
            self._sh("svc", "data", "disable", check=False)
            if self.serial.startswith("emulator-"):
                self._emu("network", "speed", "none", check=False)
        elif mode == "online":
            self._sh("svc", "wifi", "enable", check=False)
            self._sh("svc", "data", "enable", check=False)
            if self.serial.startswith("emulator-"):
                self._emu("network", "speed", "full", check=False)
                self._emu("network", "delay", "none", check=False)
        elif mode == "throttle":
            if not self.serial.startswith("emulator-"):
                raise UnsupportedPlatformCapabilityError("Network speed/delay throttling requires an Android emulator.")
            if speed:
                self._emu("network", "speed", speed, check=True)
            if delay:
                self._emu("network", "delay", delay, check=True)
        else:
            raise ValueError(f"Unsupported network mode: {mode} (expected offline|online|throttle)")
        return {"serial": self.serial, "network_mode": mode, "speed": speed, "delay": delay}

    def set_system_time(self, mmddhhmmyyyy_ss: str) -> dict:
        """Set Android emulator clock (requires rootable `google_apis` image, not PlayStore production image)."""
        root_res = run_cmd([self.adb, "-s", self.serial, "root"], check=False, timeout=15)
        out = (root_res.stdout + root_res.stderr).strip()
        if "cannot run as root in production builds" in out.lower():
            raise UnsupportedPlatformCapabilityError(
                "Current AVD uses a production/PlayStore image that disallows `adb root`. "
                "Create a `google_apis` AVD via `pmv device create-avd` to mock system time."
            )
        time.sleep(1.0)
        self._sh("settings", "put", "global", "auto_time", "0", check=False)
        date_out = self._sh("date", mmddhhmmyyyy_ss, check=True)
        return {"serial": self.serial, "requested": mmddhhmmyyyy_ss, "device_date": date_out}

    def trigger_shake(self, cycles: int = 4, peak_g: float = 28.0, interval_sec: float = 0.12) -> dict:
        """Inject physical accelerometer shake impulses via emulator console (e.g. AntennaPod ShakeListener)."""
        if not self.serial.startswith("emulator-"):
            raise UnsupportedPlatformCapabilityError("Accelerometer injection requires an Android emulator (`adb emu sensor`).")
        for i in range(cycles):
            val = peak_g if i % 2 == 0 else -peak_g
            self._emu("sensor", "set", "acceleration", f"{val}:9.81:{val * 0.5:.2f}", check=True)
            time.sleep(interval_sec)
        # Restore device at rest
        self._emu("sensor", "set", "acceleration", "0:9.81:0", check=True)
        return {"serial": self.serial, "cycles": cycles, "peak_g": peak_g}

    def keyevent(self, key: str) -> dict:
        self._sh("input", "keyevent", key, check=True)
        return {"serial": self.serial, "keyevent": key}

    def background_and_resume(self, package: str, activity: Optional[str] = None, pause_sec: float = 2.0) -> dict:
        self._sh("input", "keyevent", "KEYCODE_HOME", check=True)
        time.sleep(pause_sec)
        if activity:
            self._sh("am", "start", "-n", f"{package}/{activity}", check=True)
        else:
            self._sh("monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1", check=True)
        return {"serial": self.serial, "package": package, "resumed_after_sec": pause_sec}

    def set_rotation(self, orientation: str) -> dict:
        mapping = {"portrait": "0", "landscape": "1", "reverse-portrait": "2", "reverse-landscape": "3"}
        if orientation not in mapping:
            raise ValueError(f"Invalid orientation `{orientation}`; expected {list(mapping)}")
        self._sh("settings", "put", "system", "accelerometer_rotation", "0", check=True)
        self._sh("settings", "put", "system", "user_rotation", mapping[orientation], check=True)
        return {"serial": self.serial, "orientation": orientation}

    def push_file(self, local_path: str, remote_path: str) -> dict:
        local_str = str(local_path)
        run_cmd([self.adb, "-s", self.serial, "push", local_str, remote_path], check=True, timeout=60)
        self._sh(
            "am",
            "broadcast",
            "-a",
            "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
            "-d",
            f"file://{remote_path}",
            check=False,
        )
        return {"serial": self.serial, "local": Path(local_str).name, "remote": remote_path}

    def reverse_port(self, device_port: int, host_port: int) -> dict:
        run_cmd([self.adb, "-s", self.serial, "reverse", f"tcp:{device_port}", f"tcp:{host_port}"], check=True)
        return {"serial": self.serial, "device_port": device_port, "host_port": host_port}


class IOSSimulatorController:
    """System-level controller for iOS Simulator via `xcrun simctl` with honest capability guards."""

    def __init__(self, udid: str = "booted"):
        self.udid = udid
        self.xcrun = _xcrun()

    def set_network(self, mode: str) -> dict:
        raise UnsupportedPlatformCapabilityError(
            "iOS Simulator shares the macOS host network stack and does not support per-simulator `simctl` offline toggles. "
            "Use a local mock server returning connection drops/503 or macOS Network Link Conditioner."
        )

    def set_system_time(self, timestamp: str) -> dict:
        raise UnsupportedPlatformCapabilityError(
            "iOS Simulator shares the macOS host system clock and cannot override OS wall-clock independently via `simctl`. "
            "Use an isolated Clock/Date provider hook in the debug verification build."
        )

    def set_location(self, lat: float, lon: float) -> dict:
        run_cmd([self.xcrun, "simctl", "location", self.udid, "set", f"{lat},{lon}"], check=True)
        return {"udid": self.udid, "lat": lat, "lon": lon}

    def open_url(self, url: str) -> dict:
        run_cmd([self.xcrun, "simctl", "openurl", self.udid, url], check=True)
        return {"udid": self.udid, "url": url}

    def grant_permission(self, bundle_id: str, service: str) -> dict:
        run_cmd([self.xcrun, "simctl", "privacy", self.udid, "grant", service, bundle_id], check=True)
        return {"udid": self.udid, "bundle_id": bundle_id, "service": service}

    def override_status_bar(self, time_str: str = "09:41", data_network: str = "wifi") -> dict:
        run_cmd(
            [self.xcrun, "simctl", "status_bar", self.udid, "override", "--time", time_str, "--dataNetwork", data_network],
            check=True,
        )
        return {"udid": self.udid, "time": time_str, "data_network": data_network}
