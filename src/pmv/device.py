"""Android AVD & iOS Simulator device provisioning, screen sizing, and lifecycle control."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Optional

from pmv.sdk import android_env, find_tool, list_android_avds, list_connected_android_devices, run_cmd


class DeviceError(RuntimeError):
    """Raised when device provisioning or boot fails."""


def _require_tool(name: str, rels: tuple[str, ...] = ()) -> str:
    path = find_tool(name, rels)
    if not path:
        raise DeviceError(f"Required tool `{name}` not found in PATH or ANDROID_HOME.")
    return path


def create_android_avd(
    name: str,
    system_image: str = "system-images;android-35;google_apis;arm64-v8a",
    device_profile: str = "pixel_6",
    width: Optional[int] = None,
    height: Optional[int] = None,
    density: Optional[int] = None,
    force: bool = True,
) -> dict:
    """Create a local Android AVD with optional custom screen dimensions & DPI."""
    avdmanager = _require_tool("avdmanager", ("cmdline-tools/latest/bin/avdmanager",))
    cmd = [avdmanager, "create", "avd", "-n", name, "-k", system_image]
    if device_profile:
        cmd.extend(["-d", device_profile])
    if force:
        cmd.append("--force")

    res = run_cmd(cmd, check=False, timeout=60, input_text="no\n")
    if res.returncode != 0:
        raise DeviceError(f"avdmanager failed ({res.returncode}): {res.stderr.strip() or res.stdout.strip()}")

    config_path = Path.home() / ".android" / "avd" / f"{name}.avd" / "config.ini"
    if config_path.is_file():
        lines = config_path.read_text(encoding="utf-8").splitlines()
        overrides: dict[str, str] = {"hw.keyboard": "yes"}
        if width is not None:
            overrides["hw.lcd.width"] = str(width)
        if height is not None:
            overrides["hw.lcd.height"] = str(height)
        if density is not None:
            overrides["hw.lcd.density"] = str(density)

        seen: set[str] = set()
        new_lines: list[str] = []
        for line in lines:
            if "=" in line:
                k = line.split("=", 1)[0].strip()
                if k in overrides:
                    new_lines.append(f"{k}={overrides[k]}")
                    seen.add(k)
                    continue
            new_lines.append(line)
        for k, v in overrides.items():
            if k not in seen:
                new_lines.append(f"{k}={v}")
        config_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    return {
        "avd": name,
        "system_image": system_image,
        "device_profile": device_profile,
        "width": width,
        "height": height,
        "density": density,
        "config_path": str(config_path),
    }


def boot_android_avd(
    avd_name: str,
    *,
    headless: bool = True,
    wipe_data: bool = False,
    port: int = 5554,
    timeout_seconds: int = 180,
) -> dict:
    """Boot an Android AVD on a deterministic console port and wait until sys.boot_completed=1."""
    adb = _require_tool("adb", ("platform-tools/adb",))
    emulator = _require_tool("emulator", ("emulator/emulator",))

    avds = list_android_avds(emulator)
    if avd_name not in avds:
        raise DeviceError(f"AVD `{avd_name}` not found. Available AVDs: {avds}")

    serial = f"emulator-{port}"
    existing = list_connected_android_devices(adb)
    if serial in existing:
        booted = run_cmd([adb, "-s", serial, "shell", "getprop", "sys.boot_completed"], check=False)
        if booted.stdout.strip() == "1":
            return {"serial": serial, "avd": avd_name, "reused": True}

    cmd = [
        emulator,
        "-avd",
        avd_name,
        "-port",
        str(port),
        "-no-snapshot-save",
        "-no-boot-anim",
        "-netdelay",
        "none",
        "-netspeed",
        "full",
    ]
    if headless:
        cmd.extend(["-no-window", "-gpu", "swiftshader_indirect", "-no-audio"])
    if wipe_data:
        cmd.append("-wipe-data")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=android_env(),
        start_new_session=True,
    )

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            raise DeviceError(f"Emulator process exited prematurely with code {proc.returncode}")
        if serial in list_connected_android_devices(adb):
            prop = run_cmd([adb, "-s", serial, "shell", "getprop", "sys.boot_completed"], check=False, timeout=10)
            if prop.stdout.strip() == "1":
                # Dismiss keyguard and disable animations for deterministic automation
                run_cmd([adb, "-s", serial, "shell", "wm", "dismiss-keyguard"], check=False)
                run_cmd([adb, "-s", serial, "shell", "settings", "put", "global", "window_animation_scale", "0"], check=False)
                run_cmd([adb, "-s", serial, "shell", "settings", "put", "global", "transition_animation_scale", "0"], check=False)
                run_cmd([adb, "-s", serial, "shell", "settings", "put", "global", "animator_duration_scale", "0"], check=False)
                return {"serial": serial, "avd": avd_name, "pid": proc.pid, "reused": False}
        time.sleep(2)

    proc.terminate()
    raise DeviceError(f"Timed out after {timeout_seconds}s waiting for `{avd_name}` ({serial}) to boot.")


def stop_android_emulator(serial: str) -> dict:
    adb = _require_tool("adb", ("platform-tools/adb",))
    res = run_cmd([adb, "-s", serial, "emu", "kill"], check=False, timeout=20)
    return {"serial": serial, "returncode": res.returncode, "output": (res.stdout + res.stderr).strip()}


def resize_android_display(serial: str, width: int, height: int, density: Optional[int] = None) -> dict:
    """Fast dynamic screen-size / DPI override on an already running emulator without creating a new AVD."""
    adb = _require_tool("adb", ("platform-tools/adb",))
    run_cmd([adb, "-s", serial, "shell", "wm", "size", f"{width}x{height}"], check=True)
    if density is not None:
        run_cmd([adb, "-s", serial, "shell", "wm", "density", str(density)], check=True)
    size_out = run_cmd([adb, "-s", serial, "shell", "wm", "size"], check=False).stdout.strip()
    dens_out = run_cmd([adb, "-s", serial, "shell", "wm", "density"], check=False).stdout.strip()
    return {"serial": serial, "size": size_out, "density": dens_out}


def reset_android_display(serial: str) -> dict:
    adb = _require_tool("adb", ("platform-tools/adb",))
    run_cmd([adb, "-s", serial, "shell", "wm", "size", "reset"], check=False)
    run_cmd([adb, "-s", serial, "shell", "wm", "density", "reset"], check=False)
    return {"serial": serial, "reset": True}


def list_ios_simulators() -> dict:
    xcrun = _require_tool("xcrun")
    res = run_cmd([xcrun, "simctl", "list", "-j", "devices", "available"], check=True)
    return json.loads(res.stdout)


def create_ios_simulator(name: str, device_type: str, runtime: str) -> dict:
    """Create a local iOS Simulator device of a specific form factor (e.g., iPad Pro / iPhone SE)."""
    xcrun = _require_tool("xcrun")
    res = run_cmd([xcrun, "simctl", "create", name, device_type, runtime], check=True)
    return {"udid": res.stdout.strip(), "name": name, "device_type": device_type, "runtime": runtime}
