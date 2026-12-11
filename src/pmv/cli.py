"""Unified CLI entry point (`pmv`) for pstack_mobile_verify."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from pmv.device import (
    boot_android_avd,
    create_android_avd,
    create_ios_simulator,
    list_ios_simulators,
    reset_android_display,
    resize_android_display,
    stop_android_emulator,
)
from pmv.mock import AndroidDeviceController, IOSSimulatorController, UnsupportedPlatformCapabilityError
from pmv.mock_servers import LocalPodcastRssServer, LocalWebDavServer
from pmv.probes import capture_screenshot, dump_ui_nodes, probe_audio_state, probe_logcat, probe_sensor_listeners
from pmv.runner import run_repro_spec
from pmv.sdk import discover_toolchain


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pmv",
        description="pstack_mobile_verify: Agent-oriented mobile bug reproduction & verification harness",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # doctor
    sub.add_parser("doctor", help="Inspect Android SDK, AVDs, iOS Simulators, MadeAgents/mobile-use, and mdh")

    # device
    dev = sub.add_parser("device", help="Provision, boot, stop, or resize Android AVDs and iOS Simulators")
    dev_sub = dev.add_subparsers(dest="dev_cmd", required=True)

    d_create = dev_sub.add_parser("create-avd", help="Create a local Android AVD with custom screen size & DPI")
    d_create.add_argument("--name", required=True)
    d_create.add_argument("--image", default="system-images;android-35;google_apis;arm64-v8a")
    d_create.add_argument("--profile", default="pixel_6")
    d_create.add_argument("--width", type=int)
    d_create.add_argument("--height", type=int)
    d_create.add_argument("--density", type=int)

    d_boot = dev_sub.add_parser("boot", help="Boot an Android AVD and wait until ready")
    d_boot.add_argument("--avd", required=True)
    d_boot.add_argument("--port", type=int, default=5554)
    d_boot.add_argument("--window", action="store_true", help="Show emulator GUI window instead of headless mode")
    d_boot.add_argument("--wipe", action="store_true")

    d_stop = dev_sub.add_parser("stop", help="Stop a running Android emulator")
    d_stop.add_argument("--serial", required=True)

    d_resize = dev_sub.add_parser("resize", help="Override display resolution/DPI on a running Android emulator")
    d_resize.add_argument("--serial", required=True)
    d_resize.add_argument("--width", type=int, required=True)
    d_resize.add_argument("--height", type=int, required=True)
    d_resize.add_argument("--density", type=int)

    d_reset = dev_sub.add_parser("reset-size", help="Reset display size/DPI overrides")
    d_reset.add_argument("--serial", required=True)

    dev_sub.add_parser("list-ios", help="List available local iOS Simulators")
    d_ios_create = dev_sub.add_parser("create-ios", help="Create a local iOS Simulator device")
    d_ios_create.add_argument("--name", required=True)
    d_ios_create.add_argument("--device-type", required=True)
    d_ios_create.add_argument("--runtime", required=True)

    # mock
    mock_p = sub.add_parser("mock", help="Trigger system-level mocks (network, clock, accelerometer, keys, rotation)")
    mock_p.add_argument("--platform", choices=["android", "ios"], default="android")
    mock_p.add_argument("--serial", default="emulator-5554")
    mock_sub = mock_p.add_subparsers(dest="mock_cmd", required=True)

    m_net = mock_sub.add_parser("net", help="Toggle offline/online or throttle emulator network")
    m_net.add_argument("mode", choices=["offline", "online", "throttle"])
    m_net.add_argument("--speed")
    m_net.add_argument("--delay")

    m_time = mock_sub.add_parser("time", help="Override device clock (MMddHHmmyyyy.ss; requires rootable Android image)")
    m_time.add_argument("timestamp")

    m_shake = mock_sub.add_parser("shake", help="Inject accelerometer shake impulses on Android emulator")
    m_shake.add_argument("--cycles", type=int, default=4)
    m_shake.add_argument("--peak-g", type=float, default=28.0)

    m_key = mock_sub.add_parser("key", help="Send physical keyevent (e.g. KEYCODE_VOLUME_UP)")
    m_key.add_argument("key")

    m_rot = mock_sub.add_parser("rotate", help="Set display orientation")
    m_rot.add_argument("orientation", choices=["portrait", "landscape", "reverse-portrait", "reverse-landscape"])

    # probe
    probe_p = sub.add_parser("probe", help="Run deterministic system/UI verification probes")
    probe_p.add_argument("--serial", default="emulator-5554")
    probe_sub = probe_p.add_subparsers(dest="probe_cmd", required=True)

    p_sens = probe_sub.add_parser("sensors", help="Inspect dumpsys sensorservice active listeners")
    p_sens.add_argument("--package")

    probe_sub.add_parser("audio", help="Inspect dumpsys audio STREAM_MUSIC state")

    p_log = probe_sub.add_parser("logcat", help="Inspect filtered logcat tail")
    p_log.add_argument("--pattern")
    p_log.add_argument("--tail", type=int, default=200)

    p_shot = probe_sub.add_parser("screenshot", help="Capture device PNG screenshot")
    p_shot.add_argument("--out", required=True)

    probe_sub.add_parser("ui", help="Dump UIAutomator hierarchy summary")

    # mock-server
    ms_p = sub.add_parser("mock-server", help="Start a local offline mock server (WebDAV or Podcast RSS)")
    ms_sub = ms_p.add_subparsers(dest="ms_cmd", required=True)

    ms_dav = ms_sub.add_parser("webdav", help="Start local WebDAV server with reserved path chars")
    ms_dav.add_argument("--media", required=True)
    ms_dav.add_argument("--port", type=int, default=18080)

    ms_rss = ms_sub.add_parser("rss", help="Start local Podcast RSS + MP3 server")
    ms_rss.add_argument("--media", nargs="+", required=True)
    ms_rss.add_argument("--port", type=int, default=18081)

    # run
    run_p = sub.add_parser("run", help="Execute a Repro Spec YAML and emit verdict + evidence bundle")
    run_p.add_argument("spec")
    run_p.add_argument("--serial", default="emulator-5554")
    run_p.add_argument("--phase", choices=["red", "green"], default="red")
    run_p.add_argument("--driver", choices=["mobile-use-env", "mobile-use-agent", "mdh"], default="mobile-use-env")
    run_p.add_argument("--apk")
    run_p.add_argument("--evidence-dir")
    run_p.add_argument("--var", action="append", default=[], help="Template variable KEY=VALUE for spec paths")

    args = parser.parse_args(argv)

    try:
        if args.cmd == "doctor":
            _print_json(discover_toolchain().to_dict())
            return 0

        if args.cmd == "device":
            if args.dev_cmd == "create-avd":
                _print_json(
                    create_android_avd(
                        args.name,
                        system_image=args.image,
                        device_profile=args.profile,
                        width=args.width,
                        height=args.height,
                        density=args.density,
                    )
                )
            elif args.dev_cmd == "boot":
                _print_json(boot_android_avd(args.avd, headless=not args.window, wipe_data=args.wipe, port=args.port))
            elif args.dev_cmd == "stop":
                _print_json(stop_android_emulator(args.serial))
            elif args.dev_cmd == "resize":
                _print_json(resize_android_display(args.serial, args.width, args.height, args.density))
            elif args.dev_cmd == "reset-size":
                _print_json(reset_android_display(args.serial))
            elif args.dev_cmd == "list-ios":
                _print_json(list_ios_simulators())
            elif args.dev_cmd == "create-ios":
                _print_json(create_ios_simulator(args.name, args.device_type, args.runtime))
            return 0

        if args.cmd == "mock":
            if args.platform == "ios":
                ios = IOSSimulatorController(args.serial)
                if args.mock_cmd == "net":
                    _print_json(ios.set_network(args.mode))
                elif args.mock_cmd == "time":
                    _print_json(ios.set_system_time(args.timestamp))
                else:
                    raise UnsupportedPlatformCapabilityError(f"iOS Simulator does not support `pmv mock {args.mock_cmd}`.")
            else:
                ctrl = AndroidDeviceController(args.serial)
                if args.mock_cmd == "net":
                    _print_json(ctrl.set_network(args.mode, speed=args.speed, delay=args.delay))
                elif args.mock_cmd == "time":
                    _print_json(ctrl.set_system_time(args.timestamp))
                elif args.mock_cmd == "shake":
                    _print_json(ctrl.trigger_shake(cycles=args.cycles, peak_g=args.peak_g))
                elif args.mock_cmd == "key":
                    _print_json(ctrl.keyevent(args.key))
                elif args.mock_cmd == "rotate":
                    _print_json(ctrl.set_rotation(args.orientation))
            return 0

        if args.cmd == "probe":
            if args.probe_cmd == "sensors":
                res = probe_sensor_listeners(args.serial, args.package)
                res.pop("raw", None)
                _print_json(res)
            elif args.probe_cmd == "audio":
                _print_json(probe_audio_state(args.serial))
            elif args.probe_cmd == "logcat":
                _print_json(probe_logcat(args.serial, filter_pattern=args.pattern, tail_lines=args.tail))
            elif args.probe_cmd == "screenshot":
                out = capture_screenshot(args.serial, Path(args.out))
                _print_json({"saved": str(out)})
            elif args.probe_cmd == "ui":
                nodes, _ = dump_ui_nodes(args.serial)
                _print_json([n.to_dict() for n in nodes if n.text or n.content_desc or n.resource_id])
            return 0

        if args.cmd == "mock-server":
            if args.ms_cmd == "webdav":
                srv = LocalWebDavServer(Path(args.media), port=args.port)
                port = srv.start()
                print(f"WebDAV server listening on http://127.0.0.1:{port}/ (Ctrl+C to stop)", flush=True)
            else:
                srv = LocalPodcastRssServer([Path(p) for p in args.media], port=args.port)
                port = srv.start()
                print(f"Podcast RSS server listening on http://127.0.0.1:{port}/feed.xml (Ctrl+C to stop)", flush=True)
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                srv.stop()
            return 0

        if args.cmd == "run":
            variables: dict[str, str] = {}
            for item in args.var:
                k, _, v = item.partition("=")
                if k:
                    variables[k] = v
            verdict = run_repro_spec(
                Path(args.spec),
                serial=args.serial,
                phase=args.phase,
                driver_name=args.driver,
                apk_path=Path(args.apk) if args.apk else None,
                evidence_dir=Path(args.evidence_dir) if args.evidence_dir else None,
                variables=variables,
            )
            _print_json(verdict)
            return 0 if verdict["passed"] else 1

    except UnsupportedPlatformCapabilityError as exc:
        print(json.dumps({"error": "UNSUPPORTED_PLATFORM_CAPABILITY", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
