"""Puppet King: unofficial scripting and test automation for Crusader Kings III.

Windows only (window messages, screen capture, and low-level input hooks).
"""

from .game import Game, PilotError, find_exe, find_user_dir, is_game_running, save_date
from .guardian import Guardian, Report
from .mouse import Mouse
from .screen import Screen, text_matches

__version__ = "0.1.1"

__all__ = [
    "Game",
    "Guardian",
    "Mouse",
    "PilotError",
    "Report",
    "Screen",
    "__version__",
    "find_exe",
    "find_user_dir",
    "is_game_running",
    "save_date",
    "text_matches",
]
