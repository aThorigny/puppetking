"""Leave the game open after a failure, until the player has seen enough.

:func:`wait` returns when the player presses Enter or Ctrl+C in the terminal, or quits the
game. The caller then closes the game as usual, which restores the player files. If this
process is killed meanwhile, :mod:`puppetking.restore_watch` restores them instead.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

POLL_SECONDS = 0.2
# A run left alone must end: after this, the game is closed as if you had pressed Enter.
LIMIT_SECONDS = 30 * 60


@dataclass
class KeptOpen:
    """How long the game stayed open after a failure, and what ended the wait."""

    test: str
    seconds: float
    ended_by: str


def _enter_pressed() -> bool:
    """Whether Enter was pressed in the terminal since the last call."""
    import msvcrt

    pressed = False
    while msvcrt.kbhit():
        pressed = msvcrt.getwch() in "\r\n" or pressed
    return pressed


def _has_keyboard() -> bool:
    try:
        return os.name == "nt" and sys.stdin.isatty()
    except (AttributeError, ValueError):  # no standard input, or a closed one
        return False


def is_watched(game: Any) -> bool:
    """Whether a second process restores the player files if this one is killed."""
    watcher = getattr(game, "_watcher", None)
    return watcher is not None and watcher.is_alive()


def wait(game: Any, test: str, say: Callable[[str], None]) -> KeptOpen:
    """Wait for the player. ``test`` is the name of the test that failed.

    Returns after :data:`LIMIT_SECONDS` at the latest, so that a run nobody watches ends.
    """
    keyboard = _has_keyboard()
    how = "press Enter here or quit the game" if keyboard else "quit the game"
    minutes = round(LIMIT_SECONDS / 60)
    say("")
    say(f"Puppet King: {test} failed. The game stays open for you to look around.")
    say(f"  To go on, {how}. The remaining tests will not run.")
    say(f"  Without an answer, the game is closed in {minutes} minutes.")
    say("  Your files are restored after that: until then, do not start CK3 again.")
    if keyboard:
        _enter_pressed()  # forget the keys pressed before the question
    started = time.monotonic()
    ended_by = "you quit the game"
    try:
        while game.process.poll() is None:
            if keyboard and _enter_pressed():
                ended_by = "you pressed Enter"
                break
            if time.monotonic() - started >= LIMIT_SECONDS:
                ended_by = f"the {minutes}-minute limit"
                break
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        ended_by = "you pressed Ctrl+C"
    say("Puppet King: closing the game and restoring your files...")
    return KeptOpen(test, time.monotonic() - started, ended_by)
