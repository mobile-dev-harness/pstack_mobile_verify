"""Host SDK & toolchain discovery for Android, iOS Simulator, MadeAgents/mobile-use, and mdh."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


@dataclass
class ToolchainInfo:
    android_sdk: Optional[str]
    adb: Optional[str]
    emulator: Optional[str]
    avdmanager: Optional[str]
    sdkmanager: Optional[str]
    xcrun: Optional[str]
    ffmpeg: Optional[str]
    mdh: Optional[str]
    mobile_use_installed: bool
    android_system_images: list[str]
    android_avds: list[str]
    connected_android_devices: list[str]
    ios_simulators_count: int

    def to_dict(self) -> dict:
        return asdict(self)


def find_android_sdk() -> Optional[Path]:
    for env_var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env_var)
        if val and Path(val).is_dir():
            return Path(val)
    for candidate in (
        Path.home() / "Library" / "Android" / "sdk",
        Path.home() / "Android" / "Sdk",
        Path("/opt/android-sdk"),
    ):
        if candidate.is_dir():
            return candidate
    return None


def find_tool(name: str, sdk_rel_paths: tuple[str, ...] = ()) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    sdk = find_android_sdk()
    if sdk:
        for rel in sdk_rel_paths:
            cand = sdk / rel
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    return None


def android_env() -> dict[str, str]:
    env = os.environ.copy()
    sdk = find_android_sdk()
    if sdk:
        env.setdefault("ANDROID_HOME", str(sdk))
        env.setdefault("ANDROID_SDK_ROOT", str(sdk))
        extra_paths = [
            str(sdk / "platform-tools"),
            str(sdk / "emulator"),
            str(sdk / "cmdline-tools" / "latest" / "bin"),
        ]
        env["PATH"] = ":".join(extra_paths) + ":" + env.get("PATH", "")
    return env


def run_cmd(
    cmd: list[str],
    *,
    timeout: int = 60,
    check: bool = True,
    env: Optional[dict[str, str]] = None,
    cwd: Optional[str] = None,
    input_text: Optional[str] = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
        env=env if env is not None else android_env(),
        cwd=cwd,
        input=input_text,
    )


def list_android_system_images(sdk: Optional[Path]) -> list[str]:
    if not sdk:
        return []
    root = sdk / "system-images"
    if not root.is_dir():
        return []
    images: list[str] = []
    for api_dir in sorted(root.iterdir()):
        if not api_dir.is_dir():
            continue
        for tag_dir in sorted(api_dir.iterdir()):
            if not tag_dir.is_dir():
                continue
            for abi_dir in sorted(tag_dir.iterdir()):
                if abi_dir.is_dir():
                    images.append(f"system-images;{api_dir.name};{tag_dir.name};{abi_dir.name}")
    return images


def list_android_avds(emulator_bin: Optional[str]) -> list[str]:
    if not emulator_bin:
        return []
    res = run_cmd([emulator_bin, "-list-avds"], check=False, timeout=15)
    if res.returncode != 0:
        return []
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def list_connected_android_devices(adb_bin: Optional[str]) -> list[str]:
    if not adb_bin:
        return []
    res = run_cmd([adb_bin, "devices"], check=False, timeout=15)
    if res.returncode != 0:
        return []
    devices: list[str] = []
    for line in res.stdout.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def count_ios_simulators(xcrun_bin: Optional[str]) -> int:
    if not xcrun_bin:
        return 0
    res = run_cmd([xcrun_bin, "simctl", "list", "devices", "available"], check=False, timeout=15)
    if res.returncode != 0:
        return 0
    return sum(1 for line in res.stdout.splitlines() if "(" in line and ")" in line and "--" not in line)


def discover_toolchain() -> ToolchainInfo:
    sdk = find_android_sdk()
    adb = find_tool("adb", ("platform-tools/adb",))
    emulator = find_tool("emulator", ("emulator/emulator",))
    avdmanager = find_tool("avdmanager", ("cmdline-tools/latest/bin/avdmanager",))
    sdkmanager = find_tool("sdkmanager", ("cmdline-tools/latest/bin/sdkmanager",))
    xcrun = shutil.which("xcrun")
    ffmpeg = shutil.which("ffmpeg")
    mdh = shutil.which("mdh")
    mobile_use_ok = importlib.util.find_spec("mobile_use") is not None

    return ToolchainInfo(
        android_sdk=str(sdk) if sdk else None,
        adb=adb,
        emulator=emulator,
        avdmanager=avdmanager,
        sdkmanager=sdkmanager,
        xcrun=xcrun,
        ffmpeg=ffmpeg,
        mdh=mdh,
        mobile_use_installed=mobile_use_ok,
        android_system_images=list_android_system_images(sdk),
        android_avds=list_android_avds(emulator),
        connected_android_devices=list_connected_android_devices(adb),
        ios_simulators_count=count_ios_simulators(xcrun),
    )
