"""Choose one CK3 user folder for the game and for Puppet King.

The game takes its folder from ``-userdir=``, or uses the one in Documents. Puppet King backs
up, reads and restores a folder of its own choice: a launch goes on only when both are the
same one. Pure Python: this module imports nothing that needs Windows.
"""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Callable, Iterable
from pathlib import Path

from .guardian import same_folder

_MENTION_RE = re.compile(r"""(?:^|[\s"'])-+userdir\b""", re.IGNORECASE)
_OPTION_RE = re.compile(r"-userdir=(.+)", re.IGNORECASE | re.DOTALL)
_HOW = "user_dir (--user-dir on the command line, --ck3-user-dir with pytest)"


class UserFolderError(Exception):
    """The game and Puppet King would not use the same folder, or it does not exist."""


def folder_argument(text: str) -> str:
    """Type of the command-line options: refuse an empty value, such as an unset variable."""
    if not text.strip():
        raise argparse.ArgumentTypeError("the folder is empty")
    return text


def _absolute(folder: str | Path) -> Path:
    return Path(os.path.abspath(folder))


def _game_option(folder: Path) -> str:
    # The trailing slash is part of the measured form [T] (CK3 1.21.1.1).
    return f"-userdir={folder.as_posix().rstrip('/')}/"


def _find_option(options: tuple[str, ...]) -> tuple[int, Path] | None:
    """Return the position and the folder of ``-userdir=`` in ``options``."""
    found: tuple[int, Path] | None = None
    for index, option in enumerate(options):
        if not _MENTION_RE.search(option):
            continue
        match = _OPTION_RE.fullmatch(option.strip())
        # A relative path would not mean the same folder for the game, which runs in its own.
        if match is None or not Path(match.group(1)).is_absolute():
            raise ValueError(
                f"option {option!r} must be written -userdir=<full path of the folder>/"
            )
        if found is not None:
            raise ValueError("the option -userdir= is given twice")
        found = index, _absolute(match.group(1))
    return found


def refuse_two_folders(user_dir: str | Path | None, options: Iterable[str]) -> None:
    """Raise ``ValueError`` for ``user_dir`` together with ``-userdir=``."""
    if user_dir is None:
        return
    for option in options:
        if _MENTION_RE.search(option):
            raise ValueError(f"user_dir and option {option!r} cannot be used together")


def choose_user_folder(
    user_dir: str | Path | None,
    options: Iterable[str],
    *,
    find: Callable[[], Path],
    default: Callable[[], Path],
) -> tuple[Path, tuple[str, ...]]:
    """Return the folder to use and the game options that make the game use it.

    ``find`` gives the folder of ``CK3_USER_DIR`` if it is set, or the default one, and
    ``default`` the one the game uses without ``-userdir=``.

    Raises ``ValueError`` for options that contradict each other or cannot be understood,
    and :class:`UserFolderError` when the folders differ or do not exist.
    """
    options = tuple(options)
    refuse_two_folders(user_dir, options)
    if user_dir is not None:
        if not str(user_dir).strip():
            raise ValueError("user_dir is empty")
        folder = _absolute(user_dir)
        options = (_game_option(folder), *options)
    else:
        folder = _absolute(find())
        option = _find_option(options)
        if option is not None:
            index, chosen = option
            if not same_folder(chosen, folder):
                raise UserFolderError(
                    f"the option -userdir= names {chosen}, but Puppet King uses {folder}: "
                    f"replace the option with {_HOW}, which sets both"
                )
            options = (*options[:index], _game_option(chosen), *options[index + 1 :])
        else:
            usual = default()
            if not same_folder(folder, usual):
                raise UserFolderError(
                    f"CK3_USER_DIR names {folder}, but the game does not read this variable: it "
                    f"would use {usual}, whose saves and settings Puppet King would not back up. "
                    f"Give the folder with {_HOW}, or unset CK3_USER_DIR"
                )
    if not folder.is_dir():
        raise UserFolderError(
            f"CK3 user folder not found: {folder} (create it, or give another one with {_HOW})"
        )
    return folder, options
