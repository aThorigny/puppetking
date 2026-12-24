"""The ``restore`` command: put back the player files left by a stopped run.

It never launches the game. Without ``--apply`` it only shows what it would do.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from . import leftovers
from .guardian import (
    REPLACED_DIR,
    AlreadyRestored,
    Guardian,
    Preview,
    Report,
    RestoreBusy,
    backup_id,
    is_network_path,
    needs_restore,
    read_snapshot,
    recorded_process,
    same_folder,
)
from .output_files import GUARDIAN_DIR


class Refused(Exception):
    """The restoration is refused. Nothing was changed."""


def add_commands(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``restore`` command to the main parser."""
    restore = subparsers.add_parser(
        "restore",
        help="Put back your saves and settings after a run that was stopped abruptly",
        description=(
            "Put back your saves and settings after a run that was stopped before it could do "
            "it. Nothing is changed without --apply. Close Crusader Kings III first."
        ),
    )
    restore.add_argument(
        "folder", metavar="FOLDER", help=f"output folder of the run (it holds {GUARDIAN_DIR})"
    )
    restore.add_argument(
        "--user-dir",
        default=None,
        metavar="FOLDER",
        help=(
            "CK3 user folder to restore, needed when the backup does not name it or names "
            "another one than the usual one"
        ),
    )
    restore.add_argument(
        "--apply", action="store_true", help="do it (without this option, only show the plan)"
    )


def _refuse_if_in_use(snapshot: dict, is_game_running: Callable[[], bool]) -> None:
    try:
        running = is_game_running()
    except RuntimeError as exc:  # Windows cannot tell
        raise Refused(str(exc)) from exc
    if running:
        raise Refused("Crusader Kings III is running: close it first")
    session = recorded_process(snapshot, "session")
    if session is not None and session.is_alive():
        raise Refused(
            f"the Python session that made this backup is still running (process {session.pid}): "
            "it restores the files itself when it closes the game. Let it finish, or end it first"
        )
    watcher = recorded_process(snapshot, "watcher")
    if watcher is not None and watcher.is_alive():
        raise Refused(
            f"another Puppet King process (process {watcher.pid}) is already waiting to restore "
            "these files by itself: look at pilot_log.txt in a moment"
        )


def _refuse_other_sessions(user_dir: Path, backup_dir: Path) -> None:
    """Refuse while a session of the same user folder, with another backup, is alive."""
    for item in leftovers.find(user_dir).leftovers:
        if item.record is None:
            raise Refused(
                f"cannot tell whether another session uses {user_dir}: {item.problem}"
            )
        if item.process is not None and not same_folder(item.record.backup_dir, backup_dir):
            raise Refused(
                f"another Puppet King session uses the same CK3 user folder (process "
                f"{item.process.pid}, output folder {item.record.backup_dir.parent}): let it "
                "finish, or end it first"
            )


def _choose_user_dir(
    recorded: object, given: str | None, find_user_dir: Callable[[], Path]
) -> tuple[Path, str | None]:
    """Return the user folder, and why ``--apply`` needs ``--user-dir`` (or ``None``)."""
    if given is not None:
        folder = Path(os.path.abspath(given))
        if not folder.is_dir():
            raise Refused(f"no such user folder: {folder}")
        if isinstance(recorded, str) and not same_folder(recorded, folder):
            raise Refused(f"this backup was made for another user folder: {recorded}")
        return folder, None
    found = find_user_dir()
    if not isinstance(recorded, str):
        return found, "this backup does not say which user folder it comes from"
    if same_folder(recorded, found):
        return Path(recorded), None
    problem = f"this backup was not made for the user folder found on this computer ({found})"
    if is_network_path(recorded):
        raise Refused(f"{problem}, but for {recorded}. If it is yours, add --user-dir")
    return Path(recorded), problem


def _section(title: str, names: list[str]) -> list[str]:
    return [f"{title}: {len(names)}", *(f"  {name}" for name in names)] if names else []


def _in_user_dir(paths: list[Path], user_dir: Path) -> list[str]:
    return [str(path.relative_to(user_dir)) for path in paths]


def format_preview(plan: Preview, guardian: Guardian, output: Path) -> list[str]:
    """Return the lines shown without ``--apply``."""
    user_dir = guardian.user_dir
    lines = _section("would put back", _in_user_dir(plan.put_back, user_dir))
    lines += _section(
        f"would first keep their current version in {output / REPLACED_DIR}",
        _in_user_dir(plan.aside, user_dir),
    )
    lines += _section(
        f"new saves, would move to {output}", _in_user_dir(plan.moved, user_dir)
    )
    lines += _section(f"created by the run, would move to {output}", plan.removed)
    lines += _section("temporary files of the run, would delete from run", plan.cleaned)
    lines += _section("cannot be repaired", plan.anomalies)
    return lines or ["your files are as they were before the run: only the backup would go"]


def format_report(report: Report) -> list[str]:
    """Return the lines shown after a restoration."""
    lines = _section("put back", report.restored)
    lines += _section("new saves moved", [str(path) for path in report.moved])
    lines += _section("created by the run, moved to the output folder", report.removed)
    lines += _section("not overwritten, kept as", [str(path) for path in report.kept])
    lines += _section("temporary files deleted", report.cleaned)
    lines += _section("anomalies", report.anomalies)
    return lines


def _apply(
    guardian: Guardian, output: Path, is_game_running: Callable[[], bool], say: Callable
) -> int:
    with leftovers.locked(wait=0), guardian.locked(wait=0):
        # Again: the first look was before this process was the only one allowed to restore.
        _refuse_if_in_use(read_snapshot(guardian.backup_dir), is_game_running)
        _refuse_other_sessions(guardian.user_dir, guardian.backup_dir)
        report = guardian.restore(output)
        deleted = not report.anomalies and guardian.discard()
    for line in format_report(report):
        say(line)
    if report.anomalies and not report.unrestored:
        say(
            "every backed-up file was put back, but the anomalies above cannot be repaired: the "
            f"backup is kept in {guardian.backup_dir}. Move or delete that folder once you no "
            "longer need it"
        )
        return 1
    if report.anomalies:
        say(
            f"not everything could be restored: the backup is kept in {guardian.backup_dir}. "
            "Fix the cause and run the command again, or delete that folder yourself once you "
            "no longer need it"
        )
        return 1
    say("done: your files are as they were before the run")
    if not deleted:
        say(f"the backup could not be deleted, you can do it: {guardian.backup_dir}")
    return 0


def _run(
    args: argparse.Namespace,
    say: Callable[[str], None],
    is_game_running: Callable[[], bool],
    find_user_dir: Callable[[], Path],
) -> int:
    output = Path(args.folder).resolve()
    backup_dir = output / GUARDIAN_DIR
    if backup_id(backup_dir) is None:
        raise Refused(f"no backup in {output}: nothing to restore there")
    snapshot = read_snapshot(backup_dir)
    if not needs_restore(backup_dir):
        raise Refused(
            f"nothing to restore: every file of the backup in {backup_dir} was already put back. "
            "You can delete that folder"
        )
    _refuse_if_in_use(snapshot, is_game_running)
    user_dir, problem = _choose_user_dir(snapshot.get("user_dir"), args.user_dir, find_user_dir)
    say(f"backup: {backup_dir} ({snapshot.get('date', 'unknown date')})")
    say(f"user folder: {user_dir}")
    if problem is not None:
        advice = f'{problem}. If it is the right one, add --user-dir "{user_dir}"'
        if args.apply:
            raise Refused(advice)
        say(f"note: {advice}")
    _refuse_other_sessions(user_dir, backup_dir)
    guardian = Guardian.resume(user_dir, backup_dir)
    if args.apply:
        return _apply(guardian, output, is_game_running, say)
    for line in format_preview(guardian.preview(), guardian, output):
        say(line)
    say("nothing was changed: add --apply to do it")
    return 0


def run_command(
    args: argparse.Namespace,
    out: TextIO | None = None,
    err: TextIO | None = None,
    *,
    is_game_running: Callable[[], bool] | None = None,
    find_user_dir: Callable[[], Path] | None = None,
) -> int:
    """Run ``restore``.

    Returns ``0`` when everything was restored (or only shown), or ``1`` when it was refused
    or when something could not be restored.
    """
    if is_game_running is None or find_user_dir is None:
        from . import game  # needs Windows

        is_game_running = is_game_running or game.is_game_running
        find_user_dir = find_user_dir or game.find_user_dir
    stream = sys.stdout if out is None else out
    err_stream = sys.stderr if err is None else err

    def say(line: str) -> None:
        stream.write(line + "\n")

    try:
        return _run(args, say, is_game_running, find_user_dir)
    except AlreadyRestored as exc:
        err_stream.write(f"nothing was changed: {exc}\n")
    except (Refused, RestoreBusy, ValueError) as exc:
        err_stream.write(f"error: {exc}. Nothing was changed.\n")
    except OSError as exc:
        err_stream.write(f"error: {exc}\n")
    return 1


__all__ = ["add_commands", "format_preview", "format_report", "run_command"]
