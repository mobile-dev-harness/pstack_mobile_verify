"""Deterministic system & UI probes for Android verification verdicts."""

from __future__ import annotations

import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from pmv.sdk import find_tool, run_cmd


def _adb() -> str:
    path = find_tool("adb", ("platform-tools/adb",))
    if not path:
        raise RuntimeError("`adb` not found.")
    return path


@dataclass
class UINode:
    text: str
    content_desc: str
    resource_id: str
    class_name: str
    clickable: bool
    enabled: bool
    bounds: tuple[int, int, int, int]

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["center"] = self.center
        return d


_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def parse_uiautomator_xml(xml_text: str) -> list[UINode]:
    """Parse Android `uiautomator dump` XML into structured UINode entries."""
    nodes: list[UINode] = []
    start = xml_text.find("<?xml")
    if start == -1:
        start = xml_text.find("<hierarchy")
    if start == -1:
        return nodes
    root = ET.fromstring(xml_text[start:])
    for elem in root.iter("node"):
        m = _BOUNDS_RE.match(elem.attrib.get("bounds", ""))
        if not m:
            continue
        bounds = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
        nodes.append(
            UINode(
                text=elem.attrib.get("text", ""),
                content_desc=elem.attrib.get("content-desc", ""),
                resource_id=elem.attrib.get("resource-id", ""),
                class_name=elem.attrib.get("class", ""),
                clickable=elem.attrib.get("clickable", "false") == "true",
                enabled=elem.attrib.get("enabled", "true") == "true",
                bounds=bounds,
            )
        )
    return nodes


def find_ui_node(
    nodes: list[UINode],
    *,
    text: Optional[str] = None,
    text_contains: Optional[str] = None,
    content_desc: Optional[str] = None,
    content_desc_contains: Optional[str] = None,
    resource_id_suffix: Optional[str] = None,
) -> Optional[UINode]:
    for n in nodes:
        if text is not None and n.text != text:
            continue
        if text_contains is not None and text_contains.lower() not in n.text.lower():
            continue
        if content_desc is not None and n.content_desc != content_desc:
            continue
        if content_desc_contains is not None and content_desc_contains.lower() not in n.content_desc.lower():
            continue
        if resource_id_suffix is not None and not n.resource_id.endswith(resource_id_suffix):
            continue
        return n
    return None


_U2_CACHE: dict[str, object] = {}


def dump_ui_nodes(serial: str) -> tuple[list[UINode], str]:
    """
    Dump the live Android UI hierarchy.
    Prefers `uiautomator2` (immune to `ERROR: could not get idle state` during live audio/video playback),
    with automatic fallback to `adb shell uiautomator dump`.
    """
    try:
        import uiautomator2 as u2

        dev = _U2_CACHE.get(serial)
        if dev is None:
            dev = u2.connect(serial)
            _U2_CACHE[serial] = dev
        raw = dev.dump_hierarchy()
        if raw and "<hierarchy" in raw:
            return parse_uiautomator_xml(raw), raw
    except Exception:
        _U2_CACHE.pop(serial, None)

    adb = _adb()
    run_cmd([adb, "-s", serial, "shell", "rm", "-f", "/sdcard/pmv_uidump.xml"], check=False, timeout=10)
    run_cmd([adb, "-s", serial, "shell", "uiautomator", "dump", "/sdcard/pmv_uidump.xml"], check=False, timeout=20)
    res = run_cmd([adb, "-s", serial, "shell", "cat", "/sdcard/pmv_uidump.xml"], check=False, timeout=15)
    raw = res.stdout
    return parse_uiautomator_xml(raw), raw


def capture_screenshot(serial: str, output_path: Path) -> Path:
    adb = _adb()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([adb, "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=20, check=True)
    output_path.write_bytes(proc.stdout)
    return output_path


def _resolve_package_uid(serial: str, package: str) -> Optional[str]:
    adb = _adb()
    out = run_cmd([adb, "-s", serial, "shell", "pm", "list", "packages", "-U", package], check=False, timeout=10).stdout
    for line in out.splitlines():
        if f"package:{package} " in line and "uid:" in line:
            return line.split("uid:", 1)[1].strip().split()[0]
    return None


def parse_sensorservice_active_connections(
    raw: str,
    package_filter: Optional[str] = None,
    uid_filter: Optional[str] = None,
) -> list[str]:
    """
    Parse Android `dumpsys sensorservice` Active connections section.
    Android often prints the Java listener class name (e.g. `de.danoeh.antennapod.playback...ShakeListener`)
    without the `.debug` applicationIdSuffix, alongside `| uid <uid>`.
    """
    match_tokens: list[str] = []
    if package_filter:
        match_tokens.append(package_filter)
        for suffix in (".debug", ".release"):
            if package_filter.endswith(suffix):
                match_tokens.append(package_filter[: -len(suffix)])
    if uid_filter:
        match_tokens.append(f"uid {uid_filter}")

    in_connections = False
    active_connections: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if "active connections" in stripped.lower():
            in_connections = True
            continue
        if in_connections and (
            stripped.startswith("Previous Registrations") or stripped.endswith("direct connections")
        ):
            in_connections = False
            continue
        if in_connections and "| uid " in stripped:
            if not match_tokens or any(tok in stripped for tok in match_tokens):
                active_connections.append(stripped)
    return active_connections


def probe_sensor_listeners(serial: str, package_filter: Optional[str] = None) -> dict:
    """Inspect `dumpsys sensorservice` for active sensor connections (critical for ShakeListener leak proofs)."""
    adb = _adb()
    raw = run_cmd([adb, "-s", serial, "shell", "dumpsys", "sensorservice"], check=True, timeout=20).stdout
    uid = _resolve_package_uid(serial, package_filter) if package_filter else None
    active_connections = parse_sensorservice_active_connections(raw, package_filter=package_filter, uid_filter=uid)

    base_pkg = package_filter[:-6] if package_filter and package_filter.endswith(".debug") else package_filter
    matching_lines = [
        line.strip()
        for line in raw.splitlines()
        if (
            package_filter is None
            or package_filter in line
            or (base_pkg and base_pkg in line)
            or (uid and f"uid={uid}" in line)
            or (uid and f"uid {uid}" in line)
        )
        and ("WakeLockRefCount" in line or "samplingPeriod" in line or "package=" in line)
    ]
    return {
        "serial": serial,
        "package_filter": package_filter,
        "resolved_uid": uid,
        "active_connections": active_connections,
        "matching_lines": matching_lines,
        "active_count": len(active_connections),
        "raw": raw,
    }


def probe_audio_state(serial: str) -> dict:
    """Inspect `dumpsys audio` for music stream volume index and active playback configurations."""
    adb = _adb()
    raw = run_cmd([adb, "-s", serial, "shell", "dumpsys", "audio"], check=True, timeout=20).stdout
    music_block: list[str] = []
    in_music = False
    for line in raw.splitlines():
        if "- STREAM_MUSIC:" in line:
            in_music = True
            music_block.append(line)
            continue
        if in_music:
            if line.startswith("- STREAM_"):
                break
            music_block.append(line)
            if len(music_block) >= 12:
                break
    return {
        "serial": serial,
        "stream_music_summary": "\n".join(music_block),
        "raw_length": len(raw),
    }


def probe_logcat(serial: str, *, filter_pattern: Optional[str] = None, tail_lines: int = 200) -> dict:
    adb = _adb()
    res = run_cmd([adb, "-s", serial, "logcat", "-d", "-t", str(tail_lines)], check=False, timeout=15)
    lines = res.stdout.splitlines()
    if filter_pattern:
        rx = re.compile(filter_pattern)
        matched = [line for line in lines if rx.search(line)]
    else:
        matched = lines
    return {"serial": serial, "matched_count": len(matched), "lines": matched}


def clear_logcat(serial: str) -> None:
    adb = _adb()
    run_cmd([adb, "-s", serial, "logcat", "-c"], check=False, timeout=10)
