"""Puppet King: unofficial scripting and test automation for Crusader Kings III.

Windows only (window messages, screen capture, and low-level input hooks).
"""

from .game import Game, PilotError, find_exe, find_user_dir, is_game_running, save_date
from .guardian import Guardian, Report

__version__ = "0.1.0"

__all__ = [
    "Game",
    "Guardian",
    "PilotError",
    "Report",
    "__version__",
    "find_exe",
    "find_user_dir",
    "is_game_running",
    "save_date",
]
