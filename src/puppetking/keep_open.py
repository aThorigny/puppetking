"""Leave the game open after a failure, until the player has seen enough.

:func:`wait` returns when the player presses Enter or Ctrl+C in the terminal, or quits the
game. The caller then closes the game as usual, which restores the player files. If this
process is killed meanwhile, :mod:`puppetking.restore_watch` restores them instead.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import restore_watch
from .status import _process_start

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


def guard(game: Any) -> subprocess.Popen | None:
    """Make sure the player files come back even if this process is killed.

    Returns the process to :func:`~puppetking.restore_watch.release` once they are
    restored, or ``None`` when nothing watches over them.
    """
    return restore_watch.start(
        restore_watch.Watch(
            game_pid=game.process.pid,
            game_start=_process_start(game.process.pid),
            user_dir=str(Path(game.guardian.user_dir).resolve()),
            backup_dir=str(Path(game.guardian.backup_dir).resolve()),
            output=str(Path(game.output).resolve()),
        )
    )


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
