"""The ``saves`` command: which saves of the player can start a test.

It never launches the game and writes nothing. At most the first 4 KB of each file are read.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from .save import _WHICH_SAVES_URL
from .starting_save import SaveRefused, StartingSave, check_starting_save
from .user_folder import folder_argument

SHOWN = 20
SAVES_DIR = "save games"
# Windows downloads a file kept only in OneDrive as soon as it is opened. These attributes of
# the file say so beforehand: OFFLINE, RECALL_ON_OPEN and RECALL_ON_DATA_ACCESS.
_ONLINE_ONLY = 0x1000 | 0x40000 | 0x400000
_NOT_DOWNLOADED = (
    "the file is in the cloud (OneDrive), and looking at it would download it. In File Explorer, "
    "right-click it and choose 'Always keep on this device'"
)
HOW_TO_MAKE_A_SAVE = (
    "To make a save: start a game that is not Ironman, open the pause menu and click Save Game. "
    "A save kept only in Steam Cloud is not seen here: save the game again on this computer."
)


class FolderRefused(Exception):
    """The CK3 user folder cannot be used; the message is shown to the user."""


@dataclass(frozen=True)
class ListedSave:
    """One ``.ck3`` file. ``problem`` says why it cannot be used, or is ``None``.

    ``checked`` is ``None`` when the save is refused, or when ``not_checked`` says that its
    content was not looked at.
    """

    name: str
    modified: float
    checked: StartingSave | None
    problem: str | None = None
    not_checked: str | None = None

    @property
    def state(self) -> str:
        if self.checked is None:
            return self.not_checked or "refused"
        return "usable" if self.checked.readable else "usable, not readable by Save.open"


def add_command(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``saves`` command to the main parser."""
    parser = subparsers.add_parser(
        "saves",
        help="List your saves and say which ones can start a test (never launches the game)",
        description=(
            "List the saves of your 'save games' folder, newest first, and say which ones can "
            "start a test. Nothing is launched or changed. Exit code: 0, or 1 when there is no "
            "save or when the folder cannot be read."
        ),
    )
    parser.add_argument(
        "--all", action="store_true", help=f"show every save, not only the {SHOWN} newest"
    )
    parser.add_argument(
        "--user-dir",
        type=folder_argument,
        default=None,
        metavar="FOLDER",
        help="existing CK3 user folder to use instead of the one in Documents",
    )


def find_folder(user_dir: str | None) -> Path:
    """Return the CK3 user folder that a launch with the same option would use.

    Raises :class:`FolderRefused`.
    """
    from . import game

    wanted = Path(user_dir) if user_dir is not None else game.find_user_dir()
    if not wanted.is_dir():
        advice = "" if user_dir is not None else ". Start Crusader Kings III once to create it"
        raise FolderRefused(f"CK3 user folder not found: {wanted}{advice}")
    try:
        return game.launch_user_dir(user_dir)[0]
    except (game.PilotError, ValueError) as exc:
        raise FolderRefused(str(exc)) from None


def _look_at(path: Path) -> ListedSave | None:
    """Check one file, or return ``None`` when it is not a file any more."""
    modified = 0.0
    try:
        if not path.is_file():
            return None
        found = path.stat()
        modified = found.st_mtime
        if getattr(found, "st_file_attributes", 0) & _ONLINE_ONLY:
            return ListedSave(path.stem, modified, None, _NOT_DOWNLOADED, "not downloaded")
        return ListedSave(path.stem, modified, check_starting_save(path))
    except SaveRefused as exc:
        return ListedSave(path.stem, modified, None, exc.reason)
    except OSError as exc:
        reason = f"the file cannot be read ({exc.strerror or type(exc).__name__})"
        return ListedSave(path.stem, modified, None, reason, "cannot be read")


def list_saves(user_dir: str | Path) -> list[ListedSave]:
    """Return the saves of ``user_dir``, newest first.

    A file that cannot be read is listed with its problem. A missing folder gives an empty
    list. Raises ``OSError`` when the folder itself cannot be read.
    """
    try:
        paths = [
            path
            for path in (Path(user_dir) / SAVES_DIR).iterdir()
            if path.suffix.casefold() == ".ck3"
        ]
    except FileNotFoundError:
        return []
    found = [save for path in paths if (save := _look_at(path)) is not None]
    return sorted(found, key=lambda save: (-save.modified, save.name.casefold()))


def _date(modified: float) -> str:
    try:
        return f"{datetime.fromtimestamp(modified):%Y-%m-%d %H:%M}"
    except (OSError, OverflowError, ValueError):
        return "unknown date    "


def format_saves(saves: Iterable[ListedSave]) -> list[str]:
    """Return one line for each save, and the reason under those that cannot be used."""
    saves = list(saves)
    width = max((len(save.state) for save in saves), default=0)
    lines = []
    for save in saves:
        lines.append(f"  {_date(save.modified)}  {save.state:<{width}}  {save.name}")
        if save.problem is not None:
            lines.append(f"      {save.problem}")
    return lines


def usable_count(saves: Iterable[ListedSave]) -> int:
    return sum(save.checked is not None for save in saves)


def run_command(
    args: argparse.Namespace, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    """List the saves; see the exit codes in the help of the command."""
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        user_dir = find_folder(args.user_dir)
    except FolderRefused as exc:
        err.write(f"error: {exc}\n")
        return 1
    folder = user_dir / SAVES_DIR
    try:
        saves = list_saves(user_dir)
    except OSError as exc:
        err.write(f"error: cannot read {folder}: {exc.strerror or exc}\n")
        return 1
    if not saves:
        err.write(f"No save in {folder}\n{HOW_TO_MAKE_A_SAVE}\n")
        return 1

    shown = saves if args.all else saves[:SHOWN]
    out.write(f"Saves in {folder}, newest first:\n\n")
    for line in format_saves(shown):
        out.write(line + "\n")
    out.write("\n")
    if len(shown) < len(saves):
        out.write(f"{len(saves) - len(shown)} older not shown: add --all to see them.\n")
    out.write(f"{usable_count(saves)} usable out of {len(saves)}.\n")
    if any(save.checked is not None and not save.checked.readable for save in shown):
        out.write(
            "Not readable by Save.open: a test can start from this save, but its values cannot be "
            f"read from the file. See {_WHICH_SAVES_URL}\n"
        )
    if usable_count(saves):
        out.write("Give one of these names to --save, between quotes if it has spaces.\n")
    else:
        out.write(f"{HOW_TO_MAKE_A_SAVE}\n")
    return 0


__all__ = ["FolderRefused", "ListedSave", "add_command", "find_folder", "list_saves", "run_command"]
