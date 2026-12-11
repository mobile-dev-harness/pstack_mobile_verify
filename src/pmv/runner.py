"""Repro Spec YAML runner executing pstack mobile verification plans and capturing evidence bundles."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml

from pmv.device import reset_android_display, resize_android_display
from pmv.drivers import MdhDriver, MobileUseAgentDriver, MobileUseEnvDriver
from pmv.mock import AndroidDeviceController
from pmv.mock_servers import LocalPodcastRssServer, LocalWebDavServer
from pmv.probes import (
    capture_screenshot,
    clear_logcat,
    dump_ui_nodes,
    find_ui_node,
    probe_audio_state,
    probe_logcat,
    probe_sensor_listeners,
)
from pmv.sdk import find_tool, run_cmd


def _expand_str(val: str, variables: dict[str, str]) -> str:
    out = val
    for k, v in variables.items():
        out = out.replace("{" + k + "}", v)
    return os.path.expandvars(out)


def _build_driver(driver_name: str, serial: str):
    if driver_name == "mobile-use-env":
        return MobileUseEnvDriver(serial)
    if driver_name == "mobile-use-agent":
        return MobileUseAgentDriver(serial)
    if driver_name == "mdh":
        return MdhDriver(serial)
    raise ValueError(f"Unknown driver `{driver_name}`; expected mobile-use-env|mobile-use-agent|mdh")


def run_repro_spec(
    spec_path: Path,
    *,
    serial: str,
    phase: str = "red",
    driver_name: str = "mobile-use-env",
    apk_path: Optional[Path] = None,
    evidence_dir: Optional[Path] = None,
    variables: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """
    Execute a Repro Spec YAML against an active Android emulator/device and emit a structured verdict.
    `phase` is `"red"` (unmodified buggy build) or `"green"` (fixed build).
    """
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    case_id = spec["id"]
    package = spec["app"]["package"]
    out_dir = evidence_dir or (Path("evidence") / case_id / phase)
    out_dir.mkdir(parents=True, exist_ok=True)
    vars_map = dict(variables or {})
    if "PMV_FIXTURE_DIR" in os.environ and "FIXTURE_DIR" not in vars_map:
        vars_map["FIXTURE_DIR"] = os.environ["PMV_FIXTURE_DIR"]

    adb = find_tool("adb", ("platform-tools/adb",))
    if not adb:
        raise RuntimeError("`adb` not found.")

    if apk_path is not None:
        run_cmd([adb, "-s", serial, "install", "-r", "-t", str(apk_path)], check=True, timeout=120)

    controller = AndroidDeviceController(serial)
    driver = _build_driver(driver_name, serial)
    clear_logcat(serial)

    step_results: list[dict[str, Any]] = []
    probe_values: dict[str, Any] = {}
    servers: dict[str, Any] = {}
    resized = False

    try:
        # Optional device display override from spec
        disp = spec.get("device", {}).get("display")
        if disp:
            resize_android_display(serial, int(disp["width"]), int(disp["height"]), disp.get("density"))
            resized = True

        for idx, step in enumerate(spec.get("steps", []), start=1):
            action = step["action"]
            rec: dict[str, Any] = {"index": idx, "action": action}
            if action == "clear_app_data":
                pkg = step.get("package", package)
                run_cmd([adb, "-s", serial, "shell", "pm", "clear", pkg], check=False)
                rec["package"] = pkg
            elif action == "grant_permissions":
                pkg = step.get("package", package)
                for perm in step.get("permissions", []):
                    if perm == "MANAGE_EXTERNAL_STORAGE":
                        run_cmd([adb, "-s", serial, "shell", "appops", "set", pkg, "MANAGE_EXTERNAL_STORAGE", "allow"], check=False)
                    else:
                        run_cmd([adb, "-s", serial, "shell", "pm", "grant", pkg, perm], check=False)
                rec["granted"] = step.get("permissions", [])
            elif action == "push_file":
                local_p = Path(_expand_str(str(step["local"]), vars_map))
                remote_p = _expand_str(str(step["remote"]), vars_map)
                rec["result"] = controller.push_file(local_p, remote_p)
            elif action == "start_webdav_server":
                name = step.get("name", "webdav")
                media_p = Path(_expand_str(str(step["media"]), vars_map))
                srv = LocalWebDavServer(
                    media_p,
                    port=int(step.get("port", 18080)),
                    dir_name=step.get("dir_name", "Season #1 [100%]"),
                    file_name=step.get("file_name", "Episode #01?.mp4"),
                )
                port = srv.start()
                servers[name] = srv
                if step.get("reverse", True):
                    controller.reverse_port(port, port)
                rec["port"] = port
            elif action == "start_rss_server":
                name = step.get("name", "rss")
                files = [Path(_expand_str(str(p), vars_map)) for p in step["media_files"]]
                srv = LocalPodcastRssServer(files, port=int(step.get("port", 18081)))
                port = srv.start()
                servers[name] = srv
                if step.get("reverse", True):
                    controller.reverse_port(port, port)
                rec["port"] = port
            elif action == "probe_mock_server":
                srv_name = step.get("server", "webdav")
                save_as = step.get("save_as", "mock_server")
                srv = servers[srv_name]
                reqs = [r.to_dict() for r in srv.requests]
                (out_dir / f"probe-{save_as}.json").write_text(json.dumps(reqs, indent=2, ensure_ascii=False), encoding="utf-8")
                summary = {
                    "total_requests": len(reqs),
                    "status_404_count": sum(1 for r in reqs if r["status"] == 404),
                    "status_207_count": sum(1 for r in reqs if r["status"] == 207),
                    "status_media_ok_count": sum(1 for r in reqs if r["status"] in (200, 206) and r["method"] == "GET"),
                    "has_404": any(r["status"] == 404 for r in reqs),
                    "has_dir_match": any(r["note"] == "dir-match" for r in reqs),
                    "has_file_match": any(r["note"] == "file-match" for r in reqs),
                    "requests": reqs,
                }
                probe_values[save_as] = summary
                rec["probe"] = summary
            elif action == "open_app":
                driver.open_app(step.get("package", package), step.get("activity"))
            elif action == "shell":
                cmd_args = [_expand_str(str(a), vars_map) for a in step["args"]]
                out = run_cmd([adb, "-s", serial, "shell", *cmd_args], check=step.get("check", True)).stdout.strip()
                rec["output"] = out[:400]
            elif action == "tap":
                driver.tap(int(step["x"]), int(step["y"]))
            elif action == "tap_selector":
                x_ratio = step.get("x_ratio")
                y_ratio = step.get("y_ratio")
                if x_ratio is not None or y_ratio is not None:
                    deadline = time.time() + float(step.get("timeout_sec", 10.0))
                    node = None
                    while time.time() < deadline:
                        nodes, _ = dump_ui_nodes(serial)
                        node = find_ui_node(
                            nodes,
                            text=step.get("text"),
                            text_contains=step.get("text_contains"),
                            content_desc=step.get("content_desc"),
                            content_desc_contains=step.get("content_desc_contains"),
                            resource_id_suffix=step.get("resource_id_suffix"),
                        )
                        if node is not None:
                            break
                        time.sleep(0.5)
                    if node is None:
                        raise TimeoutError(f"UI node not found for step {idx}: {step}")
                    x1, y1, x2, y2 = node.bounds
                    tx = int(x1 + (x2 - x1) * float(x_ratio if x_ratio is not None else 0.5))
                    ty = int(y1 + (y2 - y1) * float(y_ratio if y_ratio is not None else 0.5))
                    driver.tap(tx, ty)
                    rec["tapped"] = {**node.to_dict(), "tap_point": [tx, ty]}
                else:
                    node = driver.tap_selector(
                        text=step.get("text"),
                        text_contains=step.get("text_contains"),
                        content_desc=step.get("content_desc"),
                        content_desc_contains=step.get("content_desc_contains"),
                        resource_id_suffix=step.get("resource_id_suffix"),
                        timeout_sec=float(step.get("timeout_sec", 10.0)),
                    )
                    rec["tapped"] = node.to_dict()
            elif action == "tap_selector_optional":
                try:
                    node = driver.tap_selector(
                        text=step.get("text"),
                        text_contains=step.get("text_contains"),
                        content_desc=step.get("content_desc"),
                        content_desc_contains=step.get("content_desc_contains"),
                        resource_id_suffix=step.get("resource_id_suffix"),
                        timeout_sec=float(step.get("timeout_sec", 2.5)),
                    )
                    rec["tapped"] = node.to_dict()
                except TimeoutError:
                    rec["tapped"] = None
            elif action == "swipe":
                driver.swipe(int(step["x1"]), int(step["y1"]), int(step["x2"]), int(step["y2"]), int(step.get("duration_ms", 300)))
            elif action == "type_text":
                driver.type_text(_expand_str(str(step["text"]), vars_map))
            elif action == "keyevent":
                driver.keyevent(str(step["key"]))
            elif action == "sleep":
                time.sleep(float(step["seconds"]))
            elif action == "mock_network":
                rec["result"] = controller.set_network(step["mode"], speed=step.get("speed"), delay=step.get("delay"))
            elif action == "mock_shake":
                rec["result"] = controller.trigger_shake(
                    cycles=int(step.get("cycles", 4)),
                    peak_g=float(step.get("peak_g", 28.0)),
                )
            elif action == "mock_time":
                rec["result"] = controller.set_system_time(str(step["timestamp"]))
            elif action == "mock_bg_resume":
                rec["result"] = controller.background_and_resume(
                    step.get("package", package),
                    step.get("activity"),
                    float(step.get("pause_sec", 2.0)),
                )
            elif action == "goal":
                rec["result"] = driver.run_goal(str(step["prompt"]), max_steps=int(step.get("max_steps", 12)))
            elif action == "screenshot":
                shot_name = step.get("name", f"step-{idx:02d}.png")
                shot_path = driver.screenshot(out_dir / shot_name)
                rec["screenshot"] = str(shot_path)
            elif action == "probe_sensors":
                name = step.get("save_as", "sensors")
                res = probe_sensor_listeners(serial, step.get("package", package))
                (out_dir / f"probe-{name}.txt").write_text(res["raw"], encoding="utf-8")
                probe_values[name] = {
                    "active_count": res["active_count"],
                    "active_connections": res["active_connections"],
                    "matching_lines": res["matching_lines"][:20],
                }
                rec["probe"] = probe_values[name]
            elif action == "probe_audio":
                name = step.get("save_as", "audio")
                res = probe_audio_state(serial)
                (out_dir / f"probe-{name}.txt").write_text(res["stream_music_summary"], encoding="utf-8")
                probe_values[name] = res
                rec["probe"] = res
            elif action == "probe_ui":
                name = step.get("save_as", "ui")
                nodes, raw_xml = dump_ui_nodes(serial)
                (out_dir / f"probe-{name}.xml").write_text(raw_xml, encoding="utf-8")
                hit = find_ui_node(
                    nodes,
                    text=step.get("text"),
                    text_contains=step.get("text_contains"),
                    content_desc=step.get("content_desc"),
                    content_desc_contains=step.get("content_desc_contains"),
                    resource_id_suffix=step.get("resource_id_suffix"),
                )
                all_texts = [n.text for n in nodes if n.text]
                probe_values[name] = {
                    "found": hit is not None,
                    "node": hit.to_dict() if hit else None,
                    "total_nodes": len(nodes),
                    "texts": all_texts[:30],
                    "texts_csv": ",".join(all_texts[:30]),
                }
                rec["probe"] = probe_values[name]
            elif action == "probe_logcat":
                name = step.get("save_as", "logcat")
                res = probe_logcat(serial, filter_pattern=step.get("pattern"), tail_lines=int(step.get("tail_lines", 300)))
                (out_dir / f"probe-{name}.txt").write_text("\n".join(res["lines"]), encoding="utf-8")
                probe_values[name] = {"matched_count": res["matched_count"], "sample": res["lines"][:10]}
                rec["probe"] = probe_values[name]
            else:
                raise ValueError(f"Unknown step action `{action}` in {spec_path}")

            step_results.append(rec)
    finally:
        for srv in servers.values():
            try:
                srv.stop()
            except Exception:
                pass
        if resized:
            reset_android_display(serial)

    # Evaluate phase-specific assertions
    assertions = spec.get("assertions", {}).get(phase, [])
    assertion_results: list[dict[str, Any]] = []
    all_passed = True
    for a in assertions:
        probe_key = a["probe"]
        field = a["field"]
        op = a["op"]
        expected = a["value"]
        actual = probe_values.get(probe_key, {}).get(field)
        passed = False
        if op == "==":
            passed = actual == expected
        elif op == "!=":
            passed = actual != expected
        elif op == ">=":
            passed = actual is not None and actual >= expected
        elif op == "<=":
            passed = actual is not None and actual <= expected
        elif op == ">":
            passed = actual is not None and actual > expected
        elif op == "contains":
            passed = actual is not None and str(expected) in str(actual)
        assertion_results.append(
            {"probe": probe_key, "field": field, "op": op, "expected": expected, "actual": actual, "passed": passed}
        )
        if not passed:
            all_passed = False

    verdict = {
        "case_id": case_id,
        "phase": phase,
        "driver": getattr(driver, "backend_name", driver_name),
        "serial": serial,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "passed": all_passed,
        "assertions": assertion_results,
        "probes": probe_values,
        "steps": step_results,
    }
    (out_dir / "verdict.json").write_text(json.dumps(verdict, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return verdict
