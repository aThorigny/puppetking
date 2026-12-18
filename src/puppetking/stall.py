"""Warn when a step runs far longer than usual.

A step is abnormally long when it exceeds 3 times its usual duration (from the
timing journal) **and** its usual duration plus 2 minutes. The watchdog only
warns: it never stops or restarts the game, and existing timeouts keep the
last word.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, Protocol

STALL_FACTOR = 3.0
STALL_MARGIN_S = 120.0


class _Timer(Protocol):
    daemon: bool

    def start(self) -> None: ...

    def cancel(self) -> None: ...


TimerFactory = Callable[[float, Callable[[], None]], _Timer]


def stall_threshold(usual_s: float) -> float:
    """Seconds after which a step whose usual duration is ``usual_s`` is abnormally long."""
    return max(STALL_FACTOR * usual_s, usual_s + STALL_MARGIN_S)


def _thread_timer(interval: float, function: Callable[[], None]) -> _Timer:
    return threading.Timer(interval, function)


class StallWatchdog:
    """Start one daemon timer per measured step and call ``on_stall`` at most once per step."""

    def __init__(
        self,
        on_stall: Callable[[dict[str, Any]], None],
        timer_factory: TimerFactory | None = None,
    ) -> None:
        self._on_stall = on_stall
        self._timer_factory: TimerFactory = timer_factory or _thread_timer

    def arm(self, step: dict[str, Any]) -> None:
        """Start a timer for ``step`` when it has a usual duration (``expected_s``)."""
        usual = step.get("expected_s")
        if not isinstance(usual, (int, float)) or usual <= 0:
            return
        threshold = stall_threshold(float(usual))
        step["threshold_s"] = threshold

        def _fire() -> None:
            try:
                if step.get("ended") or step.get("slow"):
                    return
                step["slow"] = True
                self._on_stall(step)
            except Exception:  # noqa: BLE001
                return

        timer = self._timer_factory(threshold, _fire)
        timer.daemon = True
        step["timer"] = timer
        timer.start()

    @staticmethod
    def disarm(step: dict[str, Any]) -> None:
        """Cancel the timer of ``step`` (it ended)."""
        step["ended"] = True
        timer = step.pop("timer", None)
        if timer is not None:
            try:
                timer.cancel()
            except Exception:  # noqa: BLE001
                return


__all__ = ["STALL_FACTOR", "STALL_MARGIN_S", "StallWatchdog", "stall_threshold"]
