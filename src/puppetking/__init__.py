"""Puppet King: unofficial scripting and test automation for Crusader Kings III.

Windows only (window messages, screen capture, and low-level input hooks).

The public names below are imported on first use, so that importing a submodule
such as ``puppetking.pytest_plugin`` does not load the Windows-only modules.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

__version__ = "0.4.0"

_EXPORTS = {
    "CleanupPlan": "cleanup",
    "CleanupPolicy": "cleanup",
    "CleanupResult": "cleanup",
    "plan_cleanup": "cleanup",
    "run_cleanup": "cleanup",
    "Game": "game",
    "GameBusy": "game",
    "HistoryEntry": "game",
    "PilotError": "game",
    "WaitTimeout": "game",
    "find_exe": "game",
    "find_user_dir": "game",
    "game_turn": "game",
    "is_game_running": "game",
    "save_date": "game",
    "Experiment": "experiment",
    "compare": "experiment",
    "compare_launches": "experiment",
    "read_experiment": "experiment",
    "Guardian": "guardian",
    "Report": "guardian",
    "Explanation": "live_explain",
    "LiveQueryError": "live_query",
    "LoadCheckResult": "load_check",
    "check_load": "load_check",
    "Mouse": "mouse",
    "MouseRefused": "mouse",
    "Save": "save",
    "Change": "save_diff",
    "SaveDiff": "save_diff",
    "SaveError": "save_errors",
    "SaveFormatError": "save_errors",
    "SavePathError": "save_errors",
    "Character": "save_views",
    "CaptureEntry": "screen",
    "Screen": "screen",
    "text_matches": "screen",
    "Series": "series",
    "SnapshotError": "snapshot",
    "SnapshotFormatError": "snapshot",
    "check_snapshot": "snapshot",
    "SoftCheck": "soft_check",
    "SoftCheckError": "soft_check",
    "soft_checks": "soft_check",
    "Speed": "speed",
    "SpeedError": "speed",
    "measure_speed": "speed",
    "read_status": "status",
    "read_values": "save_values",
    "Track": "track",
    "TrackError": "track",
    "TrackPoint": "track",
    "track_saves": "track",
    "track_values": "track",
}

__all__ = [
    "CaptureEntry",
    "Change",
    "Character",
    "CleanupPlan",
    "CleanupPolicy",
    "CleanupResult",
    "Experiment",
    "Explanation",
    "Game",
    "GameBusy",
    "Guardian",
    "HistoryEntry",
    "LiveQueryError",
    "LoadCheckResult",
    "Mouse",
    "MouseRefused",
    "PilotError",
    "Report",
    "Save",
    "SaveDiff",
    "SaveError",
    "SaveFormatError",
    "SavePathError",
    "Screen",
    "Series",
    "SnapshotError",
    "SnapshotFormatError",
    "SoftCheck",
    "SoftCheckError",
    "Speed",
    "SpeedError",
    "Track",
    "TrackError",
    "TrackPoint",
    "WaitTimeout",
    "__version__",
    "check_load",
    "check_snapshot",
    "compare",
    "compare_launches",
    "find_exe",
    "find_user_dir",
    "game_turn",
    "is_game_running",
    "measure_speed",
    "plan_cleanup",
    "read_experiment",
    "read_status",
    "read_values",
    "run_cleanup",
    "save_date",
    "soft_checks",
    "text_matches",
    "track_saves",
    "track_values",
]

if TYPE_CHECKING:
    from .cleanup import (
        CleanupPlan,
        CleanupPolicy,
        CleanupResult,
        plan_cleanup,
        run_cleanup,
    )
    from .experiment import Experiment, compare, compare_launches, read_experiment
    from .game import (
        Game,
        GameBusy,
        HistoryEntry,
        PilotError,
        WaitTimeout,
        find_exe,
        find_user_dir,
        game_turn,
        is_game_running,
        save_date,
    )
    from .guardian import Guardian, Report
    from .live_explain import Explanation
    from .live_query import LiveQueryError
    from .load_check import LoadCheckResult, check_load
    from .mouse import Mouse, MouseRefused
    from .save import Save
    from .save_diff import Change, SaveDiff
    from .save_errors import SaveError, SaveFormatError, SavePathError
    from .save_values import read_values
    from .save_views import Character
    from .screen import CaptureEntry, Screen, text_matches
    from .series import Series
    from .snapshot import SnapshotError, SnapshotFormatError, check_snapshot
    from .soft_check import SoftCheck, SoftCheckError, soft_checks
    from .speed import Speed, SpeedError, measure_speed
    from .status import read_status
    from .track import Track, TrackError, TrackPoint, track_saves, track_values


def __getattr__(name: str) -> object:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted([*globals(), *_EXPORTS])
