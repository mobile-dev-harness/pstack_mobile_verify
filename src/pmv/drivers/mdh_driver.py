"""Optional adapter for mobile-dev-harness (`mdh`) CLI when installed on the host."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from pmv.drivers.mobile_use_driver import MobileUseEnvDriver
from pmv.sdk import find_tool, run_cmd


class MdhDriver(MobileUseEnvDriver):
    """Delegates UI observation/taps to `mobile-dev-harness` (`mdh`) if available."""

    def __init__(self, serial: str):
        super().__init__(serial)
        self.mdh = find_tool("mdh")
        if not self.mdh:
            raise RuntimeError("`mdh` CLI not found in PATH. Install mobile-dev-harness or use `--driver mobile-use-env`.")

    def observe(self) -> str:
        return run_cmd([self.mdh, "observe"], check=True).stdout

    def tap_label(self, label: str) -> str:
        return run_cmd([self.mdh, "tap", label], check=True).stdout
