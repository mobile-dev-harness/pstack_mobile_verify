"""
MadeAgents/mobile-use driver integration.

Provides two modes built directly on https://github.com/MadeAgents/mobile-use:
1. `MobileUseEnvDriver`: drives the real `mobile_use.environment.mobile_environ.Environment`
   (with custom pmv DeviceController actions registered via `env.register_action(...)`)
   paired with UIAutomator semantic selectors for deterministic CI/local reproduction.
2. `MobileUseAgentDriver`: dynamically generates a `mobileuse.yaml` pointing to the active
   emulator serial and runs `mobile_use.Agent.from_params({"type": "MultiAgent", ...})`
   for VLM-guided autonomous GUI navigation & hierarchical reflection.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Optional

import yaml

from pmv.drivers.base import MobileDriver
from pmv.mock import AndroidDeviceController
from pmv.probes import UINode, capture_screenshot, dump_ui_nodes, find_ui_node, probe_sensor_listeners
from pmv.sdk import find_tool, run_cmd


class MobileUseEnvDriver(MobileDriver):
    """Deterministic driver backed by MadeAgents/mobile-use `Environment` + `Action` primitives."""

    def __init__(self, serial: str, *, wait_after_action: float = 0.6):
        self.serial = serial
        self.wait_after_action = wait_after_action
        self.controller = AndroidDeviceController(serial)
        self.adb = find_tool("adb", ("platform-tools/adb",))
        self.env = None
        self._action_cls = None
        self._init_mobile_use_env()

    def _init_mobile_use_env(self) -> None:
        try:
            from mobile_use.environment.mobile_environ import Environment
            from mobile_use.schema.schema import Action

            self.env = Environment(
                serial_no=self.serial,
                go_home=False,
                wait_after_action_seconds=self.wait_after_action,
            )
            self._action_cls = Action

            # Register pmv system-mock actions directly into MadeAgents/mobile-use's action space!
            ctrl = self.controller
            self.env.register_action("pmv_mock_network", lambda _env, mode="offline": str(ctrl.set_network(mode)))
            self.env.register_action("pmv_mock_shake", lambda _env, cycles=4: str(ctrl.trigger_shake(cycles=cycles)))
            self.env.register_action("pmv_mock_time", lambda _env, timestamp: str(ctrl.set_system_time(timestamp)))
            self.env.register_action(
                "pmv_probe_sensors",
                lambda _env, package=None: str(probe_sensor_listeners(ctrl.serial, package)["active_count"]),
            )
        except Exception:
            # Graceful fallback to direct adb if mobile_use is not installed in the active interpreter
            self.env = None
            self._action_cls = None

    @property
    def backend_name(self) -> str:
        return "madeagents-mobile-use-env" if self.env is not None else "adb-fallback"

    def _exec_action(self, name: str, params: dict) -> Optional[str]:
        if self.env is not None and self._action_cls is not None:
            return self.env.execute_action(self._action_cls(name=name, parameters=params))
        return None

    def open_app(self, package: str, activity: Optional[str] = None) -> None:
        if activity:
            run_cmd([self.adb, "-s", self.serial, "shell", "am", "start", "-n", f"{package}/{activity}"], check=True)
        elif self.env is not None:
            self._exec_action("open", {"text": package})
        else:
            run_cmd([self.adb, "-s", self.serial, "shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"], check=True)
        time.sleep(self.wait_after_action)

    def tap(self, x: int, y: int) -> None:
        if self.env is not None:
            self._exec_action("click", {"coordinate": [x, y]})
        else:
            run_cmd([self.adb, "-s", self.serial, "shell", "input", "tap", str(x), str(y)], check=True)
        time.sleep(self.wait_after_action)

    def tap_selector(
        self,
        *,
        text: Optional[str] = None,
        text_contains: Optional[str] = None,
        content_desc: Optional[str] = None,
        content_desc_contains: Optional[str] = None,
        resource_id_suffix: Optional[str] = None,
        timeout_sec: float = 10.0,
    ) -> UINode:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            nodes, _ = dump_ui_nodes(self.serial)
            hit = find_ui_node(
                nodes,
                text=text,
                text_contains=text_contains,
                content_desc=content_desc,
                content_desc_contains=content_desc_contains,
                resource_id_suffix=resource_id_suffix,
            )
            if hit is not None:
                cx, cy = hit.center
                self.tap(cx, cy)
                return hit
            time.sleep(0.7)
        raise TimeoutError(
            f"UI node not found within {timeout_sec}s: text={text!r} text_contains={text_contains!r} "
            f"content_desc={content_desc!r} resource_id_suffix={resource_id_suffix!r}"
        )

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> None:
        run_cmd(
            [self.adb, "-s", self.serial, "shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)],
            check=True,
        )
        time.sleep(self.wait_after_action)

    def type_text(self, text: str) -> None:
        if self.env is not None:
            self._exec_action("type", {"text": text})
        else:
            escaped = text.replace(" ", "%s")
            run_cmd([self.adb, "-s", self.serial, "shell", "input", "text", escaped], check=True)
        time.sleep(self.wait_after_action)

    def keyevent(self, key: str) -> None:
        if self.env is not None:
            self._exec_action("key", {"text": key})
        else:
            self.controller.keyevent(key)
        time.sleep(0.3)

    def screenshot(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if self.env is not None:
            state = self.env.get_state()
            state.pixels.save(path)
            return path
        return capture_screenshot(self.serial, path)

    def run_goal(self, goal: str, max_steps: int = 12) -> dict:
        raise NotImplementedError(
            "Natural-language `run_goal` requires VLM credentials via `MobileUseAgentDriver` "
            "(set PMV_VLM_API_KEY, PMV_VLM_BASE_URL, PMV_VLM_MODEL and pass `--driver mobile-use-agent`)."
        )


class MobileUseAgentDriver(MobileUseEnvDriver):
    """Autonomous VLM GUI Agent driver powered by MadeAgents/mobile-use `MultiAgent`."""

    def __init__(
        self,
        serial: str,
        *,
        model_name: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        agent_type: str = "MultiAgent",
    ):
        super().__init__(serial)
        self.model_name = model_name or os.environ.get("PMV_VLM_MODEL", "qwen2.5-vl-72b-instruct")
        self.api_key = api_key or os.environ.get("PMV_VLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self.base_url = base_url or os.environ.get("PMV_VLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
        self.agent_type = agent_type

    def run_goal(self, goal: str, max_steps: int = 12) -> dict:
        if not self.api_key or not self.base_url:
            raise RuntimeError(
                "MadeAgents/mobile-use MultiAgent requires PMV_VLM_API_KEY and PMV_VLM_BASE_URL "
                "(or OPENAI_API_KEY / OPENAI_BASE_URL) to be configured."
            )
        import mobile_use

        cfg = {
            "vlm": {
                "model_name": self.model_name,
                "api_key": self.api_key,
                "base_url": self.base_url,
                "max_tokens": 1024,
                "temperature": 0,
            },
            "env": {
                "serial_no": self.serial,
            },
            "operator": {"enabled": True, "name": "Operator", "prompt_config": "operator.yaml"},
            "answer_agent": {"enabled": True, "name": "AnswerAgent", "prompt_config": "answer_agent.yaml"},
            "reflector": {"enabled": True},
            "trajectory_reflector": {"enabled": True},
            "global_reflector": {"enabled": True},
            "progressor": {"enabled": True},
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as tf:
            yaml.safe_dump(cfg, tf, sort_keys=False)
            cfg_path = tf.name

        try:
            agent = mobile_use.Agent.from_params({"type": self.agent_type, "config_path": cfg_path})
            agent.set_max_steps(max_steps)
            agent.run(input_content=goal)
            return {
                "driver": "madeagents-mobile-use-agent",
                "agent_type": self.agent_type,
                "goal": goal,
                "status": str(getattr(agent, "status", "COMPLETED")),
                "steps": int(getattr(agent, "curr_step_idx", 0)),
            }
        finally:
            Path(cfg_path).unlink(missing_ok=True)
