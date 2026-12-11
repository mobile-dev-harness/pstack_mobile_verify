"""Abstract mobile automation driver contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from pmv.probes import UINode


class MobileDriver(ABC):
    """Common UI & goal execution contract implemented by MadeAgents/mobile-use and mdh adapters."""

    @abstractmethod
    def open_app(self, package: str, activity: Optional[str] = None) -> None:
        ...

    @abstractmethod
    def tap(self, x: int, y: int) -> None:
        ...

    @abstractmethod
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
        ...

    @abstractmethod
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> None:
        ...

    @abstractmethod
    def type_text(self, text: str) -> None:
        ...

    @abstractmethod
    def keyevent(self, key: str) -> None:
        ...

    @abstractmethod
    def screenshot(self, path: Path) -> Path:
        ...

    @abstractmethod
    def run_goal(self, goal: str, max_steps: int = 12) -> dict:
        ...
